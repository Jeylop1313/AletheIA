"""
Quality gates (G1-G7). Shared by every phase.

This is where AletheIA earns its name. Everything upstream produces plausible
text; this module decides which plausible text may enter the JobBank.

The design follows the 2026 production pattern for verifying grounded
generation: a **cost-increasing cascade**. Cheap heuristic first, NLI classifier
next, LLM judge only in the grey band. Verifying every atomic claim with an LLM
costs a fortune and is no more accurate; verifying the whole response at once
detects nothing.

    G1  grounding    -> item declares at least one evidence_id
    G2  real source  -> that evidence_id exists in the EvidenceStore
    G3  literal      -> the quote actually appears in the chunk text
    G4  entailment   -> the quote actually supports the claim
    G5  consensus    -> confidence from tier, source count and recency
    G6  dedup        -> semantically identical items are merged
    G7  abstention   -> unsupported dimension -> "No se encontraron datos especificos"

Phase 2 reuses this unchanged with `origin=INTERNAL`; only the tier weights of
the internal sources differ.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from .llm import LLM
from .schemas import (
    DERIVED_SUBTYPE, Citation, ExtractionBatch, Item, Origin, RawItem, Tier,
    TIER_WEIGHT, VerificationState,
)
from .store import EvidenceStore, normalize
from .taxonomy import DIMENSIONS, get as get_dimension

STOPWORDS = {
    "de", "la", "el", "los", "las", "un", "una", "unos", "unas", "y", "o", "en", "a",
    "del", "al", "para", "por", "con", "sin", "que", "se", "su", "sus", "es", "son",
    "the", "of", "and", "or", "in", "to", "for", "with", "an", "on", "as", "is", "are",
}


@dataclass
class QualityReport:
    role_id: str
    raw_count: int = 0
    accepted_count: int = 0
    rejections: dict[str, int] = field(default_factory=dict)
    dimensions_without_data: list[str] = field(default_factory=list)
    merged: int = 0
    rejection_rate: float = 0.0
    rejection_details: list[str] = field(default_factory=list)

    def reject(self, gate: str, detail: str = "") -> None:
        self.rejections[gate] = self.rejections.get(gate, 0) + 1
        if detail and len(self.rejection_details) < 200:
            self.rejection_details.append(f"[{gate}] {detail[:220]}")

    def summary(self) -> str:
        lines = [
            f"Raw items        : {self.raw_count}",
            f"Accepted items   : {self.accepted_count}",
            f"Merged (G6)      : {self.merged}",
            f"Rejection rate   : {self.rejection_rate:.1%}",
            "Rejections by gate:",
        ]
        for gate, n in sorted(self.rejections.items(), key=lambda kv: -kv[1]):
            lines.append(f"  - {gate}: {n}")
        if self.dimensions_without_data:
            lines.append("Dimensions without data: "
                         + ", ".join(self.dimensions_without_data))
        return "\n".join(lines)


class QualityControl:
    def __init__(self, store: EvidenceStore, thresholds: dict,
                 judge: LLM | None = None, use_nli: bool = True):
        self.store = store
        self.t = thresholds
        self.judge = judge                 # cheap LLM, grey band of G4 only
        self.nli = _load_nli() if use_nli else None
        self.embedder = _load_embedder()

    # =====================================================================
    def run(self, role_id: str, batch: ExtractionBatch,
            origin: Origin = Origin.EXTERNAL) -> tuple[list[Item], QualityReport]:
        report = QualityReport(role_id=role_id, raw_count=len(batch.items))
        accepted: list[Item] = []

        for raw in batch.items:
            item = self._verify(role_id, raw, origin, report)
            if item:
                accepted.append(item)

        # G6 — semantic dedup within each dimension
        accepted, merged = self._deduplicate(accepted)
        report.merged = merged

        # G5 second pass — confidence depends on consensus, which is only known
        # after dedup has merged citations from different sources.
        final: list[Item] = []
        for item in accepted:
            item.confidence = self._confidence(item)
            item.independent_sources = len({c.source_id for c in item.citations})
            item.top_tier = min((c.tier for c in item.citations),
                                key=lambda t: t.value, default=None)

            floor = self.t["min_confidence_item"]
            if item.top_tier != Tier.A:
                floor = max(floor, self.t["min_confidence_tier_b_only"])
            if item.confidence < floor:
                report.reject("G5_low_confidence",
                              f"{item.canonical_text} (conf={item.confidence:.2f}, "
                              f"floor={floor:.2f})")
                continue
            item.state = VerificationState.VERIFIED
            final.append(item)

        # G7 — abstention rule per dimension
        min_items = self.t["min_items_per_dimension"]
        without_data = list(dict.fromkeys(batch.dimensions_without_data))
        for dim in DIMENSIONS:
            n = sum(1 for i in final if i.dimension_id == dim.id)
            if n < min_items and dim.id not in without_data:
                without_data.append(dim.id)
                report.reject("G7_dimension_abstention",
                              f"{dim.label}: only {n} verified items (min {min_items})")
        final = [i for i in final if i.dimension_id not in without_data]
        report.dimensions_without_data = without_data

        report.accepted_count = len(final)
        report.rejection_rate = (
            1 - report.accepted_count / report.raw_count if report.raw_count else 0.0)
        self.store.log(role_id, "quality_control", report.summary())
        return final, report

    # =====================================================================
    def _verify(self, role_id: str, raw: RawItem, origin: Origin,
                report: QualityReport) -> Item | None:
        text = " ".join(raw.canonical_text.split())
        if len(text) < 3:
            report.reject("G0_empty_text", text)
            return None

        # ---- G1: grounding declared -------------------------------------
        if not raw.evidence_ids:
            report.reject("G1_no_evidence_id", text)
            return None

        citations: list[Citation] = []
        for i, evidence_id in enumerate(raw.evidence_ids):
            # ---- G2: the evidence really exists -------------------------
            ev = self.store.get_evidence(evidence_id)
            if ev is None:
                report.reject("G2_unknown_evidence_id", f"{text} -> {evidence_id}")
                continue

            quote = raw.quotes[i] if i < len(raw.quotes) else ""
            if not quote.strip():
                report.reject("G3_missing_quote", f"{text} -> {evidence_id}")
                continue

            # ---- G3: the quote literally appears in the chunk -----------
            ratio = self._literal_match(quote, ev.text)
            if ratio < self.t["fuzzy_quote_ratio"]:
                report.reject("G3_quote_not_literal",
                              f"{text} | quote='{quote[:70]}' ratio={ratio:.2f}")
                continue

            # ---- G4: the quote supports the claim -----------------------
            score = self._entailment(text, quote)
            if score < 0.35:
                report.reject("G4_not_supported", f"{text} | entailment={score:.2f}")
                continue

            citations.append(Citation(
                evidence_id=ev.evidence_id, url=ev.url, source_id=ev.source_id,
                tier=ev.tier, quote=quote[:280],
                literal_ratio=ratio, entailment=score))

        if not citations:
            report.reject("G1_no_valid_citation", text)
            return None

        dim = get_dimension(raw.dimension_id)
        subtype = raw.subtype
        # DERIVED_SUBTYPE is never normalised away. It marks an item nobody
        # declared — inferred from a credential the person did declare — and
        # everything downstream keys off it: the 0.60 confidence ceiling, the
        # separate block in the workbook, and phase 3 refusing to count it as
        # held competency. Coercing it to 'skill' silently turned our inference
        # into the person's own claim, which is the one mistake this design
        # exists to prevent.
        if subtype == DERIVED_SUBTYPE:
            pass
        elif dim.id == "technical_skills_knowledge":
            if subtype not in ("skill", "knowledge"):
                subtype = self._infer_subtype(text)
        elif subtype and dim.subtypes and subtype not in dim.subtypes:
            subtype = dim.subtypes[0]

        # person_id and criticality must be set HERE, not patched on afterwards:
        # item_id is sealed at construction from role + dimension + origin +
        # person + text. Assigning person_id later left two people sharing one
        # id, and the second write silently overwrote the first.
        return Item(
            role_id=role_id, dimension_id=dim.id, origin=origin, subtype=subtype,
            person_id=raw.person_id,
            canonical_text=text[:400], definition=raw.definition, level=raw.level,
            numeric_value=raw.numeric_value, unit=raw.unit,
            criticality=raw.criticality, citations=citations)

    # ------------------------------------------------------ G3: literalness
    @staticmethod
    def _literal_match(quote: str, source_text: str) -> float:
        q, t = normalize(quote), normalize(source_text)
        if not q:
            return 0.0
        if q in t:
            return 1.0
        best, step = 0.0, max(1, len(q) // 4)
        for i in range(0, max(1, len(t) - len(q) + 1), step):
            ratio = SequenceMatcher(None, q, t[i:i + len(q)]).ratio()
            if ratio > best:
                best = ratio
                if best > 0.97:
                    break
        return best

    # ------------------------------------------------------ G4: entailment
    def _entailment(self, claim: str, quote: str) -> float:
        """
        Cascade: lexical overlap -> NLI -> LLM judge.
        Most items resolve at the first rung, which is free.
        """
        overlap = _overlap(claim, quote)
        if overlap >= 0.70:
            return min(1.0, 0.6 + overlap * 0.4)   # clearly supported

        # No low-overlap shortcut when a multilingual verifier is available.
        # Lexical overlap between a Spanish claim and its English O*NET quote is
        # near zero even when the quote supports the claim perfectly
        # ("Ciencias de la computacion y electronica" vs "Computers and
        # Electronics"). Short-circuiting here rejected every cross-lingual pair
        # without ever consulting the multilingual NLI installed for exactly
        # this case. The shortcut only applies when there is no verifier to ask.
        if self.nli is None and self.judge is None and overlap <= 0.08:
            return 0.05

        if self.nli is not None:
            try:
                score = self.nli(quote, claim)
                if score is not None:
                    return score
            except Exception:
                pass

        if self.judge is not None:
            try:
                verdict = self.judge.text(
                    "You are a factual grounding verifier. Reply with ONE word.",
                    f"QUOTE:\n{quote}\n\nCLAIM:\n{claim}\n\n"
                    "Does the quote support the claim? Answer exactly YES, PARTIAL or NO.",
                    max_tokens=8,
                ).strip().upper()
                return {"YES": 0.9, "PARTIAL": 0.55, "NO": 0.05}.get(verdict[:7], 0.4)
            except Exception:
                pass
        return 0.4 + overlap * 0.3   # no verifier available: conservative grey band

    # ------------------------------------------------------ G5: confidence
    def _confidence(self, item: Item) -> float:
        """
        confidence = tier_weight x consensus x recency x grounding_quality

        One Tier A source outweighs three job ads. That is a methodological
        choice: the occupational dictionary defines the occupation, the market
        only qualifies it.
        """
        if not item.citations:
            return 0.0
        tier_weight = max(TIER_WEIGHT[c.tier] for c in item.citations)
        sources = {c.source_id for c in item.citations}
        consensus = 1 - math.exp(-0.85 * len(sources))   # 1 src=0.57, 2=0.82, 3=0.92
        grounding = sum(c.literal_ratio * c.entailment
                        for c in item.citations) / len(item.citations)

        recency = 1.0
        dates = [self.store.get_evidence(c.evidence_id).published_on
                 for c in item.citations]
        dates = [d for d in dates if d]
        if dates:
            age = (date.today() - max(dates)).days
            limit = self.t.get("max_job_ad_age_days", 365)
            recency = 1.0 if age <= limit else max(0.6, 1 - (age - limit) / 1460)

        return round(min(1.0, tier_weight * consensus * grounding * recency + 0.10), 4)

    # --------------------------------------------------------- G6: dedup
    def _deduplicate(self, items: list[Item]) -> tuple[list[Item], int]:
        out: list[Item] = []
        merged = 0
        for dim in DIMENSIONS:
            group = [i for i in items if i.dimension_id == dim.id]
            if not group:
                continue
            # Dedup is within one person. Two incumbents naming the same
            # competency is a consensus signal for phase 3, not a duplicate.
            if any(i.person_id for i in group):
                out.extend(self._dedup_per_person(group))
                continue
            vectors = self._embed([i.canonical_text for i in group])
            consumed: set[int] = set()
            for a in range(len(group)):
                if a in consumed:
                    continue
                base = group[a]
                for b in range(a + 1, len(group)):
                    if b in consumed:
                        continue
                    similarity = (_cosine(vectors[a], vectors[b]) if vectors
                                  else _overlap(base.canonical_text,
                                                group[b].canonical_text))
                    if similarity >= self.t["dedup_cosine"]:
                        other = group[b]
                        if len(other.canonical_text) > len(base.canonical_text):
                            base.canonical_text = other.canonical_text
                        base.definition = base.definition or other.definition
                        known = {c.evidence_id for c in base.citations}
                        base.citations.extend(
                            c for c in other.citations if c.evidence_id not in known)
                        consumed.add(b)
                        merged += 1
                out.append(base)
        return out, merged

    def _dedup_per_person(self, group: list[Item]) -> list[Item]:
        by_person: dict[str | None, list[Item]] = {}
        for item in group:
            by_person.setdefault(item.person_id, []).append(item)
        out: list[Item] = []
        for people_items in by_person.values():
            seen: dict[str, Item] = {}
            for item in people_items:
                key = normalize(item.canonical_text)
                if key in seen:
                    existing = seen[key]
                    if (item.criticality or 0) > (existing.criticality or 0):
                        existing.criticality = item.criticality
                    continue
                seen[key] = item
            out.extend(seen.values())
        return out

    def _embed(self, texts: list[str]) -> list:
        if self.embedder is None:
            return []
        try:
            return list(self.embedder(texts))
        except Exception:
            return []

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _infer_subtype(text: str) -> str:
        """Fallback when the extractor fails to tag skill vs knowledge."""
        t = normalize(text)
        skill_markers = (
            "manejo", "dominio", "uso de", "programacion", "implementar", "configurar",
            "desarrollo de", "capacidad de", "habilidad", "experiencia con",
            "proficiency", "ability to", "hands-on", "python", "sql", "kubernetes",
            "docker", "pytorch", "aws", "azure", "gcp", "terraform",
        )
        return "skill" if any(m in t for m in skill_markers) else "knowledge"


# =========================================================================
# Optional verifiers (degrade gracefully when not installed)
# =========================================================================
def _overlap(a: str, b: str) -> float:
    """Jaccard over content tokens. Cheap and surprisingly effective."""
    ta = {w for w in re.findall(r"\w+", normalize(a))
          if w not in STOPWORDS and len(w) > 2}
    tb = {w for w in re.findall(r"\w+", normalize(b))
          if w not in STOPWORDS and len(w) > 2}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta)   # how much of the claim the quote covers


def _load_nli():
    """
    Multilingual NLI classifier: the middle rung of the cascade. If absent, the
    cascade jumps to the LLM judge. Recommended in production — cuts verification
    cost by more than an order of magnitude.
    """
    try:
        from transformers import pipeline
        pipe = pipeline(
            "text-classification",
            model="MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
            top_k=None, device=-1)

        def score(premise: str, hypothesis: str) -> float | None:
            out = pipe({"text": premise[:1500], "text_pair": hypothesis[:500]})
            if isinstance(out, list) and out and isinstance(out[0], list):
                out = out[0]
            for entry in out:
                if entry["label"].lower().startswith("entail"):
                    return float(entry["score"])
            return None

        return score
    except Exception:
        return None


def _load_embedder():
    """Multilingual embeddings for semantic dedup (G6)."""
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
        return lambda texts: model.encode(texts, normalize_embeddings=True)
    except Exception:
        return None


def _cosine(a, b) -> float:
    try:
        return float(sum(x * y for x, y in zip(a, b)))   # already normalised
    except Exception:
        return 0.0

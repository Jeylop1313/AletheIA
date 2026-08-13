"""
Phase 1 agents.

Supervisor + parallel sub-researchers with isolated context, after Open Deep
Research (LangChain) and the iterative planning loop of Gemini Deep Research.
Each sub-agent sees ONLY its dimension: that prevents evidence about "functions"
from contaminating extraction of "responsibilities", the most common overlap in
occupational analysis.
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import re
import unicodedata
from typing import Any

from ..core.llm import LLM, extractor as extractor_llm, reasoner as reasoner_llm
from ..core.schemas import (
    CoverageAssessment, Evidence, ExtractionBatch, PlannedQuery, ResearchPlan,
    SupervisorDecision,
)
from ..core.store import EvidenceStore
from ..core.taxonomy import DIMENSIONS, IDS as DIMENSION_IDS, Dimension, get as get_dimension
from ..sources.web import (
    EscoConnector, SourceRegistry, WebSearch, build_onet_connector,
    results_to_evidence,
)
from . import prompts

# Dossier budget in characters (~4 chars per token for Spanish/English mix).
#
# The original 90k was sized for a 128k-token context era and is now the wrong
# constraint: Gemini 3.x Flash carries 1M tokens. Rationing evidence against a
# limit that no longer exists made the writer abstain on dimensions it had 40+
# chunks for — it saw six and could not ground a claim.
#
# 400k chars is roughly 100k tokens: the full evidence for a role, comfortably
# inside a 1M window. Lower it via ALETHEIA_DOSSIER_CHARS for smaller models.
MAX_DOSSIER_CHARS = int(os.getenv("ALETHEIA_DOSSIER_CHARS", "400000"))
# Per-dimension budget for the sub-researchers, who only ever see one dimension.
SUBAGENT_DOSSIER_CHARS = int(os.getenv("ALETHEIA_SUBAGENT_DOSSIER_CHARS", "120000"))


# =========================================================================
# 1. PLANNER
# =========================================================================
class Planner:
    def __init__(self, registry: SourceRegistry, llm: LLM | None = None):
        self.registry = registry
        self.llm = llm or reasoner_llm()
        self.onet = build_onet_connector()
        self.esco = EscoConnector()

    def plan(self, role: dict[str, Any]) -> ResearchPlan:
        # Step 1 — anchor the role in the real taxonomies before searching anything.
        onet_codes, esco_uris = self._resolve_codes(role)

        # Step 2 — the LLM proposes the search queries.
        catalogue = "\n".join(
            f"- `{s.id}` ({s.name}) tier {s.tier.value}, "
            f"dimensiones: {', '.join(s.dimensions)}"
            for s in self.registry.sources.values()
        )
        user = f"""\
CARGO: {role['name']}
ALIAS CONOCIDOS: {', '.join(role.get('aliases', []))}
CODIGOS O*NET RESUELTOS: {onet_codes or 'ninguno (usar busqueda por texto)'}
URIS ESCO RESUELTAS: {len(esco_uris)} encontradas

DIMENSIONES A CUBRIR:
{prompts.dimensions_block()}

FUENTES DISPONIBLES:
{catalogue}

Genera entre 3 y 5 consultas por dimension, distribuidas entre fuentes tier A y tier B.
Total esperado: 20 a 30 consultas. Usa exactamente los `source_id` y `dimension_id` listados.
"""
        plan = self.llm.structured(prompts.PLANNER_SYSTEM, user, ResearchPlan,
                                   max_tokens=8000)
        plan.role_id = role["id"]
        plan.role_name = role["name"]
        plan.onet_codes = onet_codes
        plan.esco_uris = esco_uris
        plan.resolved_aliases = role.get("aliases", [])
        plan.queries = [
            q for q in plan.queries
            if q.dimension_id in DIMENSION_IDS and q.source_id in self.registry.sources
        ]
        return plan

    def _resolve_codes(self, role: dict) -> tuple[list[str], list[str]]:
        codes: list[str] = []
        for term in [role["name"], *role.get("aliases", [])[:3]]:
            for occ in self.onet.search_occupation(term, 3):
                code = occ.get("code")
                if code and code not in codes:
                    codes.append(code)
        for hint in role.get("onet_hints", []):
            if hint not in codes:
                codes.append(hint)

        uris: list[str] = []
        for term in role.get("esco_hints", [])[:3]:
            for result in self.esco.search_occupation(term, 2):
                uri = result.get("uri")
                if uri and uri not in uris:
                    uris.append(uri)
        return codes[:6], uris[:6]


# =========================================================================
# 2. COLLECTOR (executes the plan)
# =========================================================================
class Collector:
    def __init__(self, registry: SourceRegistry, store: EvidenceStore):
        self.registry = registry
        self.store = store
        self.searcher = WebSearch(store=store)
        self.onet = build_onet_connector()
        self.esco = EscoConnector()

    def collect(self, plan: ResearchPlan, dimension_id: str,
                queries: list[PlannedQuery] | None = None) -> int:
        """Collect for ONE dimension. Returns the number of new evidence chunks."""
        evidence: list[Evidence] = []

        # --- Tier A via structured connectors (highest reliability) ---------
        for soc in plan.onet_codes[:3]:
            evidence.extend(self.onet.evidence_for(soc, dimension_id))
        for uri in plan.esco_uris[:3]:
            evidence.extend(self.esco.evidence_for(uri, dimension_id))

        # --- Web search per the plan ----------------------------------------
        for query in (queries if queries is not None
                      else plan.for_dimension(dimension_id)):
            source = self.registry.sources.get(query.source_id)
            if not source or source.access == "api":
                continue   # already covered above
            results = self.searcher.search(query.query, domains=source.domains, limit=5)
            evidence.extend(results_to_evidence(results, source.id, source.tier,
                                                self.searcher))

        seen = self.store.seen_urls(plan.role_id)
        fresh = [e for e in evidence if f"{e.url}#{e.chunk_index}" not in seen]
        self.store.save_evidence_batch(fresh, plan.role_id, dimension_id)
        self.store.log(plan.role_id, f"collection:{dimension_id}",
                       f"{len(fresh)} chunks from {len({e.url for e in fresh})} urls")
        return len(fresh)


# =========================================================================
# 3. RESEARCHER SUB-AGENT (one per dimension, isolated context)
# =========================================================================
class Researcher:
    def __init__(self, store: EvidenceStore, llm: LLM | None = None):
        self.store = store
        self.llm = llm or reasoner_llm()

    def synthesize(self, role_id: str, role_name: str, dimension: Dimension) -> str:
        evidence = self.store.evidence_for(role_id, dimension.id)
        if not evidence:
            return f"[{dimension.label}] Sin evidencia recolectada."
        dossier = format_dossier(evidence, limit=SUBAGENT_DOSSIER_CHARS)
        system = prompts.RESEARCHER_SYSTEM.format(
            label=dimension.label, definition=dimension.definition,
            include=dimension.include, exclude=dimension.exclude)
        user = (f"CARGO: {role_name}\n"
                f"DIMENSION: {dimension.label}\n\n"
                f"FRAGMENTOS DE EVIDENCIA:\n{dossier}\n\n"
                "Sintetiza en vinetas, marcando cada afirmacion con su [ev_XXXX].")
        return self.llm.text(system, user, max_tokens=4000)

    def synthesize_all(self, role_id: str, role_name: str,
                       parallelism: int = 6) -> dict[str, str]:
        """The six sub-agents run in parallel with isolated context."""
        out: dict[str, str] = {}
        with cf.ThreadPoolExecutor(max_workers=parallelism) as pool:
            futures = {
                pool.submit(self.synthesize, role_id, role_name, d): d.id
                for d in DIMENSIONS
            }
            for future in cf.as_completed(futures):
                dimension_id = futures[future]
                try:
                    out[dimension_id] = future.result()
                except Exception as exc:
                    out[dimension_id] = f"[ERROR in sub-agent {dimension_id}: {exc}]"
        return out


# =========================================================================
# 4. SUPERVISOR (reflection / gap loop)
# =========================================================================
class Supervisor:
    def __init__(self, store: EvidenceStore, thresholds: dict, llm: LLM | None = None):
        self.store = store
        self.t = thresholds
        self.llm = llm or reasoner_llm()

    def assess(self, role_id: str, role_name: str, syntheses: dict[str, str],
               executed_queries: list[str], iteration: int) -> SupervisorDecision:
        coverage = self.store.coverage(role_id)
        min_items = self.t["min_items_per_dimension"]

        # Deterministic pre-assessment: cheaper and more reliable than asking the LLM.
        assessments: list[CoverageAssessment] = []
        for dimension in DIMENSIONS:
            counts = coverage.get(dimension.id, {})
            tier_a, tier_b = counts.get("A", 0), counts.get("B", 0)
            assessments.append(CoverageAssessment(
                dimension_id=dimension.id,
                evidence_count=tier_a + tier_b + counts.get("C", 0),
                tier_a_count=tier_a, tier_b_count=tier_b,
                sufficient=(tier_a >= 1 and (tier_a + tier_b) >= min_items)))

        insufficient = [a for a in assessments if not a.sufficient]
        if not insufficient:
            return SupervisorDecision(
                keep_going=False,
                reasoning="Todas las dimensiones alcanzan el umbral de cobertura.",
                assessments=assessments)
        if iteration >= self.t["max_supervisor_iterations"]:
            return SupervisorDecision(
                keep_going=False,
                reasoning=(f"Limite de {iteration} iteraciones alcanzado. Las dimensiones "
                           f"{[a.dimension_id for a in insufficient]} quedan sin respaldo "
                           "suficiente y activaran la regla de abstencion."),
                assessments=assessments)

        # Only here do we spend an LLM call: to propose different search angles.
        state = "\n".join(
            f"- {get_dimension(a.dimension_id).label} (`{a.dimension_id}`): "
            f"{a.evidence_count} evidencias (tier A: {a.tier_a_count}, "
            f"tier B: {a.tier_b_count}) -> "
            f"{'SUFICIENTE' if a.sufficient else 'INSUFICIENTE'}"
            for a in assessments)
        synthesis_digest = "\n\n".join(
            f"### {get_dimension(k).label}\n{v[:1200]}" for k, v in syntheses.items())
        user = f"""\
CARGO: {role_name}
ITERACION: {iteration} de {self.t['max_supervisor_iterations']}

ESTADO DE COBERTURA:
{state}

CONSULTAS YA EJECUTADAS (no las repitas):
{chr(10).join('- ' + q for q in executed_queries[-40:])}

SINTESIS ACTUALES DE LOS SUB-AGENTES:
{synthesis_digest[:12000]}

Para cada dimension INSUFICIENTE, propon en `suggested_queries` de 2 a 4 consultas
nuevas con un angulo distinto. Deja `suggested_queries` vacio en las suficientes.
"""
        decision = self.llm.structured(prompts.SUPERVISOR_SYSTEM, user,
                                       SupervisorDecision, max_tokens=4000)
        decision.keep_going = True
        # Keep our deterministic counts; take only the suggestions from the LLM.
        suggestions = {a.dimension_id: a.suggested_queries for a in decision.assessments}
        for assessment in assessments:
            assessment.suggested_queries = suggestions.get(assessment.dimension_id, [])
        decision.assessments = assessments
        return decision


# =========================================================================
# 5. AGENT 1 - REPORT WRITER
# =========================================================================
class Reporter:
    def __init__(self, store: EvidenceStore, llm: LLM | None = None):
        self.store = store
        self.llm = llm or reasoner_llm()

    def write(self, role_id: str, role_name: str, syntheses: dict[str, str]) -> str:
        dossier = self._cited_dossier(role_id, syntheses)
        synthesis_block = "\n\n".join(
            f"### {get_dimension(k).label}\n{v}" for k, v in syntheses.items())
        user = prompts.REPORT_PROMPT.format(
            role=role_name, dossier=dossier, syntheses=synthesis_block)
        return self.llm.text(
            "Eres un analista ocupacional senior. Escribes en espanol, con precision "
            "tecnica y sin adornos. Cada afirmacion lleva su evidence_id.",
            # Reasoning models bill thinking tokens against this budget. At
            # 16k the report competed with the model's own deliberation for
            # room; 32k leaves the writing itself unconstrained.
            user, max_tokens=32000)

    def _cited_dossier(self, role_id: str, syntheses: dict[str, str]) -> str:
        """
        The chunks the sub-agents actually cited, not the whole pile.

        Open Deep Research never hits this problem because raw tool results
        never reach the writer: each sub-agent compresses its findings before
        returning them. We cannot compress ours away — the writer has to quote
        literally and cite evidence_ids, or gates G2 and G3 have nothing to
        verify against. But we do not need the whole pile either.

        The syntheses already carry [ev_...] marks. Six agents read all 106
        chunks of their dimension and decided which ones mattered. Selecting on
        that judgement is relevance-based, which is what compression achieves;
        selecting the first 27 of 106 by source_id was alphabetical, which is
        what silently dropped O*NET behind cinterfor and esco and made the
        writer report "no data" for a dimension whose evidence was in the
        database all along.

        Anything left over after the cited chunks fits is filled by authority,
        never by name.
        """
        share = MAX_DOSSIER_CHARS // len(DIMENSIONS)
        blocks: list[str] = []
        for dimension in DIMENSIONS:
            evidence = self.store.evidence_for(role_id, dimension.id)
            if not evidence:
                continue
            cited_ids = _evidence_ids_in(syntheses.get(dimension.id, ""))
            cited = [e for e in evidence if e.evidence_id in cited_ids]
            rest = [e for e in evidence if e.evidence_id not in cited_ids]
            selected = cited + _by_authority(rest)
            blocks.append(
                f"\n{'=' * 70}\nEVIDENCIA PARA: {dimension.label}\n"
                f"({len(cited)} citados por el sub-agente"
                f"{f', {len(rest)} adicionales' if rest else ''})\n{'=' * 70}\n"
                + format_dossier(selected, limit=share, presorted=True))
        return "\n".join(blocks)


# =========================================================================
# 6. AGENT 2 - EXTRACTOR
# =========================================================================
class Extractor:
    def __init__(self, store: EvidenceStore, llm: LLM | None = None):
        self.store = store
        self.llm = llm or extractor_llm()

    # A section can hold 55 bullets. Asking for all of them in one JSON object
    # means an answer the model cannot fit in its output budget — and on a
    # reasoning model the budget goes to deliberation first, so `content` comes
    # back empty rather than truncated. Bounding the batch bounds the answer.
    BULLETS_PER_BATCH = 12

    def extract(self, role_id: str, role_name: str, report: str) -> ExtractionBatch:
        """Extract dimension by dimension, in bounded batches."""
        combined = ExtractionBatch()
        for dimension in DIMENSIONS:
            section = _slice_section(report, dimension.label)
            if not section.strip() or "no se encontraron datos" in section.lower():
                combined.dimensions_without_data.append(dimension.id)
                continue

            all_evidence = list(self.store.evidence_for(role_id, dimension.id))
            known = {e.evidence_id for e in all_evidence}
            all_evidence += [e for e in self.store.evidence_for(role_id)
                             if e.evidence_id in _evidence_ids_in(section)
                             and e.evidence_id not in known]
            by_id = {e.evidence_id: e for e in all_evidence}

            system = prompts.EXTRACTOR_SYSTEM.format(
                dimension_ids=prompts.dimension_ids_literal())

            chunks = _split_bullets(section, self.BULLETS_PER_BATCH)
            recovered = 0
            for index, chunk in enumerate(chunks, 1):
                # Only the evidence THIS batch cites. Sending the whole
                # dimension dossier with every batch would bound the output but
                # multiply the input by the number of batches. The report marks
                # each bullet with its [ev_...], so a batch's needs are known.
                batch_evidence = [by_id[i] for i in _evidence_ids_in(chunk)
                                  if i in by_id]
                if not batch_evidence:
                    batch_evidence = all_evidence[:6]
                dossier = format_dossier(batch_evidence, limit=40_000)

                user = f"""\
CARGO: {role_name}
DIMENSION A EXTRAER: {dimension.label} (`{dimension.id}`)
Definicion: {dimension.definition}
INCLUYE: {dimension.include}
EXCLUYE: {dimension.exclude}
Subtipos validos: {list(dimension.subtypes) or 'null'}

## SECCION DEL INFORME (parte {index} de {len(chunks)})
{chunk}

## DOSSIER DE EVIDENCIA (de aqui salen los `quotes` literales)
{dossier}

Extrae los items atomicos de ESTA PARTE. Usa dimension_id='{dimension.id}' en todos.
Responde UNICAMENTE con el objeto JSON. No expliques tu razonamiento.
"""
                try:
                    batch = self.llm.structured(system, user, ExtractionBatch,
                                                max_tokens=16000)
                except Exception as exc:
                    self.store.log(
                        role_id, f"extraction:{dimension.id}:{index}/{len(chunks)}",
                        f"FAILED: {exc}")
                    continue
                for item in batch.items:
                    item.dimension_id = dimension.id
                combined.items.extend(batch.items)
                combined.dimensions_without_data.extend(batch.dimensions_without_data)
                recovered += len(batch.items)
            self.store.log(role_id, f"extraction:{dimension.id}",
                           f"{recovered} items from {len(chunks)} batch(es)")
        return combined


# =========================================================================
# Shared helpers
# =========================================================================
# Authority order within a tier. Alphabetical order by source_id put cinterfor
# and esco ahead of onet, so once a dimension accumulated more chunks than the
# budget, O*NET fell out of the cut and the writer reported "no data" for a
# dimension whose best evidence was sitting in the database. Rank is explicit
# now; anything unlisted sorts last.
SOURCE_AUTHORITY: dict[str, int] = {
    "onet": 0,          # survey-based, per-descriptor Importance and Level
    "esco": 1,          # separates knowledge from skill, essential from optional
    "ocupacol": 2,      # Colombian classification: the local standard
    "sena": 3,
    "cinterfor": 4,
    "linkedin": 5, "indeed": 6, "elempleo": 7,
    "computrabajo": 8, "occmundial": 9,
}


def _by_authority(evidence: list[Evidence]) -> list[Evidence]:
    return sorted(evidence, key=lambda e: (
        e.tier.value,
        SOURCE_AUTHORITY.get(e.source_id, 99),
        e.url, e.chunk_index))


def format_dossier(evidence: list[Evidence], limit: int = MAX_DOSSIER_CHARS,
                   presorted: bool = False) -> str:
    """
    Tier A first, then source authority: if the budget forces truncation, what
    gets dropped must be the job ads, never the occupational dictionary.

    `presorted=True` keeps the caller's order, used when the selection already
    encodes a judgement — such as the chunks a sub-agent chose to cite.
    """
    if not presorted:
        evidence = _by_authority(evidence)
    parts, total = [], 0
    for ev in evidence:
        header = (f"[{ev.evidence_id}] [TIER {ev.tier.value}] [{ev.source_id}] "
                  f"{ev.title[:110]}\nURL: {ev.url}")
        if ev.published_on:
            header += f"\nFecha: {ev.published_on.isoformat()}"
        block = f"{header}\n---\n{ev.text}\n"
        if total + len(block) > limit:
            parts.append(f"\n[... {len(evidence) - len(parts)} fragmentos omitidos "
                         "por longitud ...]")
            break
        parts.append(block)
        total += len(block)
    return "\n".join(parts)


def _slice_section(report: str, label: str) -> str:
    """Isolate one report section by its heading. Tolerant of formatting variants."""
    lines = report.split("\n")
    key = _fold(label)
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*#{1,4}\s|^\s*\*\*|^\s*\d+[\.\)]\s", line) and key in _fold(line):
            start = i
            break
    if start is None:
        return ""
    other_labels = [_fold(d.label) for d in DIMENSIONS if _fold(d.label) != key]
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if re.match(r"^\s*#{1,4}\s|^\s*\d+[\.\)]\s+\*{0,2}[A-ZÁÉÍÓÚ]", line):
            if any(other in _fold(line) for other in other_labels):
                return "\n".join(lines[start:j])
    return "\n".join(lines[start:])


def _split_bullets(section: str, per_batch: int) -> list[str]:
    """
    Split a report section into batches of bullets, keeping any heading with the
    first batch so the model retains context. Non-bullet lines ride along with
    the bullet above them, which preserves the indented definition lines.
    """
    lines = section.split("\n")
    heading: list[str] = []
    groups: list[list[str]] = []
    for line in lines:
        stripped = line.strip()
        is_bullet = stripped.startswith(("-", "•", "*")) or bool(
            re.match(r"^\d+[\.\)]\s", stripped))
        if is_bullet:
            groups.append([line])
        elif groups:
            groups[-1].append(line)
        else:
            heading.append(line)
    if not groups:
        return [section]

    batches: list[str] = []
    for start in range(0, len(groups), per_batch):
        block = "\n".join("\n".join(g) for g in groups[start:start + per_batch])
        batches.append("\n".join(heading) + "\n" + block if start == 0 else block)
    return batches


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _evidence_ids_in(text: str) -> set[str]:
    return set(re.findall(r"ev_[0-9a-f]{16}", text))

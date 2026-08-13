"""
Phase 3 agents.

Same skeleton as phase 1 — planner, parallel researchers with isolated context,
supervisor loop, writer — reused from `core/`. Three things exist here that
phase 1 has no analogue for, and they are what make this layer trustworthy:

  StructuralMapper   decides whether a resemblance is causal or superficial.
                     Phase 1 never had to judge that.
  NegativeCaseAgent  a sub-agent whose job is the opposite of its peers':
                     find the case where the same action failed.
  Refuter            phase 1's supervisor only ever asks "do I have enough?",
                     never "is this wrong?". Nobody there tries to knock down
                     what was produced.

One gate is deliberately inverted. G5 rewards multi-source consensus: more
sources, more confidence. That is wrong here. A single peer-reviewed
longitudinal study outweighs five agreeing blog posts, so weight comes from
source quality and study design, not from counting.

G7 transfers with a different meaning: finding no precedent is a legitimate
result, and often a valuable one. If the organisation is doing something with no
documented comparable case, a board would want to know precisely that.
"""
from __future__ import annotations

import concurrent.futures as cf
import logging
import os
from typing import Any

import yaml
from pydantic import BaseModel, Field

from ..core.llm import LLM, extractor as extractor_llm, reasoner as reasoner_llm
from ..core.schemas import (
    ContrastKind, Evidence, Hypothesis, Observation, Precedent, Refutation,
    RefutationVerdict, SimilarityCriterion, Tier,
)
from ..core.store import EvidenceStore
from ..sources.web import WebSearch, results_to_evidence
from . import prompts

log = logging.getLogger("aletheia.phase3")

# Dossier budget in characters, same unit and same reasoning as phase 1's
# MAX_DOSSIER_CHARS: the limit exists for the model's context window, not as
# rationing. ~300k chars is roughly 75k tokens.
MAX_PRECEDENT_DOSSIER_CHARS = int(
    os.getenv("ALETHEIA_PRECEDENT_DOSSIER_CHARS", "300000"))

# The refuter thinks before it answers, and the reasoning counts against the
# same budget as the output. On the last run H1 produced 18,382 characters of
# reasoning and hit the 4,000-token ceiling with nothing left to write the
# verdict with, so the hypothesis with the most content was the one that never
# got evaluated.
REFUTER_MAX_TOKENS = int(os.getenv("ALETHEIA_REFUTER_MAX_TOKENS", "12000"))

# The four collection streams, in the order the dossier presents them. The
# source_id is what carries stream identity through the store and back.
PRECEDENT_STREAMS: dict[str, str] = {
    "precedent_academic": "ACADEMICA Y CIENTIFICA",
    "precedent_institutional": "INSTITUCIONAL Y GUBERNAMENTAL",
    "precedent_domain_authority": "AUTORIDAD DE DOMINIO",
    "precedent_negative": "CASOS NEGATIVOS (donde la accion fallo)",
}


# =========================================================================
# Source registry for precedents
# =========================================================================
class PrecedentSources:
    def __init__(self, path: str = "config/precedent_sources.yaml"):
        cfg = yaml.safe_load(open(path, encoding="utf-8"))
        self.thresholds: dict[str, Any] = cfg["thresholds"]
        self.tiers: list[dict] = cfg["tiers"]
        self.excluded_domains: list[str] = cfg.get("excluded_domains", [])
        self.excluded_patterns: list[str] = cfg.get("excluded_patterns", [])

    def domains_for(self, kind: str) -> list[str]:
        return [d for t in self.tiers if t["kind"] == kind for d in t["domains"]]

    def weight_for(self, kind: str) -> float:
        for tier in self.tiers:
            if tier["kind"] == kind:
                return float(tier["weight"])
        return 0.3

    def is_excluded(self, url: str, title: str = "") -> bool:
        if any(d in url for d in self.excluded_domains):
            return True
        haystack = f"{url} {title}".lower()
        return any(p in haystack for p in self.excluded_patterns)


# =========================================================================
# Dossier assembly — ported from phase 1
# =========================================================================
def _by_authority(evidence: list[Evidence]) -> list[Evidence]:
    """
    Tier first, then a stable key. The stable key matters as much as the tier:
    `collect` appends streams in thread-completion order, so without it the same
    evidence set produces a different dossier on every run.
    """
    return sorted(evidence, key=lambda e: (e.tier.value, e.url, e.chunk_index))


def _fill(evidence: list[Evidence], limit: int) -> str:
    parts: list[str] = []
    total = 0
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


def format_precedent_dossier(evidence: list[Evidence],
                             limit: int = MAX_PRECEDENT_DOSSIER_CHARS) -> str:
    """
    One budget per stream, not one budget for the pile.

    A flat `evidence[:60]` is the same bug phase 1 already paid for twice: the
    truncated dossier that hid whole dimensions from the writer, and the
    alphabetical order that dropped O*NET behind cinterfor. Here it is worse than
    a lost dimension. The four streams arrive through `as_completed`, so which
    ones survive a global cut depends on which thread finished first — and the
    negative stream, the one that exists precisely to counter survivorship bias,
    is the one with no domain filter and therefore the least predictable
    latency. Losing it does not look like a failure. It looks like a set of
    precedents where the action always worked.

    Only streams that actually returned something take a share, so a silent
    stream widens the others instead of wasting its slice.
    """
    if not evidence:
        return ""
    groups: dict[str, list[Evidence]] = {}
    for ev in evidence:
        groups.setdefault(ev.source_id, []).append(ev)

    ordered = [sid for sid in PRECEDENT_STREAMS if groups.get(sid)]
    ordered += sorted(sid for sid in groups if sid not in PRECEDENT_STREAMS)
    if not ordered:
        return ""

    share = limit // len(ordered)
    blocks: list[str] = []
    for source_id in ordered:
        selected = _by_authority(groups[source_id])
        label = PRECEDENT_STREAMS.get(source_id, source_id)
        blocks.append(
            f"\n{'=' * 70}\nFUENTE: {label} ({len(selected)} fragmentos)\n"
            f"{'=' * 70}\n" + _fill(selected, share))
    return "\n".join(blocks)


# =========================================================================
# Structured outputs
# =========================================================================
class HypothesisBatch(BaseModel):
    hypotheses: list[Hypothesis] = Field(default_factory=list)


class SearchPlan(BaseModel):
    similarity: SimilarityCriterion
    knowledge_areas: list[str] = Field(default_factory=list)
    objective: str = ""
    subtopics: list[str] = Field(default_factory=list)
    academic_queries: list[str] = Field(default_factory=list)
    institutional_queries: list[str] = Field(default_factory=list)
    domain_authority: str = Field(
        default="", description="Named governing body of the field, if any.")
    domain_queries: list[str] = Field(default_factory=list)
    negative_case_queries: list[str] = Field(
        default_factory=list,
        description="Queries aimed at cases where the action FAILED. Mandatory.")


class PrecedentBatch(BaseModel):
    precedents: list[Precedent] = Field(default_factory=list)


class MappingVerdict(BaseModel):
    structural_match: bool
    match_reasoning: str = Field(..., max_length=1200)


# =========================================================================
# 1. HYPOTHESISER
# =========================================================================
class Hypothesiser:
    def __init__(self, llm: LLM | None = None):
        self.llm = llm or reasoner_llm()

    def propose(self, inventory_block: str, observations: list[Observation],
                context: str, strategy_text: str = "") -> list[Hypothesis]:
        observed = "\n".join(
            f"[{o.observation_id}] ({o.kind.value}) {o.label}\n   {o.detail}"
            for o in observations)
        strategy_block = (f"\n## ESTRATEGIA DECLARADA\n{strategy_text[:20000]}"
                          if strategy_text.strip() else
                          "\n## ESTRATEGIA DECLARADA\n(no se cargo documento; el "
                          "contraste contra lo declarado no esta disponible)")
        user = f"""\
## CONTEXTO DE LA ORGANIZACION
{context}
{strategy_block}

## OBSERVACIONES MECANICAS
{observed}

## INVENTARIO INTERNO COMPLETO (sin resumir)
{inventory_block}

Formula entre 3 y 6 hipotesis estrategicas. Cita las observaciones por su
observation_id en `observation_ids`.
"""
        batch = self.llm.structured(prompts.HYPOTHESIS_SYSTEM, user,
                                    HypothesisBatch, max_tokens=16000)
        known = {o.observation_id for o in observations}
        for hypothesis in batch.hypotheses:
            hypothesis.observation_ids = [
                o for o in hypothesis.observation_ids if o in known]
        return batch.hypotheses


# =========================================================================
# 2. PRECEDENT RESEARCHER
# =========================================================================
class PrecedentResearcher:
    def __init__(self, store: EvidenceStore, sources: PrecedentSources,
                 reasoner: LLM | None = None, extractor: LLM | None = None,
                 searcher: WebSearch | None = None):
        self.store = store
        self.sources = sources
        self.reasoner = reasoner or reasoner_llm()
        self.extractor = extractor or extractor_llm()
        self.searcher = searcher or WebSearch(store=store)

    # --------------------------------------------------------------- plan
    def plan(self, hypothesis: Hypothesis, context: str) -> SearchPlan:
        user = f"""\
## HIPOTESIS
{hypothesis.statement}

## EVIDENCIA OBSERVADA
{hypothesis.observed}

## LO QUE SUGIERE
{hypothesis.suggests}

## CONTEXTO DE LA ORGANIZACION
{context}

Planifica la busqueda de precedentes siguiendo los seis pasos.
"""
        return self.reasoner.structured(prompts.PRECEDENT_PLANNER, user,
                                        SearchPlan, max_tokens=8000)

    # ------------------------------------------------------------ collect
    def collect(self, hypothesis_id: str, plan: SearchPlan) -> list[Evidence]:
        """
        Four streams in parallel. The fourth is adversarial: it looks for the
        case where the same action failed. Without it the search returns
        successes — that is what gets published — and the reasoner concludes the
        action works.

        Results come back in completion order and stay that way here. Ordering
        is the dossier's job, not this one's, and `format_precedent_dossier`
        regroups by stream before anything is cut.
        """
        jobs: list[tuple[str, list[str], list[str]]] = [
            ("academic", plan.academic_queries, self.sources.domains_for("academic")),
            ("institutional", plan.institutional_queries,
             self.sources.domains_for("institutional")),
            ("domain_authority", plan.domain_queries, []),
            ("negative", plan.negative_case_queries, []),
        ]
        evidence: list[Evidence] = []
        collected_by_stream: dict[str, int] = {}
        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(self._one_stream, kind, queries, domains): kind
                       for kind, queries, domains in jobs if queries}
            for future in cf.as_completed(futures):
                kind = futures[future]
                try:
                    got = future.result()
                    evidence.extend(got)
                    collected_by_stream[kind] = len(got)
                except Exception as exc:
                    collected_by_stream[kind] = 0
                    log.warning("precedent stream %s failed: %s", kind, exc)

        for kind, _, _ in jobs:
            if collected_by_stream.get(kind, 0) == 0:
                # Named rather than left implicit: an empty stream changes what
                # the extractor can find, and "no failed case exists" and "we
                # never looked" must not read the same downstream.
                log.warning("[%s] stream %s returned nothing", hypothesis_id, kind)
        log.info("[%s] evidence by stream: %s", hypothesis_id, collected_by_stream)

        self.store.save_evidence_batch(evidence, f"hyp:{hypothesis_id}",
                                       "precedent", origin="precedent")
        return evidence

    def _one_stream(self, kind: str, queries: list[str],
                    domains: list[str]) -> list[Evidence]:
        out: list[Evidence] = []
        source_id = "precedent_negative" if kind == "negative" else f"precedent_{kind}"
        tier = Tier.A if kind in ("academic", "institutional") else Tier.B
        for query in queries[:4]:
            results = self.searcher.search(query, domains=domains or None, limit=5)
            results = [r for r in results
                       if not self.sources.is_excluded(r.get("url", ""),
                                                       r.get("title", ""))]
            out.extend(results_to_evidence(results, source_id, tier,
                                           self.searcher, max_chunks_per_url=3))
        return out

    # ------------------------------------------------------------ extract
    def extract(self, hypothesis: Hypothesis, evidence: list[Evidence]) -> list[Precedent]:
        if not evidence:
            return []
        dossier = format_precedent_dossier(evidence)
        user = f"""\
## HIPOTESIS
{hypothesis.statement}

## MECANISMO CAUSAL BUSCADO
{hypothesis.similarity.causal_mechanism if hypothesis.similarity else "(sin declarar)"}

## FRAGMENTOS
{dossier}

Extrae los precedentes. Recuerda: sin resultado posterior no es un precedente.
"""
        try:
            batch = self.extractor.structured(prompts.PRECEDENT_EXTRACTOR, user,
                                              PrecedentBatch, max_tokens=8000)
        except Exception as exc:
            log.warning("precedent extraction failed: %s", exc)
            return []
        known = {e.evidence_id for e in evidence}
        valid: list[Precedent] = []
        for precedent in batch.precedents:
            precedent.evidence_ids = [i for i in precedent.evidence_ids if i in known]
            if precedent.evidence_ids:
                valid.append(precedent)

        # Failed cases first before the cap bites. The extractor prompt says they
        # are as valuable as the successes; truncating in arrival order would
        # have thrown them out anyway, which is the same survivorship bias the
        # fourth stream was built to prevent, one step later.
        valid.sort(key=lambda p: 0 if p.succeeded is False else 1)
        cap = self.sources.thresholds["max_precedents_per_hypothesis"]
        if len(valid) > cap:
            log.info("%d precedents extracted, keeping %d (%d failed cases kept)",
                     len(valid), cap,
                     sum(1 for p in valid[:cap] if p.succeeded is False))
        return valid[:cap]


# =========================================================================
# 3. STRUCTURAL MAPPER — where most precedents should die
# =========================================================================
class StructuralMapper:
    def __init__(self, llm: LLM | None = None):
        self.llm = llm or reasoner_llm()

    def judge(self, hypothesis: Hypothesis, precedent: Precedent) -> Precedent:
        similarity = hypothesis.similarity
        user = f"""\
## MECANISMO CAUSAL DE LA HIPOTESIS
{similarity.causal_mechanism if similarity else "(sin declarar)"}

## RASGOS SUPERFICIALES QUE NO CUENTAN COMO SEMEJANZA
{", ".join(similarity.surface_traits) if similarity else "(sin declarar)"}

## CRITERIO DE SEMEJANZA DECLARADO ANTES DE BUSCAR
Califica: {", ".join(similarity.qualifies) if similarity else "-"}
Descalifica: {", ".join(similarity.disqualifies) if similarity else "-"}

## PRECEDENTE
Organizacion: {precedent.organisation}
Situacion: {precedent.situation}
Accion: {precedent.action}
Resultado: {precedent.outcome}

¿Es analogo estructuralmente o solo de superficie?
"""
        try:
            verdict = self.llm.structured(prompts.STRUCTURAL_MAPPER, user,
                                          MappingVerdict, max_tokens=2000)
            precedent.structural_match = verdict.structural_match
            precedent.match_reasoning = verdict.match_reasoning
        except Exception as exc:
            precedent.structural_match = None
            precedent.match_reasoning = f"(no evaluado: {exc})"
        return precedent

    def judge_all(self, hypothesis: Hypothesis,
                  parallelism: int = 4) -> list[Precedent]:
        with cf.ThreadPoolExecutor(max_workers=parallelism) as pool:
            return list(pool.map(lambda p: self.judge(hypothesis, p),
                                 hypothesis.precedents))


# =========================================================================
# 4. REFUTER — separate node, blind to upstream reasoning
# =========================================================================
class Refuter:
    """
    Built as its own agent on purpose. It receives the hypothesis and the
    evidence, never the argument that produced them: seeing the reasoning would
    mean inheriting it, and evaluating the coherence of an argument instead of
    the solidity of a finding.
    """

    def __init__(self, llm: LLM | None = None):
        self.llm = llm or reasoner_llm()

    @staticmethod
    def _precedent_line(precedent: Precedent) -> str:
        # Three states, not two. `structural_match` is None when the mapper's
        # call failed, and rendering that as "rechazada" told the refuter a
        # judgement had been made when none had.
        if precedent.structural_match is True:
            label = "analogia validada"
        elif precedent.structural_match is False:
            label = "analogia rechazada"
        else:
            label = "analogia NO EVALUADA"
        return (f"- {precedent.organisation}: {precedent.action} -> "
                f"{precedent.outcome} [{label}]")

    def challenge(self, hypothesis: Hypothesis, observations: list[Observation],
                  context: str) -> Refutation:
        relevant = [o for o in observations
                    if o.observation_id in hypothesis.observation_ids]
        evidence = "\n".join(f"- {o.label}: {o.detail}" for o in relevant) \
            or "(la hipotesis no cita observaciones)"
        precedent_block = "\n".join(
            self._precedent_line(p) for p in hypothesis.precedents) \
            or "(sin precedentes)"

        # Deliberately omitted: hypothesis.suggests and hypothesis.observed,
        # which carry the upstream argument.
        user = f"""\
## HIPOTESIS A REFUTAR
{hypothesis.statement}

## EVIDENCIA OBSERVADA (mecanica, sin interpretacion)
{evidence}

## PRECEDENTES ENCONTRADOS
{precedent_block}

## CONTEXTO
{context}

Busca la explicacion aburrida. Emite tu veredicto.
"""
        try:
            return self.llm.structured(prompts.REFUTER_SYSTEM, user,
                                       Refutation, max_tokens=REFUTER_MAX_TOKENS)
        except Exception as exc:
            log.warning("refutation failed for %s: %s", hypothesis.hypothesis_id, exc)
            # UNSUPPORTED used to be returned here, which made a failed call
            # indistinguishable from a judgement: on the last run H1 exhausted
            # its reasoning budget after 18,382 characters and reached the board
            # report as "discarded for insufficient evidence" — a verdict nobody
            # ever issued. NOT_EVALUATED says what happened instead, and the
            # report has to place it among the gaps rather than the discards.
            return Refutation(
                hypothesis_id=hypothesis.hypothesis_id,
                verdict=RefutationVerdict.NOT_EVALUATED,
                reasoning=f"No se pudo evaluar por fallo tecnico: {exc}. "
                          "Esto NO es un juicio sobre la hipotesis: nadie la "
                          "evaluo. No cuenta como descarte.")

    def challenge_all(self, hypotheses: list[Hypothesis],
                      observations: list[Observation], context: str,
                      parallelism: int = 3) -> dict[str, Refutation]:
        out: dict[str, Refutation] = {}
        with cf.ThreadPoolExecutor(max_workers=parallelism) as pool:
            futures = {pool.submit(self.challenge, h, observations, context): h
                       for h in hypotheses}
            for future in cf.as_completed(futures):
                hypothesis = futures[future]
                refutation = future.result()
                refutation.hypothesis_id = hypothesis.hypothesis_id
                out[hypothesis.hypothesis_id] = refutation
        return out

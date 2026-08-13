"""
Phase 2 — credential enrichment.

When someone reports "AWS Certified Solutions Architect – Associate", the
certificate name alone tells us little. Its published syllabus tells us a lot:
VPC design, IAM, high availability, cost optimisation. Recovering that surfaces
competencies people never think to list — nobody writes "IAM" on a form, they
write the certificate that proves it.

## The line this module must not cross

Two different kinds of claim are involved:

    "I hold certificate X"      -> the person stated it. INTERNAL evidence.
    "Certificate X teaches Y"   -> the vendor published it. EXTERNAL evidence.
    "Therefore the person knows Y"  -> OUR INFERENCE. Nobody stated it.

The third is useful and must never be presented as the first. A development plan
defended with "the system says she masters Kubernetes" collapses the moment
someone finds the underlying evidence was an eight-hour course.

So derived items carry `subtype = DERIVED_SUBTYPE`, two citations (the form
answer AND the syllabus page), and a confidence ceiling. The workbook renders
them in a separate block. Phase 3 may use them to *suggest* a match; it must not
count them as evidence of held competency without human confirmation.

## Cost

One search plus one extraction per distinct credential, cached by name across
people: in an organisation, the same certificate recurs constantly. Ten people
with the AWS certificate cost one lookup.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from ..core.llm import LLM, extractor as extractor_llm
from ..core.schemas import DERIVED_SUBTYPE, Evidence, RawItem, Tier
from ..core.store import EvidenceStore
from ..sources.web import WebSearch, chunk_text, results_to_evidence

# A derived item can never be as trustworthy as a declared one. This ceiling is
# applied after the normal quality gates compute confidence.
DERIVED_CONFIDENCE_CEILING = 0.60
MAX_DERIVED_PER_CREDENTIAL = 8

SYLLABUS_SYSTEM = """\
Eres un analista de credenciales. Recibes paginas web sobre UN curso o certificacion
y devuelves las competencias tecnicas y conocimientos que esa credencial acredita.

REGLAS:
- Solo puedes listar lo que aparece en los fragmentos. Si el temario no esta, dilo
  devolviendo una lista vacia. Tu conocimiento previo sobre la certificacion esta
  PROHIBIDO como fuente: es justo lo que estamos tratando de verificar.
- Cada competencia debe ser atomica: "Diseno de VPC" y "Gestion de IAM" son dos,
  no una.
- `quote` debe ser el fragmento LITERAL del temario que menciona esa competencia.
  Copia y pega. Si no lo encuentras textual, omite la competencia entera.
- `subtype` vale 'skill' (saber hacer con una herramienta o metodo) o
  'knowledge' (cuerpo teorico o de dominio).
- Maximo 8 competencias, las mas centrales del temario.
- No incluyas habilidades blandas, requisitos previos ni condiciones del examen.
"""


class DerivedCompetency(BaseModel):
    canonical_text: str = Field(..., max_length=200)
    subtype: str = "skill"
    quote: str = Field(..., max_length=280)
    evidence_id: str = ""


class SyllabusExtraction(BaseModel):
    competencies: list[DerivedCompetency] = Field(default_factory=list)
    syllabus_found: bool = True


@dataclass
class EnrichmentReport:
    credentials_seen: int = 0
    credentials_resolved: int = 0
    derived_items: int = 0
    cache_hits: int = 0
    not_found: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"Credentials: {self.credentials_seen} seen, "
                f"{self.credentials_resolved} resolved, {self.cache_hits} cached\n"
                f"Derived items: {self.derived_items}\n"
                + (f"No syllabus found: {', '.join(self.not_found)}"
                   if self.not_found else ""))


class CredentialEnricher:
    def __init__(self, store: EvidenceStore, llm: LLM | None = None,
                 searcher: WebSearch | None = None, max_results: int = 3):
        self.store = store
        self.llm = llm or extractor_llm()
        self.searcher = searcher or WebSearch(store=store)
        self.max_results = max_results
        # Keyed by normalised credential name — the same certificate recurs
        # across an organisation and must cost one lookup, not one per person.
        self._cache: dict[str, list[DerivedCompetency]] = {}

    # =====================================================================
    def enrich(self, role_id: str, credentials: list[RawItem],
               report: EnrichmentReport | None = None
               ) -> tuple[list[RawItem], list[Evidence], EnrichmentReport]:
        """
        `credentials` are the declared course/certificate items. Returns the
        derived competency items plus the syllabus evidence they cite.
        """
        report = report or EnrichmentReport()
        derived: list[RawItem] = []
        evidence: list[Evidence] = []

        for credential in credentials:
            report.credentials_seen += 1
            key = _normalise(credential.canonical_text)
            if key in self._cache:
                report.cache_hits += 1
                competencies = self._cache[key]
            else:
                competencies, syllabus_evidence = self._resolve(
                    role_id, credential.canonical_text)
                evidence.extend(syllabus_evidence)
                self._cache[key] = competencies
                if competencies:
                    report.credentials_resolved += 1
                else:
                    report.not_found.append(credential.canonical_text[:60])

            for competency in competencies:
                # Two citations: what the person declared, and what the syllabus
                # says. Either one alone would misrepresent the claim.
                evidence_ids = list(credential.evidence_ids)
                quotes = list(credential.quotes)
                if competency.evidence_id:
                    evidence_ids.append(competency.evidence_id)
                    quotes.append(competency.quote)
                derived.append(RawItem(
                    dimension_id="technical_skills_knowledge",
                    subtype=DERIVED_SUBTYPE,
                    canonical_text=competency.canonical_text,
                    definition=(f"Inferido de la credencial declarada: "
                                f"{credential.canonical_text}. "
                                f"Tipo original: {competency.subtype}."),
                    person_id=credential.person_id,
                    evidence_ids=evidence_ids, quotes=quotes))
                report.derived_items += 1

        return derived, evidence, report

    # ---------------------------------------------------------------------
    def _resolve(self, role_id: str,
                 credential: str) -> tuple[list[DerivedCompetency], list[Evidence]]:
        query = f"{credential} temario contenidos objetivos de aprendizaje"
        results = self.searcher.search(query, limit=self.max_results)
        if not results:
            results = self.searcher.search(f"{credential} syllabus exam guide",
                                           limit=self.max_results)
        if not results:
            return [], []

        evidence = results_to_evidence(results, "credential_web", Tier.C,
                                       self.searcher, max_chunks_per_url=2)
        if not evidence:
            return [], []
        # Syllabus pages are web evidence, but they belong to the internal
        # pipeline: phase 1 must not treat a course outline as an occupational
        # standard.
        self.store.save_evidence_batch(evidence, role_id,
                                       "technical_skills_knowledge",
                                       origin="internal")

        dossier = "\n\n".join(
            f"[{e.evidence_id}] {e.title[:100]}\nURL: {e.url}\n---\n{e.text}"
            for e in evidence[:8])
        user = (f"CREDENCIAL: {credential}\n\n"
                f"FRAGMENTOS WEB:\n{dossier}\n\n"
                "Extrae las competencias tecnicas y conocimientos que esta credencial "
                "acredita, con su cita literal y el evidence_id correspondiente.")
        try:
            extraction = self.llm.structured(SYLLABUS_SYSTEM, user,
                                             SyllabusExtraction, max_tokens=4000)
        except Exception:
            return [], evidence

        known_ids = {e.evidence_id for e in evidence}
        valid = [c for c in extraction.competencies[:MAX_DERIVED_PER_CREDENTIAL]
                 if c.evidence_id in known_ids or not c.evidence_id]
        return valid, evidence


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()

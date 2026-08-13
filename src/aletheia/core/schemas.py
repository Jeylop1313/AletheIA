"""
AletheIA data contract.

Everything crossing an agent boundary passes through here. If it does not
validate, it does not pass. This is the first line of defence against
hallucination: a model can invent prose, but it cannot invent an `evidence_id`
that exists in the store.

Phase-agnostic by design. `Item.origin` distinguishes external (phase 1) from
internal (phase 2) evidence; phase 3 matches items across both.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------
class Tier(str, Enum):
    A = "A"   # official occupational dictionary
    B = "B"   # job board / labour market
    C = "C"   # consultancy / specialised media


TIER_WEIGHT: dict[Tier, float] = {Tier.A: 1.00, Tier.B: 0.45, Tier.C: 0.25}


class Evidence(BaseModel):
    """A text fragment ACTUALLY retrieved from a source that was ACTUALLY read."""
    evidence_id: str = ""
    url: str
    source_id: str
    tier: Tier
    title: str = ""
    text: str
    published_on: Optional[date] = None
    captured_at: datetime = Field(default_factory=datetime.utcnow)
    language: str = "es"
    sha256: str = ""
    chunk_index: int = 0

    @model_validator(mode="after")
    def _seal(self):
        if not self.sha256:
            object.__setattr__(
                self, "sha256", hashlib.sha256(self.text.encode("utf-8")).hexdigest())
        if not self.evidence_id:
            seed = f"{self.url}|{self.chunk_index}|{self.sha256[:16]}"
            object.__setattr__(
                self, "evidence_id",
                "ev_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16])
        return self


# --------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------
class Origin(str, Enum):
    EXTERNAL = "external"   # phase 1 — occupational dictionaries and job boards
    INTERNAL = "internal"   # phase 2 — the internal form, answered by the incumbent


# Subtype reserved across dimensions for items nobody actually declared: they are
# inferred from a credential the person DID declare (a certificate, a course)
# plus external evidence about what that credential teaches.
#
# Keeping them separate is not bureaucracy. "Holds the AWS Solutions Architect
# certificate" is a statement by the person. "Therefore masters VPC and IAM" is
# our inference. Presenting the second as the first would mean defending a
# development plan on a competency nobody ever claimed.
DERIVED_SUBTYPE = "derived_from_credential"


class VerificationState(str, Enum):
    VERIFIED = "verified"
    SUSPECT = "suspect"
    REJECTED = "rejected"


class Citation(BaseModel):
    """Hard link between a claim and its evidence."""
    evidence_id: str
    url: str
    source_id: str
    tier: Tier
    quote: str = Field(
        ..., max_length=280,
        description="LITERAL fragment of source text supporting the item.")
    literal_ratio: float = Field(
        default=0.0, ge=0.0, le=1.0,
        description="Verified similarity between quote and actual chunk text (G3).")
    entailment: float = Field(
        default=0.0, ge=0.0, le=1.0,
        description="Degree to which the quote supports the item's canonical text (G4).")


class Item(BaseModel):
    """
    AletheIA's atomic unit. ONE competency, ONE credential, ONE function.
    Never a paragraph. Phases 2-4 operate on these, not on prose.
    """
    item_id: str = ""
    role_id: str
    dimension_id: str
    origin: Origin = Origin.EXTERNAL
    subtype: Optional[str] = None

    # Set for INTERNAL items only. A pseudonymous key derived from the
    # respondent's identifiers — never the identifiers themselves. Phase 1 items
    # leave it None: they describe an occupation, not a person.
    person_id: Optional[str] = None

    canonical_text: str = Field(
        ..., min_length=3, max_length=400,
        description="Normalised, self-contained statement of the item.")
    definition: Optional[str] = Field(
        default=None, max_length=1200,
        description="Definition or elaboration given by the source, if any.")
    level: Optional[str] = None            # e.g. 'essential' | 'desirable' | 'optional'
    numeric_value: Optional[float] = None  # e.g. minimum years of experience
    unit: Optional[str] = None             # e.g. 'years'

    # 1-10 rating the respondent gave. Deliberately its own field rather than
    # reusing numeric_value: phase 3 weights the gap by this, and it must not
    # collide with quantities like years of experience.
    criticality: Optional[float] = Field(default=None, ge=0, le=10)

    citations: list[Citation] = Field(default_factory=list)

    # Computed by the quality gates
    independent_sources: int = 0
    top_tier: Optional[Tier] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    state: VerificationState = VerificationState.SUSPECT
    rejection_reasons: list[str] = Field(default_factory=list)

    extracted_at: datetime = Field(default_factory=datetime.utcnow)

    @field_validator("canonical_text")
    @classmethod
    def _no_filler(cls, v: str) -> str:
        v = " ".join(v.split())
        filler = {"n/a", "na", "none", "not applicable", "-", "--", "null", "ninguno"}
        if v.strip().lower() in filler:
            raise ValueError("canonical_text is empty or filler")
        return v

    @model_validator(mode="after")
    def _seal(self):
        if not self.item_id:
            seed = (f"{self.role_id}|{self.dimension_id}|{self.origin.value}"
                    f"|{self.person_id or ''}|{self.canonical_text.lower()}")
            object.__setattr__(
                self, "item_id",
                "it_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16])
        return self


# --------------------------------------------------------------------------
# Research plan (planner output)
# --------------------------------------------------------------------------
class PlannedQuery(BaseModel):
    dimension_id: str
    source_id: str
    query: str
    language: Literal["es", "en"] = "es"
    priority: int = Field(default=1, ge=1, le=3)   # 1 = highest
    rationale: str = ""


class ResearchPlan(BaseModel):
    role_id: str
    role_name: str
    resolved_aliases: list[str] = Field(default_factory=list)
    onet_codes: list[str] = Field(default_factory=list)
    esco_uris: list[str] = Field(default_factory=list)
    queries: list[PlannedQuery] = Field(default_factory=list)
    planner_notes: str = ""

    def for_dimension(self, dimension_id: str) -> list[PlannedQuery]:
        return [q for q in self.queries if q.dimension_id == dimension_id]


# --------------------------------------------------------------------------
# Supervisor reflection
# --------------------------------------------------------------------------
class CoverageAssessment(BaseModel):
    dimension_id: str
    evidence_count: int
    tier_a_count: int
    tier_b_count: int
    sufficient: bool
    gaps: list[str] = Field(default_factory=list)
    suggested_queries: list[str] = Field(default_factory=list)


class SupervisorDecision(BaseModel):
    keep_going: bool
    reasoning: str
    assessments: list[CoverageAssessment] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Per-role dossier
# --------------------------------------------------------------------------
class RoleDossier(BaseModel):
    role_id: str
    role_name: str
    report_markdown: str = ""
    items: list[Item] = Field(default_factory=list)
    dimensions_without_data: list[str] = Field(default_factory=list)
    evidence_count: int = 0
    url_count: int = 0
    iterations: int = 0
    generated_at: datetime = Field(default_factory=datetime.utcnow)

    def items_for(self, dimension_id: str) -> list[Item]:
        return [i for i in self.items if i.dimension_id == dimension_id]


# Raw extractor output, BEFORE the quality gates.
class RawItem(BaseModel):
    dimension_id: str
    subtype: Optional[str] = None
    canonical_text: str
    definition: Optional[str] = None
    level: Optional[str] = None
    numeric_value: Optional[float] = None
    unit: Optional[str] = None
    criticality: Optional[float] = None
    person_id: Optional[str] = None
    evidence_ids: list[str] = Field(default_factory=list)
    quotes: list[str] = Field(default_factory=list)


class ExtractionBatch(BaseModel):
    items: list[RawItem] = Field(default_factory=list)
    dimensions_without_data: list[str] = Field(default_factory=list)


# ==========================================================================
# Phase 3 — reasoning layer
# ==========================================================================
class ContrastKind(str, Enum):
    """
    The three frames a finding can be read against. Data alone means nothing;
    meaning comes from the contrast.
    """
    STANDARD = "standard"     # vs the occupational reference (always available)
    STRATEGY = "strategy"     # vs declared OKRs        (optional input)
    HISTORY = "history"       # vs the previous run     (optional, 2nd run on)


class Observation(BaseModel):
    """
    A pattern read off the raw internal inventory. Purely mechanical — counts
    and comparisons, no model involved. This is what a hypothesis must rest on.
    """
    observation_id: str = ""
    kind: ContrastKind
    label: str = Field(..., max_length=200)
    detail: str = Field(..., max_length=1200)
    role_ids: list[str] = Field(default_factory=list)
    item_ids: list[str] = Field(default_factory=list)
    people: int = 0
    max_criticality: Optional[float] = None
    single_person: bool = False

    @model_validator(mode="after")
    def _seal(self):
        if not self.observation_id:
            seed = f"{self.kind.value}|{self.label.lower()}|{sorted(self.role_ids)}"
            object.__setattr__(
                self, "observation_id",
                "ob_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12])
        return self


class SimilarityCriterion(BaseModel):
    """
    Written before searching for precedents, never after.

    Analogies built on surface similarity are the documented failure mode —
    the one that helped sink Enron. Forcing the causal mechanism to be stated
    up front is what separates Intel learning from the steel minimills from a
    diversification justified by a loose resemblance.
    """
    causal_mechanism: str = Field(..., max_length=800)
    surface_traits: list[str] = Field(default_factory=list)   # explicitly NOT the criterion
    qualifies: list[str] = Field(default_factory=list)
    disqualifies: list[str] = Field(default_factory=list)


class Precedent(BaseModel):
    organisation: str = Field(..., max_length=200)
    situation: str = Field(..., max_length=800)
    action: str = Field(..., max_length=800)
    outcome: str = Field(..., max_length=800)
    succeeded: Optional[bool] = None      # None = outcome unclear in the source
    source_kind: str = "academic"         # academic | institutional | domain_authority
    evidence_ids: list[str] = Field(default_factory=list)
    quotes: list[str] = Field(default_factory=list)
    structural_match: Optional[bool] = None
    match_reasoning: str = ""


class Hypothesis(BaseModel):
    hypothesis_id: str = ""
    statement: str = Field(..., max_length=400)
    observed: str = Field(..., max_length=1500)
    suggests: str = Field(..., max_length=1500)
    would_refute: str = Field(
        ..., max_length=800,
        description="The evidence that would knock this down. Mandatory: a "
                    "hypothesis that cannot be refuted is not a hypothesis.")
    enables_decision: str = Field(..., max_length=800)
    observation_ids: list[str] = Field(default_factory=list)
    role_ids: list[str] = Field(default_factory=list)
    contrasts_used: list[ContrastKind] = Field(default_factory=list)
    similarity: Optional[SimilarityCriterion] = None
    precedents: list[Precedent] = Field(default_factory=list)

    @model_validator(mode="after")
    def _seal(self):
        if not self.hypothesis_id:
            object.__setattr__(
                self, "hypothesis_id",
                "hy_" + hashlib.sha1(self.statement.lower().encode()).hexdigest()[:12])
        return self


class RefutationVerdict(str, Enum):
    SURVIVES = "survives"
    WEAKENED = "weakened"
    BORING_EXPLANATION = "boring_explanation"   # true but trivial; will not come back
    UNSUPPORTED = "unsupported"                 # thin evidence; may return with more data
    # Nobody judged it. A refuter whose call failed used to return UNSUPPORTED,
    # which put a technical failure on the discard table wearing the clothes of
    # a verdict. This state is not a discard and must not be reported as one.
    NOT_EVALUATED = "not_evaluated"


class Refutation(BaseModel):
    hypothesis_id: str
    verdict: RefutationVerdict
    reasoning: str = Field(..., max_length=2000)
    alternative_explanations: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)


class StrategicReport(BaseModel):
    generated_at: datetime = Field(default_factory=datetime.utcnow)
    roles_covered: list[str] = Field(default_factory=list)
    people_count: int = 0
    contrasts_available: list[ContrastKind] = Field(default_factory=list)
    survived: list[Hypothesis] = Field(default_factory=list)
    discarded: list[tuple[Hypothesis, Refutation]] = Field(default_factory=list)
    # Three outcomes, not two. A hypothesis nobody could evaluate is neither a
    # finding nor a discard, and collapsing it into `discarded` is how a failed
    # call reached a board report as "insufficient evidence".
    not_evaluated: list[tuple[Hypothesis, Refutation]] = Field(default_factory=list)
    data_gaps: list[str] = Field(default_factory=list)

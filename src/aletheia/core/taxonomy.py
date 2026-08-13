"""
Canonical definition of AletheIA's six competency dimensions.

Shared by every phase: phase 1 fills them from external sources, phase 2 from
internal ones, phase 3 matches across them, phase 4 reasons over the gaps.

Note: the original JobBank workbook had seven dimensions. `Technical Skills` and
`Knowledge` are merged here into one, keeping a per-item `subtype` so the two can
still be separated later without re-running any research.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Dimension:
    id: str
    label: str                  # column header written to the workbook
    definition: str             # injected into the researcher sub-agent
    include: str                # what counts as a valid item
    exclude: str                # what does not (prevents overlap between dimensions)
    subtypes: tuple[str, ...] = ()
    preferred_sources: tuple[str, ...] = ()


DIMENSIONS: tuple[Dimension, ...] = (
    Dimension(
        id="academic_credentials",
        label="Titulos Academicos",
        definition=(
            "Formal education credentials (technical, technologist, bachelor, "
            "specialisation, master, doctorate) and accreditable professional "
            "certifications that sources report as required or expected for the role."
        ),
        include=(
            "Name of a formal degree or programme, its educational level, and whether "
            "the source marks it as mandatory, desirable or alternative. Also "
            "professional certifications with an identifiable issuing body."
        ),
        exclude=(
            "No skills, informal courses or loose knowledge areas. "
            "'Knows Python' is not an academic credential."
        ),
        subtypes=("degree", "certification", "education_level"),
        preferred_sources=("onet", "ocupacol", "sena", "linkedin", "indeed"),
    ),
    Dimension(
        id="behavioral_competencies",
        label="Competencias Conductuales",
        definition=(
            "Soft, transversal or socio-emotional competencies: behavioural attributes "
            "that predict performance independently of any specific technology."
        ),
        include=(
            "A competency phrased as observable behaviour (effective communication, "
            "critical thinking, adaptability, collaboration, stress tolerance, "
            "achievement orientation), ideally with the source's own definition."
        ),
        exclude=(
            "No tools, languages, frameworks, technical methods or domain knowledge. "
            "'Proficiency with Kubernetes' is NOT behavioural."
        ),
        subtypes=("behavioral_competency",),
        preferred_sources=("onet", "esco", "ocupacol", "cinterfor"),
    ),
    Dimension(
        id="technical_skills_knowledge",
        label="Competencias Tecnicas y Conocimientos",
        definition=(
            "MERGED DIMENSION. Covers (a) technical skills: applied ability to do "
            "something with a tool, language, framework or method; and (b) knowledge: "
            "theoretical or practical bodies of understanding the person must hold."
        ),
        include=(
            "Tools, languages, frameworks, platforms, techniques, methodologies, "
            "theories and domains. Every item MUST carry subtype='skill' (know-how) "
            "or subtype='knowledge' (know-that)."
        ),
        exclude=(
            "No personality traits, no academic credentials. Not the task performed "
            "with the tool either — that belongs to job functions."
        ),
        subtypes=("skill", "knowledge"),
        preferred_sources=("onet", "esco", "ocupacol", "sena", "linkedin", "indeed"),
    ),
    Dimension(
        id="job_functions",
        label="Funciones",
        definition=(
            "Concrete activities and tasks the person PERFORMS day to day, as defined "
            "by occupational standards and job descriptions."
        ),
        include=(
            "A statement describing an operational action ('design training pipelines', "
            "'evaluate models against benchmarks'), with frequency or criticality when "
            "the source reports it."
        ),
        exclude=(
            "Not what the person is ACCOUNTABLE for, nor decision authority — those are "
            "responsibilities. Rule of thumb: function = 'does'; responsibility = "
            "'answers for'."
        ),
        subtypes=("function",),
        preferred_sources=("onet", "esco", "ocupacol", "sena", "cinterfor"),
    ),
    Dimension(
        id="responsibilities",
        label="Responsabilidades",
        definition=(
            "Role obligations involving decision-making, authority, people leadership, "
            "resource or budget management, and regulatory compliance."
        ),
        include=(
            "Accountability statements: 'ensure', 'approve', 'oversee', 'answer to'. "
            "Scope (team, budget, critical systems) and autonomy level when specified."
        ),
        exclude="No operational tasks without a decision or accountability component.",
        subtypes=("responsibility",),
        preferred_sources=("onet", "ocupacol", "linkedin", "indeed"),
    ),
    Dimension(
        id="work_experience",
        label="Experiencia Laboral",
        definition=(
            "Level and type of prior experience required to enter the role: years, "
            "functional areas, company types and typical predecessor roles."
        ),
        include=(
            "Numeric range of years (min/max), functional area of origin, organisation "
            "type or size, and usual previous roles in the career path."
        ),
        exclude="No credentials, no competencies. Career trajectory only.",
        subtypes=("years", "experience_area", "predecessor_role", "company_type"),
        preferred_sources=("onet", "linkedin", "indeed", "computrabajo", "elempleo",
                           "occmundial"),
    ),
)

BY_ID: dict[str, Dimension] = {d.id: d for d in DIMENSIONS}
IDS: tuple[str, ...] = tuple(d.id for d in DIMENSIONS)


def get(dimension_id: str) -> Dimension:
    if dimension_id not in BY_ID:
        raise KeyError(f"Unknown dimension: {dimension_id}. Valid: {IDS}")
    return BY_ID[dimension_id]

"""Smoke test for the quality gates. Runs without any LLM or network call."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from aletheia.core.quality import QualityControl
from aletheia.core.schemas import (
    Evidence, ExtractionBatch, Origin, RawItem, RoleDossier, Tier)
from aletheia.core.store import EvidenceStore
from aletheia.export.jobbank_excel import write_jobbank
from aletheia.sources.web import SourceRegistry

DB = "out/test.db"
if os.path.exists(DB):
    os.remove(DB)
store = EvidenceStore(DB)
registry = SourceRegistry("config/sources.yaml")

onet = Evidence(
    url="https://www.onetonline.org/link/details/15-2051.00", source_id="onet",
    tier=Tier.A, title="O*NET Data Scientists",
    text=("Source: O*NET 30.3, file 'Education, Training, and Experience.txt'. "
          "- Bachelor's degree: 51.0% of respondents. - Master's degree: 28.0% of "
          "respondents. - Complex Problem Solving [Importance 4.12/5]: Identifying "
          "complex problems and reviewing related information to develop and evaluate "
          "options and implement solutions. - Python: programming language used for "
          "data analysis and machine learning."))
esco = Evidence(
    url="https://esco.ec.europa.eu/es/classification/occupation?uri=x", source_id="esco",
    tier=Tier.A, title="ESCO cientifico de datos",
    text=("ESCO occupation: cientifico de datos. - [ESSENTIAL] (knowledge) mineria de "
          "datos. - [ESSENTIAL] (skill/competence) aplicar tecnicas de analisis "
          "estadistico. - [ESSENTIAL] (skill/competence) comunicarse con un publico "
          "no cientifico."))
board = Evidence(
    url="https://co.linkedin.com/jobs/ml-engineer", source_id="linkedin", tier=Tier.B,
    title="Oferta ML Engineer",
    text=("Se requieren minimo 5 anos de experiencia en machine learning en produccion "
          "y dominio de Kubernetes."))

for ev, dim in [(onet, "academic_credentials"),
                (onet, "technical_skills_knowledge"),
                (esco, "technical_skills_knowledge"),
                (esco, "behavioral_competencies"),
                (board, "work_experience")]:
    store.save_evidence(ev, "test_role", dim)

batch = ExtractionBatch(items=[
    # Valid: exact literal quote, tier A
    RawItem(dimension_id="academic_credentials", subtype="degree",
            canonical_text="Bachelor's degree", evidence_ids=[onet.evidence_id],
            quotes=["Bachelor's degree: 51.0% of respondents"]),
    RawItem(dimension_id="technical_skills_knowledge", subtype="skill",
            canonical_text="Python", evidence_ids=[onet.evidence_id],
            quotes=["Python: programming language used for data analysis and machine learning"]),
    RawItem(dimension_id="technical_skills_knowledge", subtype="knowledge",
            canonical_text="Mineria de datos", level="esencial",
            evidence_ids=[esco.evidence_id],
            quotes=["[ESSENTIAL] (knowledge) mineria de datos"]),
    RawItem(dimension_id="technical_skills_knowledge", subtype="skill",
            canonical_text="Aplicar tecnicas de analisis estadistico", level="esencial",
            evidence_ids=[esco.evidence_id],
            quotes=["(skill/competence) aplicar tecnicas de analisis estadistico"]),
    # G2 trap: fabricated evidence_id
    RawItem(dimension_id="behavioral_competencies",
            canonical_text="Liderazgo transformacional",
            evidence_ids=["ev_0000000000000000"], quotes=["liderazgo transformacional"]),
    # G1 trap: no evidence_id at all
    RawItem(dimension_id="behavioral_competencies",
            canonical_text="Inteligencia emocional", evidence_ids=[], quotes=[]),
    # G3 trap: "paraphrased" quote absent from the source text
    RawItem(dimension_id="behavioral_competencies",
            canonical_text="Negociacion avanzada", evidence_ids=[esco.evidence_id],
            quotes=["El cargo exige habilidades de negociacion avanzada con proveedores"]),
    RawItem(dimension_id="behavioral_competencies",
            canonical_text="Comunicarse con un publico no cientifico", level="esencial",
            evidence_ids=[esco.evidence_id],
            quotes=["(skill/competence) comunicarse con un publico no cientifico"]),
    # Tier B only -> must clear a higher confidence floor
    RawItem(dimension_id="work_experience", subtype="years",
            canonical_text="Minimo 5 anos de experiencia en machine learning en produccion",
            numeric_value=5, unit="anos", evidence_ids=[board.evidence_id],
            quotes=["minimo 5 anos de experiencia en machine learning en produccion"]),
])

qc = QualityControl(store, registry.thresholds, judge=None, use_nli=False)
items, report = qc.run("test_role", batch, Origin.EXTERNAL)

print(report.summary(), "\n")
for detail in report.rejection_details:
    print("  ", detail)
print()
for item in items:
    print(f"  OK [{item.dimension_id:<28}] {item.canonical_text[:46]:<46} "
          f"conf={item.confidence:.2f} tier={item.top_tier.value}")

assert "G2_unknown_evidence_id" in report.rejections, "G2 failed to catch a fake id"
assert "G3_quote_not_literal" in report.rejections, "G3 failed to catch a paraphrase"
assert "G1_no_evidence_id" in report.rejections, "G1 failed to catch a missing id"

dossier = RoleDossier(role_id="test_role", role_name="AI/ML Research Scientist (TEST)",
                      items=items,
                      dimensions_without_data=report.dimensions_without_data,
                      evidence_count=5, url_count=3, iterations=1)
path = write_jobbank([dossier], "out/JobBank_demo.xlsx")
print(f"\nWorkbook -> {path}")
os.remove(DB)

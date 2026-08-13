"""Layer 1 of phase 3: no model, no network. Verifies that the rare signal survives."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from aletheia.core.schemas import ContrastKind, Evidence, ExtractionBatch, Origin, RawItem, Tier
from aletheia.core.quality import QualityControl
from aletheia.core.store import EvidenceStore
from aletheia.sources.web import SourceRegistry
from aletheia.phase3_reasoning.reading import (
    Inventory, contrast_history, contrast_standard, contrast_strategy, snapshot)

DB = "out/test_p3.db"
if os.path.exists(DB): os.remove(DB)
store = EvidenceStore(DB)
reg = SourceRegistry("config/sources.yaml")
th = dict(reg.thresholds); th["min_items_per_dimension"] = 1; th["min_confidence_tier_b_only"] = 0.0
qc = QualityControl(store, th, judge=None, use_nli=False)

def add(role, dim, text, origin, person=None, crit=None, source="internal_form", tier=Tier.A):
    ev = Evidence(url=f"form://{person or 'ext'}/{abs(hash(text))%9999}",
                  source_id=source, tier=tier, title=text[:40],
                  text=f"Pregunta: X\nRespuesta: {text}")
    store.save_evidence(ev, role, dim, origin=origin.value)
    items, _ = qc.run(role, ExtractionBatch(items=[RawItem(
        dimension_id=dim, canonical_text=text, person_id=person, criticality=crit,
        evidence_ids=[ev.evidence_id], quotes=[text])]), origin)
    store.save_items(items)

D = "technical_skills_knowledge"; F = "job_functions"

# --- perfil externo del cargo (fase 1) --------------------------------
for t in ["Machine learning", "Statistical analysis", "Programming"]:
    add("market_analyst", D, t, Origin.EXTERNAL, source="onet")

# --- LA AGUJA: una persona, un cargo, sin contraparte externa ---------
add("market_analyst", F, "Preparar el cuadrante comparativo de proveedores del sector",
    Origin.INTERNAL, person="p_1", crit=9.0)

# --- ruido con consenso: 3 personas, sí está en el estándar -----------
for p in ("p_1", "p_2", "p_3"):
    add("market_analyst", D, "Machine learning", Origin.INTERNAL, person=p, crit=8.0)

# --- convergencia en 3 cargos que no se hablan ------------------------
for role, p in (("market_analyst","p_1"), ("qa_lead","p_4"), ("customer_lead","p_5")):
    add(role, D, "Cumplimiento normativo y auditoria", Origin.INTERNAL, person=p, crit=8.0)

inv = Inventory(store)
obs = contrast_standard(inv, store)
print(f"conceptos={len(inv.entries)}  personas={inv.people}  observaciones={len(obs)}\n")
for o in obs:
    print(f"  ({o.kind.value}) {o.label[:62]:<62} personas={o.people}")

labels = " | ".join(o.label for o in obs)
assert "cuadrante comparativo" in labels, "LA AGUJA SE PERDIO"
assert any(o.single_person and o.max_criticality == 9.0 for o in obs), "no marcó dependencia"
assert "Convergencia" in labels, "no detectó convergencia"
print("\nOK: el hallazgo de una sola mención sobrevive; el consenso no lo tapa")

# --- contraste B: estrategia declarada --------------------------------
obs_b = contrast_strategy(inv, "Prioridad 2026: expansion a sectores regulados y cumplimiento normativo.")
print(f"\ncontraste B (con estrategia): {len(obs_b)} observaciones")
for o in obs_b[:3]: print("   ", o.label[:70])
assert contrast_strategy(inv, "") == [], "B debe apagarse sin documento"
print("OK: sin documento de estrategia, el contraste B se apaga solo")

# --- contraste C: movimiento entre corridas ---------------------------
before = snapshot(inv)
add("qa_lead", F, "Preparar el cuadrante comparativo de proveedores del sector", Origin.INTERNAL, person="p_4", crit=9.0)
add("customer_lead", F, "Preparar el cuadrante comparativo de proveedores del sector", Origin.INTERNAL, person="p_5", crit=8.0)
obs_c = contrast_history(Inventory(store), before)
print(f"\ncontraste C (2a corrida): {len(obs_c)} observaciones")
for o in obs_c: print("   ", o.label[:70], "|", o.detail[:60])
assert any("expansion" in o.label.lower() for o in obs_c), "no detectó expansión"
assert contrast_history(inv, {}) == [], "C debe apagarse sin historial"
print("\nOK: la expansión de 1 a 3 cargos se detecta sin que nadie la declare")
store.close(); os.remove(DB)

"""
Reproduces the failure that made the writer report "no data" for a dimension
whose evidence was in the database: 106 accumulated chunks, a 27-chunk budget,
and O*NET losing the cut to cinterfor and esco on alphabetical order.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from unittest.mock import MagicMock
from aletheia.core.schemas import Evidence, Origin, Tier
from aletheia.core.store import EvidenceStore
from aletheia.phase1_external.agents import Reporter, _by_authority

DB = "out/test_dossier.db"
if os.path.exists(DB): os.remove(DB)
store = EvidenceStore(DB)

ROLE, DIM = "r", "academic_credentials"
onet_ids = []
# 106 chunks, mirroring the real accumulation: many tier-A sources, O*NET last
# alphabetically among them.
for source in ("cinterfor", "esco", "ocupacol", "onet", "sena"):
    for i in range(21):
        ev = Evidence(url=f"https://{source}/p{i}", source_id=source, tier=Tier.A,
                      title=f"{source} {i}",
                      text=f"Fragmento de {source} numero {i}. " + "relleno " * 320)
        store.save_evidence(ev, ROLE, DIM)
        if source == "onet":
            onet_ids.append(ev.evidence_id)
for i in range(1):
    ev = Evidence(url=f"https://linkedin/{i}", source_id="linkedin", tier=Tier.B,
                  title="oferta", text="Oferta de empleo. " + "relleno " * 320)
    store.save_evidence(ev, ROLE, DIM)

total = len(store.evidence_for(ROLE, DIM))
print(f"fragmentos acumulados: {total}")

# --- ANTES: orden alfabetico -------------------------------------------
alpha = sorted(store.evidence_for(ROLE, DIM),
               key=lambda e: (e.tier.value, e.source_id, e.url, e.chunk_index))
budget = 400_000 // 6
fits, acc = [], 0
for e in alpha:
    block = len(e.text) + 200
    if acc + block > budget: break
    fits.append(e); acc += block
print(f"\nORDEN ALFABETICO -> entran {len(fits)}, fuentes: "
      f"{sorted({e.source_id for e in fits})}")
print(f"  ¿entra O*NET? {'SI' if any(e.source_id=='onet' for e in fits) else 'NO'}")

# --- AHORA: por autoridad ----------------------------------------------
auth = _by_authority(store.evidence_for(ROLE, DIM))
fits2, acc = [], 0
for e in auth:
    block = len(e.text) + 200
    if acc + block > budget: break
    fits2.append(e); acc += block
print(f"\nPOR AUTORIDAD    -> entran {len(fits2)}, fuentes: "
      f"{sorted({e.source_id for e in fits2})}")
print(f"  ¿entra O*NET? {'SI' if any(e.source_id=='onet' for e in fits2) else 'NO'}")
assert any(e.source_id == "onet" for e in fits2), "O*NET sigue fuera del corte"

# --- Y lo que el sub-agente cito manda ---------------------------------
synthesis = ("- Nivel educativo reportado [%s]\n- Job Zone cinco [%s]"
             % (onet_ids[7], onet_ids[13]))
reporter = Reporter(store, MagicMock())
dossier = reporter._cited_dossier(ROLE, {DIM: synthesis})
print(f"\nDOSSIER POR CITAS: {len(dossier):,} chars")
for eid in (onet_ids[7], onet_ids[13]):
    assert eid in dossier, f"el fragmento citado {eid} no llego al redactor"
print("  los 2 fragmentos que el sub-agente cito estan presentes: SI")
# Cited chunks must come before any uncited one, whatever the header length.
first_cited = dossier.index(onet_ids[7])
uncited = [e for e in store.evidence_for(ROLE, DIM)
           if e.evidence_id not in (onet_ids[7], onet_ids[13])
           and e.evidence_id in dossier]
first_uncited = min(dossier.index(e.evidence_id) for e in uncited)
print(f"  primer citado en {first_cited}, primer NO citado en {first_uncited}")
assert first_cited < first_uncited, "lo citado debe ir antes que lo no citado"
print("\nOK: lo citado manda, y el relleno entra por autoridad")
store.close(); os.remove(DB)

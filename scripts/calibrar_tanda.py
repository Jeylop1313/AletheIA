"""
Measure the batch size at which precedent extraction starts working.

    py scripts/calibrar_tanda.py            # 40 fragments, sizes 40/20/10/5
    py scripts/calibrar_tanda.py H1 24      # 24 fragments instead

The last run fed 218 fragments (295k chars) to the extractor in one call and got
zero precedents back. Re-running it got zero again, so the "1" from the night
before was luck. The open question is whether that is a length problem or a
prompt problem.

Method: take ONE fixed sample of fragments and read it four times over, at four
granularities. Same material every time, so the only variable is how much the
model sees per call.

    40 fragments in 1 batch of 40   ->  1 call
    40 fragments in 2 batches of 20 ->  2 calls
    40 fragments in 4 batches of 10 ->  4 calls
    40 fragments in 8 batches of 5  ->  8 calls
                                       15 calls total, cents

Reading the result:
  precedents rise as batches shrink  ->  length is the problem, and the
                                         crossover is the tanda size to build
  zero at every size                 ->  length is NOT the problem; the fault
                                         is in PRECEDENT_EXTRACTOR or the model

Nothing is written back to the database.
"""
import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# `core/llm.py` reads GROQ_BASE_URL and the model names at MODULE IMPORT time,
# so the .env has to be loaded before that import or the client points at the
# wrong endpoint and returns 401.
from aletheia.core.config import load_env
load_env()

from aletheia.core.llm import BASE_URL, EXTRACTOR_MODEL, extractor as extractor_llm
from aletheia.core.schemas import StrategicReport
from aletheia.core.store import EvidenceStore
from aletheia.phase3_reasoning import prompts
from aletheia.phase3_reasoning.agents import PrecedentBatch, format_precedent_dossier

HYPOTHESIS_ID = sys.argv[1] if len(sys.argv) > 1 else "H1"
SAMPLE_SIZE = int(sys.argv[2]) if len(sys.argv) > 2 else 40
SIZES = [s for s in (SAMPLE_SIZE, SAMPLE_SIZE // 2, SAMPLE_SIZE // 4,
                     SAMPLE_SIZE // 8) if s >= 1]

print(f"endpoint : {BASE_URL}")
print(f"extractor: {EXTRACTOR_MODEL}")
if "deepinfra" not in BASE_URL:
    print("\nAVISO: el endpoint no es DeepInfra; revisa que .env se cargue "
          "antes de importar core/llm.py.\n")

# ------------------------------------------------------------------ hypothesis
report = StrategicReport.model_validate_json(
    open("out/phase3_findings.json", encoding="utf-8").read())
pool = list(report.survived) + [h for h, _ in report.discarded]
match = [h for h in pool if h.hypothesis_id == HYPOTHESIS_ID]
if not match:
    print(f"No encontre {HYPOTHESIS_ID}. Disponibles: "
          f"{', '.join(h.hypothesis_id for h in pool)}")
    sys.exit(1)
hypothesis = match[0]
mechanism = (hypothesis.similarity.causal_mechanism
             if hypothesis.similarity else "(sin declarar)")

# ------------------------------------------------------------------ sample
store = EvidenceStore("out/aletheia.db")
evidence = store.evidence_for(f"hyp:{HYPOTHESIS_ID}", origin="precedent")
if not evidence:
    print(f"Sin evidencia guardada para hyp:{HYPOTHESIS_ID}.")
    sys.exit(1)

# Round-robin across streams so every batch is representative. Taking the first
# 40 in stored order would hand the small batches an all-academic sample and the
# comparison would measure the sample, not the size.
by_stream: dict[str, list] = defaultdict(list)
for ev in evidence:
    by_stream[ev.source_id].append(ev)
for group in by_stream.values():
    group.sort(key=lambda e: (e.url, e.chunk_index))

sample = []
index = 0
streams = sorted(by_stream)
while len(sample) < SAMPLE_SIZE:
    added = False
    for source_id in streams:
        if index < len(by_stream[source_id]) and len(sample) < SAMPLE_SIZE:
            sample.append(by_stream[source_id][index])
            added = True
    if not added:
        break
    index += 1

print(f"\nHipotesis : {HYPOTHESIS_ID} — {hypothesis.statement[:70]}")
print(f"Disponible: {len(evidence)} fragmentos")
print(f"Muestra   : {len(sample)} fragmentos, "
      f"{sum(len(e.text) for e in sample):,} caracteres")
print(f"            {dict(Counter(e.source_id for e in sample))}")
print(f"Llamadas  : {sum(max(1, len(sample) // s) for s in SIZES)}\n")


def extract(batch_evidence) -> tuple[list, str | None]:
    """Returns (precedents, error). An error is NOT an empty result."""
    user = f"""\
## HIPOTESIS
{hypothesis.statement}

## MECANISMO CAUSAL BUSCADO
{mechanism}

## FRAGMENTOS
{format_precedent_dossier(batch_evidence)}

Extrae los precedentes. Recuerda: sin resultado posterior no es un precedente.
"""
    try:
        result = extractor_llm().structured(prompts.PRECEDENT_EXTRACTOR, user,
                                            PrecedentBatch, max_tokens=8000)
        return result.precedents, None
    except Exception as exc:
        return [], str(exc)[:120]


# ------------------------------------------------------------------ run
print(f"{'tanda':>6} {'llamadas':>9} {'chars/tanda':>12} {'precedentes':>12} "
      f"{'unicos':>7} {'fallidos':>9} {'errores':>8}")
print("-" * 72)

results = {}
for size in SIZES:
    batches = [sample[i:i + size] for i in range(0, len(sample), size)]
    found, errors = [], 0
    for batch in batches:
        precedents, error = extract(batch)
        if error:
            errors += 1
            print(f"       (error en una tanda: {error})")
        found.extend(precedents)

    unique = {(p.organisation.lower().strip(), p.action[:60].lower()) for p in found}
    failed = sum(1 for p in found if p.succeeded is False)
    chars = max(sum(len(e.text) for e in b) for b in batches) if batches else 0
    results[size] = {
        "batches": len(batches), "precedents": len(found),
        "unique": len(unique), "failed_cases": failed, "errors": errors,
        "chars_per_batch": chars,
        "organisations": sorted({p.organisation for p in found}),
    }
    print(f"{size:>6} {len(batches):>9} {chars:>12,} {len(found):>12} "
          f"{len(unique):>7} {failed:>9} {errors:>8}")

# ------------------------------------------------------------------ verdict
print("\n" + "=" * 72)
yields = {s: r["unique"] for s, r in results.items()}
best = max(yields, key=lambda s: yields[s])

if all(v == 0 for v in yields.values()):
    print("Cero precedentes en TODOS los tamanos, incluido el mas chico.")
    print("El largo no es el problema. Revisar PRECEDENT_EXTRACTOR: nunca le")
    print("dice al modelo que debe devolver evidence_ids, ni exige el desenlace")
    print("de forma que se pueda cumplir con fragmentos de web.")
elif yields[max(SIZES)] == 0 and yields[best] > 0:
    print(f"La tanda grande ({max(SIZES)} frag, "
          f"{results[max(SIZES)]['chars_per_batch']:,} chars) devuelve cero.")
    print(f"La tanda de {best} ({results[best]['chars_per_batch']:,} chars) "
          f"devuelve {yields[best]} precedentes unicos.")
    print(f"\nEl largo ES el problema. Construir el worker con tandas de {best}")
    print("fragmentos o menos.")
else:
    print(f"Mejor rendimiento en tandas de {best}: {yields[best]} unicos.")
    print("Mirar la columna de fallidos: si solo aparecen casos de exito, el")
    print("sesgo de supervivencia sigue en pie sea cual sea el tamano.")

total_failed = sum(r["failed_cases"] for r in results.values())
if total_failed == 0 and any(v > 0 for v in yields.values()):
    print("\nNINGUN caso fallido en ninguna configuracion, pese a que un flujo")
    print("entero busca fracasos. Eso es un hallazgo sobre las fuentes, no")
    print("sobre la organizacion.")

with open("out/calibracion_tanda.json", "w", encoding="utf-8") as fh:
    json.dump(results, fh, indent=2, ensure_ascii=False)
print("\nDetalle -> out/calibracion_tanda.json")
store.close()

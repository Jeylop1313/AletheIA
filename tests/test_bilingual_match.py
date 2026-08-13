"""
Plumbing test for the bilingual matcher, with a stubbed embedder.

The container running this has no access to HuggingFace, so the real
multilingual model cannot be loaded here. What this verifies is the wiring:
that embeddings are used when present, that the threshold decides, that the
nearest candidate is reported, and that it degrades to lexical overlap without
them. The QUALITY of the bilingual match can only be checked on a machine that
can load the model — see scripts/verificar_bilingue.py.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from aletheia.phase3_reasoning import reading
from aletheia.phase3_reasoning.reading import MATCH_THRESHOLD, _Matcher

EXTERNAL = {"behavioral_competencies": ["Adaptability/Flexibility", "Integrity",
                                        "Attention to Detail"]}

# Stub: pretends "Adaptabilidad"~"Adaptability" and "Integridad"~"Integrity",
# which is what the real multilingual model is expected to do.
PAIRS = {"adaptabilidad": "Adaptability/Flexibility", "integridad": "Integrity"}

def stub(texts):
    out = []
    for t in texts:
        key = reading.fold(t)
        anchor = PAIRS.get(key, t)
        vec = [0.0] * 4
        for i, name in enumerate(EXTERNAL["behavioral_competencies"]):
            if name == anchor or name == t:
                vec[i] = 1.0
        if not any(vec):
            vec[3] = 1.0          # unrelated concept, its own direction
        out.append(vec)
    return out

m = _Matcher(EXTERNAL)
m.model = stub

print(f"umbral {MATCH_THRESHOLD}\n")
print(f"{'interno':<32} {'mas cercano':<28} {'sim':>5}  veredicto")
results = {}
for label in ["Adaptabilidad", "Integridad",
              "Preparar el cuadrante comparativo de proveedores del sector"]:
    near, score = m.nearest("behavioral_competencies", label)
    covered = score >= MATCH_THRESHOLD
    results[label] = covered
    print(f"{label[:31]:<32} {near[:27]:<28} {score:5.2f}  "
          f"{'cubierto' if covered else 'NO CATALOGADO'}")

assert results["Adaptabilidad"], "el cruce ES/EN no funciono"
assert results["Integridad"], "el cruce ES/EN no funciono"
assert not results["Preparar el cuadrante comparativo de proveedores del sector"], \
    "LA AGUJA se marco como cubierta"

# Sin embedder: cae a solapamiento lexico, que no cruza idiomas.
m2 = _Matcher(EXTERNAL)
m2.model = None
_, score = m2.nearest("behavioral_competencies", "Adaptabilidad")
print(f"\nsin embedder, 'Adaptabilidad' -> sim {score:.2f} (lexico, no cruza idiomas)")
assert score < MATCH_THRESHOLD

# Dimension sin referencia externa: no inventa un candidato.
near, score = m.nearest("job_functions", "cualquier cosa")
assert near == "" and score == 0.0
print("dimension sin referencia -> no inventa candidato: OK")
print("\nOK: la mecanica funciona. La CALIDAD del cruce se verifica con el modelo real.")

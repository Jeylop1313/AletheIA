"""
Run this on a machine that can load the multilingual model, BEFORE running
phase 3. It calibrates the threshold with your own data instead of my guess.

    py scripts/verificar_bilingue.py

What to look for: the Spanish behavioural competencies should land ABOVE the
threshold against their English O*NET counterparts, and role-specific work
("cuadrante comparativo") should land well BELOW. If the two groups
overlap, no threshold separates them and the approach needs rethinking rather
than tuning.

A third group is checked separately and is NOT part of the calibration: specific
credentials. O*NET lists generic levels ("Master's Degree") and the internal form
brings named degrees ("Maestria en Ciberseguridad"), so those score low for a
structural reason, not because they are findings. They sit in the same range as
the genuinely uncatalogued work and no threshold tells them apart — the
difference is what kind of thing each one is, and that is a judgement for the
reasoner. The group is printed so the reading is explicit rather than a surprise
in the observation count.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from aletheia.phase3_reasoning.reading import MATCH_THRESHOLD, _Matcher

REFERENCE = ["Adaptability/Flexibility", "Integrity", "Analytical Thinking",
             "Persistence", "Attention to Detail", "Initiative", "Cooperation",
             "Stress Tolerance", "Achievement/Effort", "Innovation",
             "Independence", "Leadership", "Self Control", "Dependability",
             "Concern for Others", "Social Orientation", "Critical Thinking"]

DEBERIAN_CRUZAR = [
    "Adaptabilidad", "Integridad", "Pensamiento critico", "Liderazgo",
    "Trabajo en equipo", "Iniciativa", "Innovacion", "Perseverancia",
    "Atencion al detalle", "Tolerancia a la presion", "Autocontrol",
]
NO_DEBERIAN_CRUZAR = [
    "Preparar el cuadrante comparativo de proveedores del sector",
    "Tecnicas de prompt injection y jailbreak",
    "Automatizacion con Terraform",
    "Responder ante la junta por la estrategia de IA",
    "Explotacion de APIs y endpoints inseguros de modelos",
    "Aprobar o bloquear liberaciones segun el riesgo identificado",
]
# Not calibrated against. Low scores here are expected and mean nothing.
CREDENCIALES = [
    "Maestria en Ciberseguridad",
    "Doctorado en Ciencias de la Computacion",
    "Especializacion en Analitica de Datos",
]

REFERENCE_ACADEMIC = ["Master's Degree", "Doctoral Degree", "Bachelor's Degree",
                      "Post-Master's Certificate", "Professional Degree"]

m = _Matcher({"d": REFERENCE, "acad": REFERENCE_ACADEMIC})
if m.model is None:
    print("El modelo multilingue no cargo. Sin el, la comparacion NO cruza")
    print("idiomas y toda competencia conductual saldra como no catalogada.")
    print("Revisa: pip install sentence-transformers")
    sys.exit(1)

print(f"umbral actual: {MATCH_THRESHOLD}\n")
print(f"{'concepto interno (es)':<45} {'mas cercano (en)':<26} {'sim':>5}")
print("-" * 80)
cruzan, no_cruzan = [], []
for label in DEBERIAN_CRUZAR:
    near, score = m.nearest("d", label)
    cruzan.append(score)
    flag = "" if score >= MATCH_THRESHOLD else "  <-- deberia cruzar y no cruza"
    print(f"{label:<45} {near[:25]:<26} {score:5.2f}{flag}")
print()
for label in NO_DEBERIAN_CRUZAR:
    near, score = m.nearest("d", label)
    no_cruzan.append(score)
    flag = "  <-- NO deberia cruzar" if score >= MATCH_THRESHOLD else ""
    print(f"{label[:44]:<45} {near[:25]:<26} {score:5.2f}{flag}")

print("\n" + "=" * 80)
print(f"deberian cruzar : min {min(cruzan):.2f}  max {max(cruzan):.2f}")
print(f"no deben cruzar : min {min(no_cruzan):.2f}  max {max(no_cruzan):.2f}")
if min(cruzan) > max(no_cruzan):
    sugerido = (min(cruzan) + max(no_cruzan)) / 2
    print(f"\nLos dos grupos se separan limpio. Umbral sugerido: {sugerido:.2f}")
    print(f"Ponlo en .env:  ALETHEIA_MATCH_THRESHOLD={sugerido:.2f}")
else:
    print("\nLos grupos SE SOLAPAN: ningun umbral los separa. El cruce semantico")
    print("no basta para esta decision y hay que replantearla, no calibrarla.")

# ---------------------------------------------------------------------------
print("\n" + "=" * 80)
print("CREDENCIALES (fuera de la calibracion)")
print("-" * 80)
credenciales = []
for label in CREDENCIALES:
    near, score = m.nearest("acad", label)
    credenciales.append(score)
    print(f"{label[:44]:<45} {near[:25]:<26} {score:5.2f}")
print()
if credenciales and max(credenciales) < min(no_cruzan or [1.0]) + 0.15:
    print("Como se esperaba, las credenciales especificas puntuan en el mismo")
    print("rango que el trabajo no catalogado. El umbral no distingue una cosa")
    print("de la otra: 'Maestria en Ciberseguridad' entra por ausencia de")
    print("referencia y 'Aprobar o bloquear liberaciones' por novedad real.")
    print("Ese juicio es del hipotetizador, no de un coseno.")
else:
    print("Las credenciales puntuan mas alto de lo previsto contra los niveles")
    print("genericos de O*NET. Vale la pena revisar si academic_credentials")
    print("deberia contrastarse aparte.")

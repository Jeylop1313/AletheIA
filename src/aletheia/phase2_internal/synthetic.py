"""
Synthetic form responses.

Two purposes: exercising phase 2 without touching anyone's real data, and giving
phase 3 something to match against before the real form has been rolled out.

Names are deliberately and obviously fake — "Prueba", "Ejemplo", "Demo" as
surnames — so that a synthetic export can never be mistaken for a real one in a
folder six months from now. The ID numbers are outside any valid Colombian range
for the same reason.

The generated data is imperfect on purpose. Real responses contain blank answers
with a rating filled in, the same sentence pasted into two fields, three
competencies crammed into one cell, and self-reports filed under the wrong
heading. Testing against clean data would hide exactly the bugs this pipeline
needs to survive.
"""
from __future__ import annotations

import random
from pathlib import Path

FIRST_NAMES = ["Ana", "Bruno", "Carla", "Diego", "Elena", "Fabio", "Gloria",
               "Hugo", "Irene", "Julian", "Karen", "Luis", "Marta", "Nestor",
               "Olga", "Pablo", "Quintin", "Rosa", "Sergio", "Tania"]
FAKE_SURNAMES = ["Prueba", "Ejemplo", "Demo", "Ficticio", "Sintetico",
                 "Muestra", "Simulado", "Placeholder"]
AREAS = ["Research", "Platform", "Product", "Operations", "Risk & Safety"]
TENURES = ["6 meses", "1 año", "2 años", "3 años y medio", "8 meses", "5 años"]
EDUCATION = ["Pregrado", "Especializacion", "Maestria", "Doctorado"]

SOFT_SKILLS = [
    "Orientacion a los resultados", "Resolucion de problemas",
    "Comunicacion efectiva", "Liderazgo", "Gestion del tiempo",
    "Capacidad de coordinacion", "Toma de decisiones", "Trabajo en equipo",
    "Adaptabilidad", "Innovacion", "Integridad", "Calidad de trabajo",
    "Orientacion al cliente", "Pensamiento critico", "Aprendizaje continuo",
]

# Per-role content. Kept short on purpose: the point is to exercise the parser
# and the gates, not to be a credible occupational study.
ROLE_CONTENT: dict[str, dict[str, list[str]]] = {
    "ai_ml_research_scientist": {
        "degree": ["Doctorado en Ciencias de la Computacion",
                   "Maestria en Inteligencia Artificial"],
        "responsibilities": [
            "Garantizar el rigor metodologico de los experimentos del equipo",
            "Responder por la reproducibilidad de los resultados publicados",
            "Definir la agenda de investigacion del semestre",
            "Aprobar el uso de recursos de computo para entrenamientos largos"],
        "functions": [
            "Disenar y ejecutar experimentos de entrenamiento de modelos",
            "Escribir articulos y reportes tecnicos de los hallazgos",
            "Revisar literatura reciente del area",
            "Implementar baselines y ablaciones"],
        "skills": ["Manejo avanzado de PyTorch", "Diseno experimental",
                   "Programacion en Python", "Analisis estadistico de resultados"],
        "knowledge": ["Aprendizaje profundo", "Metodos de optimizacion",
                      "Teoria de la probabilidad"],
        "certifications": ["Deep Learning Specialization (Coursera)",
                           "TensorFlow Developer Certificate"],
        "courses": ["CS231n Convolutional Neural Networks",
                    "Curso de estadistica bayesiana aplicada"],
        "experience": ["Investigador junior en laboratorio universitario",
                       "Practicante de investigacion en IA"],
    },
    "mlops_llmops_engineer": {
        "degree": ["Ingenieria de Sistemas", "Maestria en Ingenieria de Software"],
        "responsibilities": [
            "Garantizar la disponibilidad de los modelos en produccion",
            "Velar por el cumplimiento de los acuerdos de nivel de servicio",
            "Aprobar los despliegues a ambientes productivos"],
        "functions": [
            "Construir y mantener pipelines de entrenamiento y despliegue",
            "Monitorear la deriva de datos y de modelos en produccion",
            "Automatizar pruebas de regresion de modelos"],
        "skills": ["Manejo avanzado de Docker", "Orquestacion con Kubernetes",
                   "Automatizacion con Terraform", "Manejo de MLflow"],
        "knowledge": ["Arquitecturas de despliegue de modelos",
                      "Observabilidad de sistemas distribuidos"],
        "certifications": ["AWS Certified Solutions Architect - Associate",
                           "Certified Kubernetes Administrator (CKA)"],
        "courses": ["Curso de MLOps en produccion",
                    "Fundamentos de observabilidad con Prometheus"],
        "experience": ["Ingeniero DevOps en empresa de software",
                       "Administrador de infraestructura cloud"],
    },
    "data_engineer_ia": {
        "degree": ["Ingenieria de Sistemas", "Especializacion en Ciencia de Datos"],
        "responsibilities": [
            "Garantizar la integridad y calidad de los datos de entrenamiento",
            "Responder por el cumplimiento de las politicas de gobierno de datos",
            "Definir estandares de modelado de datos del area"],
        "functions": [
            "Disenar y mantener pipelines de ingesta de datos",
            "Optimizar el rendimiento de consultas sobre grandes volumenes",
            "Documentar el linaje de los conjuntos de datos"],
        "skills": ["Dominio de SQL", "Manejo de Apache Spark",
                   "Construccion de pipelines con Airflow"],
        "knowledge": ["Modelado dimensional", "Formatos columnares y particionado"],
        "certifications": ["Google Professional Data Engineer",
                           "Databricks Certified Data Engineer Associate"],
        "courses": ["Curso de Apache Airflow desde cero"],
        "experience": ["Analista de datos en area comercial",
                       "Desarrollador de ETL"],
    },
    "ai_safety_red_team": {
        "degree": ["Ingenieria de Sistemas", "Maestria en Ciberseguridad"],
        "responsibilities": [
            "Responder por la deteccion de fallos de seguridad en los modelos",
            "Garantizar que los hallazgos se reporten antes de cada despliegue",
            "Aprobar o bloquear liberaciones segun el riesgo identificado"],
        "functions": [
            "Disenar y ejecutar pruebas adversariales sobre modelos",
            "Documentar vulnerabilidades y proponer mitigaciones",
            "Mantener el catalogo de ataques conocidos"],
        "skills": ["Tecnicas de prompt injection y jailbreak",
                   "Scripting en Python para automatizar pruebas",
                   "Analisis de vulnerabilidades"],
        "knowledge": ["Taxonomias de riesgo en IA", "Normativa de proteccion de datos"],
        "certifications": ["Offensive Security Certified Professional (OSCP)",
                           "Certified Ethical Hacker (CEH)"],
        "courses": ["Curso de red teaming para modelos de lenguaje"],
        "experience": ["Analista de seguridad ofensiva", "Pentester junior"],
    },
    "chief_ai_officer": {
        "degree": ["Maestria en Administracion de Empresas",
                   "Doctorado en Ciencias de la Computacion"],
        "responsibilities": [
            "Responder ante la junta por la estrategia de IA de la compania",
            "Aprobar el presupuesto anual de iniciativas de IA",
            "Velar por el cumplimiento normativo en el uso de IA",
            "Liderar el equipo de direccion tecnica"],
        "functions": [
            "Definir la hoja de ruta de adopcion de IA",
            "Priorizar el portafolio de iniciativas",
            "Representar a la organizacion ante entes reguladores"],
        "skills": ["Analisis financiero de iniciativas tecnologicas",
                   "Gestion de portafolio"],
        "knowledge": ["Gobierno de IA", "Regulacion de inteligencia artificial",
                      "Estrategia corporativa"],
        "certifications": ["AI Governance Professional (AIGP)"],
        "courses": ["Programa ejecutivo en estrategia de IA"],
        "experience": ["Director de tecnologia en empresa mediana",
                       "Gerente de transformacion digital"],
    },
}

# Applied to a share of responses so the parser is exercised against the mess
# real exports contain.
DEFECTS = ["blank_with_rating", "duplicate_answer", "crammed_cell",
           "wrong_dimension", "clean", "clean", "clean"]


def build_rows(role_ids: list[str] | None = None, people_per_role: int = 3,
               seed: int = 42) -> tuple[list[str], list[list]]:
    rng = random.Random(seed)
    role_ids = role_ids or list(ROLE_CONTENT)
    role_ids = [r for r in role_ids if r in ROLE_CONTENT]

    headers = ["Correo electronico", "Nombre", "Nombre Completo",
               "Numero de Cedula", "Cargo actual", "Oficina",
               "¿Cuanto tiempo lleva en el cargo?", "Nivel de estudios",
               "Titulo obtenido", "Anos de experiencia total en el area"]
    for label, count in (("Responsabilidad", 6), ("Funcion", 6),
                         ("Habilidad tecnica", 6)):
        for n in range(1, count + 1):
            headers += [f"{label} {n}", "Asigne de 1 a 10 que tan crucial es"]
    for n in range(1, 5):
        headers += [f"Conocimiento {n}", "Asigne de 1 a 10 que tan crucial es"]
    headers += [f"Certificacion {n}" for n in range(1, 5)]
    headers += [f"Curso {n}" for n in range(1, 5)]
    headers += [f"Experiencia laboral {n}" for n in range(1, 5)]
    headers += ["Seleccione las 4 habilidades blandas mas importantes"]

    rows: list[list] = []
    counter = 0
    for role_id in role_ids:
        content = ROLE_CONTENT[role_id]
        role_label = _display_label(role_id)
        for _ in range(people_per_role):
            counter += 1
            first = rng.choice(FIRST_NAMES)
            last = rng.choice(FAKE_SURNAMES)
            defect = rng.choice(DEFECTS)
            row: list = [
                f"{first.lower()}.{last.lower()}{counter}@ejemplo-demo.test",
                first, f"{first} {last} {rng.choice(FAKE_SURNAMES)}",
                f"9{counter:08d}",          # outside any valid ID range
                role_label, rng.choice(AREAS), rng.choice(TENURES),
                rng.choice(EDUCATION), rng.choice(content["degree"]),
                str(rng.randint(2, 12)),
            ]
            row += _block(content["responsibilities"], 6, rng, defect)
            row += _block(content["functions"], 6, rng, defect)
            row += _block(content["skills"], 6, rng, defect)
            row += _block(content["knowledge"], 4, rng, defect)
            row += _flat(content["certifications"], 4, rng)
            row += _flat(content["courses"], 4, rng)
            row += _flat(content["experience"], 4, rng)
            row += [";".join(rng.sample(SOFT_SKILLS, 4))]
            rows.append(row)
    return headers, rows


def _block(pool: list[str], slots: int, rng: random.Random, defect: str) -> list:
    """Item/rating pairs, with the defect injected once per response."""
    chosen = rng.sample(pool, min(len(pool), rng.randint(2, min(len(pool), slots))))
    if defect == "duplicate_answer" and len(chosen) >= 2:
        chosen.append(chosen[0])
    if defect == "crammed_cell" and chosen:
        chosen[0] = chosen[0] + "; " + rng.choice(pool)
    if defect == "wrong_dimension":
        chosen.append("Experiencia")          # a real-world miscategorisation
    out: list = []
    for i in range(slots):
        if i < len(chosen):
            out += [chosen[i], str(rng.randint(6, 10))]
        elif defect == "blank_with_rating" and i == len(chosen):
            out += ["", str(rng.randint(6, 10))]   # rating without an answer
        else:
            out += ["", ""]
    return out


def _flat(pool: list[str], slots: int, rng: random.Random) -> list:
    chosen = rng.sample(pool, min(len(pool), rng.randint(1, min(len(pool), slots))))
    return [chosen[i] if i < len(chosen) else "" for i in range(slots)]


def _display_label(role_id: str) -> str:
    """People type their title in caps, or slightly off. Reproduce that."""
    labels = {
        "ai_ml_research_scientist": "AI/ML RESEARCH SCIENTIST",
        "mlops_llmops_engineer": "MLOps / LLMOps Engineer",
        "data_engineer_ia": "Data Engineer para IA",
        "ai_safety_red_team": "AI SAFETY & RED TEAMING SPECIALIST",
        "chief_ai_officer": "Chief AI Officer",
    }
    return labels.get(role_id, role_id)


def write_xlsx(path: str | Path = "data/internal_raw/formulario_sintetico.xlsx",
               role_ids: list[str] | None = None, people_per_role: int = 3,
               seed: int = 42) -> Path:
    from openpyxl import Workbook

    headers, rows = build_rows(role_ids, people_per_role, seed)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Respuestas"
    ws.append(headers)
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path

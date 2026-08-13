"""
Report writers.

Two documents, not one — and that separation is the point. The board asks
whether the company can execute its strategy; the HR committee asks who and how.
Merging them ruins both: the board is bored by individual detail, and HR is left
without the operational material.

The skeleton of each report is assembled deterministically from the findings, so
the structure is never at the mercy of the model. The model writes prose inside
a fixed frame.

Three things changed after the first real run produced two reports that
contradicted each other and a selection-criteria table that was seven-tenths
invented:

  ONE COUNTER. Mobility routes and training candidates used to be counted
  separately inside this module, and the resulting report claimed in section 2
  that roles shared items and in section 4 that every candidate lived in a
  single role. Both sections now read the same `sufficiency` pass, so the two
  statements cannot diverge. The counting itself moved out of here: it is SQL,
  not report logic.

  IDENTIFIERS TRAVEL WITH THE MATERIAL. Every item handed to a writer carries
  its item_id, and the prompt requires each claim to close with one. This is
  what makes verification possible at all; a model asked to attach sources to
  finished prose invents plausible ones.

  VERIFY, THEN STRIP. Claims citing an id that does not exist, or an id of the
  wrong origin, are removed before delivery. The markers are then stripped from
  the body — a board does not read identifiers — and the surviving claims are
  listed in the traceability annex, part 7 of the approved anatomy.
"""
from __future__ import annotations

from pathlib import Path

from ..core import citations
from ..core.llm import LLM, reasoner as reasoner_llm
from ..core.schemas import (
    ContrastKind, DERIVED_SUBTYPE, Hypothesis, Origin, StrategicReport,
)
from ..core.store import EvidenceStore
from ..core.taxonomy import DIMENSIONS
from ..phase3_reasoning import prompts
from ..phase3_reasoning.sufficiency import Sufficiency, compute as compute_sufficiency

CONTRAST_LABEL = {
    ContrastKind.STANDARD: "estandar ocupacional",
    ContrastKind.STRATEGY: "estrategia declarada",
    ContrastKind.HISTORY: "corrida anterior",
}

# Work experience items are quantities ("3 years in similar roles"), not
# capabilities. Phase 1 already caught salary figures arriving as experience;
# the same dimension leaked "Experiencia (generico), criticidad 8.3" into the
# training table as something a committee could go and buy.
TRAINING_EXCLUDED_DIMENSIONS = {"work_experience", "academic_credentials"}

# The reasoner thinks before it writes, and the thinking spends the same budget
# as the output. The board writer produced 56,633 characters of reasoning
# against a 16,000-token ceiling and returned nothing, so a run that had already
# spent forty minutes ended with no report at all. This number lives here rather
# than in .env on purpose: it is not a per-machine setting, it is what the code
# needs to finish, and the reason belongs next to it.
REPORT_MAX_TOKENS = 32000


# =========================================================================
def _deliver(text: str, path: str | Path, store: EvidenceStore,
             role_names: dict[str, str] | None = None,
             annex_path: str | Path | None = None) -> tuple[Path, citations.Verification]:
    """Verify, strip the markers, write the body and the traceability annex."""
    known = citations.load_known_items(store)
    verification = citations.verify(text, known)
    body = citations.apply(text, verification)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: without a BOM, PowerShell and Notepad render the accents as
    # mojibake. The file itself was always fine.
    path.write_text(body, encoding="utf-8-sig")

    annex = Path(annex_path) if annex_path else path.with_name(
        path.stem + "_trazabilidad.md")
    annex.write_text(citations.annex(verification, role_names),
                     encoding="utf-8-sig")
    return path, verification


# =========================================================================
def write_board_report(report: StrategicReport, path: str | Path,
                       store: EvidenceStore, organisation_context: str = "",
                       role_names: dict[str, str] | None = None,
                       llm: LLM | None = None) -> Path:
    llm = llm or reasoner_llm()
    findings = "\n\n".join(_findings_block(h) for h in report.survived) \
        or "(ninguna hipotesis sobrevivio la refutacion)"

    discarded = "\n".join(
        f"- {h.statement}\n  Motivo ({r.verdict.value}): {r.reasoning[:400]}"
        for h, r in report.discarded) or "(ninguna)"

    pending = "\n".join(
        f"- {h.statement}\n  {r.reasoning[:300]}"
        for h, r in report.not_evaluated) or "(ninguna)"

    user = f"""\
## FICHA TECNICA
Cargos cubiertos: {", ".join(report.roles_covered) or "-"}
Respuestas internas: {report.people_count}
Contrastes disponibles: {", ".join(CONTRAST_LABEL[c] for c in report.contrasts_available)}
Fecha de corte: {report.generated_at.date().isoformat()}

## CONTEXTO
{organisation_context or "(no suministrado)"}

## HALLAZGOS QUE SOBREVIVIERON LA REFUTACION
{findings}

## HIPOTESIS DESCARTADAS
{discarded}

## HIPOTESIS QUE NO SE PUDIERON EVALUAR
Nadie las juzgo: la evaluacion fallo por un problema tecnico. NO son hipotesis
descartadas y no van en esa seccion; reportalas entre los vacios de informacion.
{pending}

## VACIOS DE INFORMACION
{chr(10).join("- " + g for g in report.data_gaps) or "(ninguno registrado)"}

Redacta el informe para la junta directiva siguiendo la estructura exacta.
"""
    text = llm.text(prompts.BOARD_REPORT_SYSTEM, user, max_tokens=REPORT_MAX_TOKENS)
    written, _ = _deliver(text, path, store, role_names)
    return written


def _findings_block(hypothesis: Hypothesis) -> str:
    evaluated = [p for p in hypothesis.precedents if p.structural_match is not None]
    valid = [p for p in hypothesis.precedents if p.structural_match]
    unevaluated = len(hypothesis.precedents) - len(evaluated)
    failed = [p for p in valid if p.succeeded is False]
    lines = [
        f"### {hypothesis.statement}",
        f"QUE SE OBSERVO: {hypothesis.observed}",
        f"QUE SUGIERE: {hypothesis.suggests}",
        f"QUE LA REFUTARIA: {hypothesis.would_refute}",
        f"QUE DECISION HABILITA: {hypothesis.enables_decision}",
    ]
    if valid:
        lines.append("PRECEDENTES QUE PASARON EL MAPEO ESTRUCTURAL:")
        for precedent in valid:
            outcome = ("resultado favorable" if precedent.succeeded
                       else "FALLO" if precedent.succeeded is False
                       else "desenlace no concluyente en la fuente")
            lines.append(f"  - {precedent.organisation}: {precedent.action} -> "
                         f"{precedent.outcome} [{outcome}, "
                         f"fuente {precedent.source_kind}]")
        if not failed:
            # Named explicitly so the board reads the finding with the right
            # discount: the literature publishes successes.
            lines.append("  NOTA: no se encontro ningun caso fallido comparable. "
                         "Considerar sesgo de supervivencia al leer lo anterior.")
    elif hypothesis.precedents:
        lines.append("PRECEDENTES: ninguno sobrevivio el mapeo estructural. "
                     "La organizacion estaria actuando sin caso comparable "
                     "documentado, lo cual es en si mismo un hallazgo.")
    else:
        # Three states, not two. "We searched and found nothing" is a finding;
        # "we did not search" is a gap in the instrument. Collapsing them is
        # what let a run with the precedent layer switched off read as complete.
        lines.append("PRECEDENTES: no se recolecto ninguno para esta hipotesis. "
                     "Verificar en los vacios de informacion si la capa se "
                     "ejecuto; sin ella, la ausencia no significa nada.")
    if unevaluated:
        lines.append(f"  ADVERTENCIA: {unevaluated} precedente(s) no pudieron "
                     f"evaluarse por fallo tecnico del mapeo.")
    return "\n".join(lines)


# =========================================================================
def write_hr_report(report: StrategicReport, store: EvidenceStore,
                    path: str | Path, role_names: dict[str, str] | None = None,
                    llm: LLM | None = None) -> Path:
    llm = llm or reasoner_llm()
    names = role_names or {}
    sufficiency = compute_sufficiency(store)

    capability_map = _capability_map(store, names)
    mobility = _mobility(sufficiency, names)
    training = _training(sufficiency, names)
    criteria = _selection_criteria(sufficiency, names)
    dependencies = _dependencies(sufficiency, names)

    user = f"""\
## MAPA DE CAPACIDADES (interno vs externo, por cargo y dimension)
{capability_map}

## ITEMS COMPARTIDOS ENTRE CARGOS (base de las rutas de movilidad)
{mobility}

## CANDIDATOS A FORMACION, con su alcance
{training}

## CRITERIOS CON DOBLE RESPALDO (interno + estandar ocupacional)
{criteria}

## ALERTAS DE DEPENDENCIA
{dependencies}

## VACIOS DE INFORMACION
{chr(10).join("- " + g for g in report.data_gaps) or "(ninguno)"}

Redacta el informe para el comite de gestion humana siguiendo la estructura.
Respeta el limite: las funciones prueban exposicion, no nivel de dominio.
Cada afirmacion cierra con el [it_...] del item que la respalda.
"""
    text = llm.text(prompts.HR_REPORT_SYSTEM, user, max_tokens=REPORT_MAX_TOKENS)
    written, _ = _deliver(text, path, store, names)
    return written


# -------------------------------------------------------------------------
def _capability_map(store: EvidenceStore, names: dict[str, str]) -> str:
    role_ids = sorted(set(store.roles_with_items(Origin.INTERNAL.value))
                      | set(store.roles_with_items(Origin.EXTERNAL.value)))
    labels = {d.id: d.label for d in DIMENSIONS}
    lines: list[str] = []

    for role_id in role_ids:
        internal = store.load_items(role_id, Origin.INTERNAL.value)
        external = store.load_items(role_id, Origin.EXTERNAL.value)
        lines.append(f"\n### {names.get(role_id, role_id)}")
        for dimension in DIMENSIONS:
            mine = [i for i in internal if i.dimension_id == dimension.id
                    and i.subtype != DERIVED_SUBTYPE]
            theirs = [i for i in external if i.dimension_id == dimension.id]
            if not mine and not theirs:
                continue
            lines.append(f"- {labels[dimension.id]}:")
            for item in mine[:12]:
                rating = (f" crit={item.criticality:.0f}"
                          if item.criticality is not None else "")
                lines.append(f"    [interno]{rating} {item.canonical_text} "
                             f"[{item.item_id}]")
            if theirs:
                for item in theirs[:10]:
                    lines.append(f"    [externo] {item.canonical_text} "
                                 f"[{item.item_id}]")
            else:
                # Stated, not left blank. An empty column is what the writer
                # filled in by inventing English counterparts.
                lines.append("    [externo] SIN PERFIL EXTERNO para esta "
                             "dimension: no afirmes respaldo del estandar.")
    return "\n".join(lines) or "(sin datos)"


def _mobility(sufficiency: Sufficiency, names: dict[str, str]) -> str:
    lines = [
        f"- {c.label} | cargos={c.role_count} ({', '.join(names.get(r, r) for r in c.roles)})"
        f" | personas={c.people} [{c.item_ids[0]}]"
        for c in sufficiency.shared()[:40]]
    return "\n".join(lines) or "(sin items compartidos entre cargos)"


def _training(sufficiency: Sufficiency, names: dict[str, str]) -> str:
    """
    The investment decision the data settles on its own: a capability spanning
    several roles justifies BUILDING internal training; one confined to a
    single role is BOUGHT outside. Same counter as the mobility section, so the
    two cannot contradict each other.
    """
    rows: list[str] = []
    for concept in sorted(sufficiency.concepts.values(),
                          key=lambda c: -(c.mean_criticality or 0)):
        if concept.derived_only or concept.dimension_id in TRAINING_EXCLUDED_DIMENSIONS:
            continue
        mean = concept.mean_criticality
        if mean is None or mean < 7:
            continue
        decision = "CONSTRUIR interna" if concept.role_count >= 2 else "COMPRAR externa"
        rows.append(f"- {concept.label} | cargos={concept.role_count} "
                    f"| crit={mean:.1f} | {decision} [{concept.item_ids[0]}]")
    if not rows:
        return "(sin candidatos con criticidad >= 7)"
    build = sum(1 for r in rows if "CONSTRUIR" in r)
    return "\n".join(rows[:40]) + (
        f"\n\n({build} de {len(rows)} justifican formacion interna)")


def _selection_criteria(sufficiency: Sufficiency, names: dict[str, str]) -> str:
    """
    Only concepts that exist on BOTH sides. The writer no longer has to decide
    what has external backing — the list it receives is already the answer, and
    anything absent from it has none.
    """
    both = [c for c in sufficiency.concepts.values()
            if c.has_external and not c.derived_only]
    lines = [f"- {c.label} | cargos={c.role_count} | personas={c.people} "
             f"[{c.item_ids[0]}]"
             for c in sorted(both, key=lambda c: -c.role_count)[:30]]
    if not lines:
        return ("(ningun concepto interno tiene contraparte en el estandar "
                "ocupacional. NO inventes equivalentes en ingles: si no esta "
                "en esta lista, no tiene doble respaldo.)")
    return "\n".join(lines)


def _dependencies(sufficiency: Sufficiency, names: dict[str, str]) -> str:
    """
    Computed, not inferred from the hypotheses' prose. The previous version
    grepped the word "una sola persona" out of hypothesis text, which is why
    one report announced a critical PyTorch dependency and the other reported
    no dependency alerts at all.
    """
    alerts = [c for c in sufficiency.concepts.values()
              if c.single_person and (c.max_criticality or 0) >= 8
              and not c.derived_only
              and c.dimension_id not in TRAINING_EXCLUDED_DIMENSIONS]
    lines = [f"- {c.label} | 1 sola persona | crit={c.max_criticality:.1f} "
             f"| {', '.join(names.get(r, r) for r in c.roles)} [{c.item_ids[0]}]"
             for c in sorted(alerts, key=lambda c: -(c.max_criticality or 0))[:25]]
    return "\n".join(lines) or ("(ninguna capacidad de criticidad >= 8 recae en "
                                "una sola persona)")

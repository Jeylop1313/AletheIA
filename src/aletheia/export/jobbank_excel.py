"""
JobBank export.

Mirrors the original workbook layout:
  row 1 = dimension (cells merged across 2 columns)
  row 2 = Cargo | Interno | Externo | Interno | Externo | ...
  row 3+ = one role per row

`Competencias Tecnicas` and `Conocimientos` are merged into one dimension,
taking the file from 7 blocks to 6 (15 -> 13 columns). The per-item `subtype`
keeps the two separable.

## Where each column comes from

    Externo -> phase 1 items (origin=EXTERNAL). The reference profile of the
               occupation, from dictionaries and job boards.
    Interno -> phase 2 items (origin=INTERNAL), aggregated across the people in
               the role. Stored per person; aggregated only for display.

The aggregation is deliberately shallow: how many people named each item, and
the mean of the 1-10 criticality they gave it. Both numbers were stated by
people, not computed by us. Comparing the two columns is phase 3's job and it
must not inherit a score this file invented.

Sheets:
  JobBank   — the readable view, both origins side by side.
  Items     — the normalised table, one row per item, both origins. The real DB.
  Evidencia — item -> citation -> URL traceability, for auditing.
  Calidad   — per-dimension status, per origin.
"""
from __future__ import annotations

import logging
import time
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ..core.schemas import DERIVED_SUBTYPE, Item, Origin, RoleDossier
from ..core.store import EvidenceStore
from ..core.taxonomy import DIMENSIONS

NAVY = "1F3864"
GREY = "D9D9D9"
GREEN = "E2EFDA"
AMBER = "FFF2CC"
SALMON = "FCE4D6"
BLUE = "DDEBF7"

NO_DATA = "No se encontraron datos especificos"
NOT_APPLIED = "Formulario interno no aplicado"


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text).lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _header_style(cell, fill: str, font_color: str = "FFFFFF") -> None:
    cell.fill = PatternFill("solid", fgColor=fill)
    cell.font = Font(bold=True, color=font_color, size=11)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    edge = Side(style="thin", color="FFFFFF")
    cell.border = Border(left=edge, right=edge, top=edge, bottom=edge)


# =========================================================================
def write_jobbank(dossiers: list[RoleDossier],
                  path: str | Path = "out/JobBank.xlsx",
                  store: EvidenceStore | None = None,
                  role_names: dict[str, str] | None = None) -> Path:
    """
    `store` stays optional so phase 1 can write a workbook on its own. When
    given, Interno is filled from phase 2 — and roles that have ONLY internal
    data still get a row, otherwise a role whose form was answered but whose
    external research has not run would silently vanish from the report.
    """
    internal: dict[str, list[Item]] = {}
    if store is not None:
        for role_id in store.roles_with_items(Origin.INTERNAL.value):
            internal[role_id] = store.load_items(role_id, Origin.INTERNAL.value)

    names = role_names or {}
    known = {d.role_id for d in dossiers}
    extra = [
        RoleDossier(role_id=role_id, role_name=names.get(role_id, role_id),
                    dimensions_without_data=[d.id for d in DIMENSIONS])
        for role_id in internal if role_id not in known
    ]
    dossiers = list(dossiers) + extra

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    _sheet_jobbank(wb.active, dossiers, internal)
    _sheet_items(wb.create_sheet("Items"), dossiers, internal)
    _sheet_evidence(wb.create_sheet("Evidencia"), dossiers, internal)
    _sheet_quality(wb.create_sheet("Calidad"), dossiers, internal)
    return _save(wb, path)


def _save(wb: Workbook, path: Path) -> Path:
    """
    Windows locks an open workbook, so saving over one the user is reading
    raises PermissionError. Losing an entire research run — minutes of work and
    API quota — because a file was open in Excel is not an acceptable failure.
    Fall back to a timestamped name and say where it went.
    """
    try:
        wb.save(path)
        return path
    except PermissionError:
        fallback = path.with_name(
            f"{path.stem}_{time.strftime('%Y%m%d_%H%M%S')}{path.suffix}")
        wb.save(fallback)
        logging.getLogger("aletheia").warning(
            "%s is locked (open in Excel?). Written to %s instead.",
            path.name, fallback.name)
        return fallback


def build_from_store(store: EvidenceStore,
                     role_names: dict[str, str] | None = None) -> list[RoleDossier]:
    """Rebuild the phase 1 side from storage, so the workbook can be regenerated
    without re-running any research."""
    names = role_names or {}
    dossiers: list[RoleDossier] = []
    for role_id in store.roles_with_items(Origin.EXTERNAL.value):
        items = store.load_items(role_id, Origin.EXTERNAL.value)
        present = {i.dimension_id for i in items}
        evidence = store.evidence_for(role_id)
        dossiers.append(RoleDossier(
            role_id=role_id, role_name=names.get(role_id, role_id), items=items,
            dimensions_without_data=[d.id for d in DIMENSIONS if d.id not in present],
            evidence_count=len(evidence), url_count=len({e.url for e in evidence})))
    return dossiers


# =========================================================================
def _sheet_jobbank(ws, dossiers: list[RoleDossier],
                   internal: dict[str, list[Item]]) -> None:
    ws.title = "JobBank"

    column = 2
    for dimension in DIMENSIONS:
        ws.cell(row=1, column=column, value=dimension.label)
        ws.merge_cells(start_row=1, start_column=column,
                       end_row=1, end_column=column + 1)
        _header_style(ws.cell(row=1, column=column), NAVY)
        column += 2

    ws.cell(row=2, column=1, value="Cargo")
    _header_style(ws.cell(row=2, column=1), NAVY)
    column = 2
    for _ in DIMENSIONS:
        ws.cell(row=2, column=column, value="Interno")
        _header_style(ws.cell(row=2, column=column), GREY, "000000")
        ws.cell(row=2, column=column + 1, value="Externo")
        _header_style(ws.cell(row=2, column=column + 1), GREY, "000000")
        column += 2

    row = 3
    for dossier in sorted(dossiers, key=lambda d: d.role_name):
        internal_items = internal.get(dossier.role_id, [])
        people = len({i.person_id for i in internal_items if i.person_id})
        label = dossier.role_name
        if people:
            label += f"\n({people} respuesta{'s' if people != 1 else ''} interna"\
                     f"{'s' if people != 1 else ''})"
        name_cell = ws.cell(row=row, column=1, value=label)
        name_cell.font = Font(bold=True, size=10)
        name_cell.alignment = Alignment(vertical="top", wrap_text=True)

        column = 2
        for dimension in DIMENSIONS:
            # --- Interno (phase 2) -------------------------------------
            mine = [i for i in internal_items if i.dimension_id == dimension.id]
            if not internal_items:
                text = NOT_APPLIED
            elif not mine:
                text = NO_DATA
            else:
                text = _render_internal(mine, people)
            cell = ws.cell(row=row, column=column, value=text)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if text in (NO_DATA, NOT_APPLIED):
                cell.fill = PatternFill("solid", fgColor=AMBER)
                cell.font = Font(italic=True, color="7F6000")
            else:
                cell.fill = PatternFill("solid", fgColor=BLUE)

            # --- Externo (phase 1) -------------------------------------
            theirs = dossier.items_for(dimension.id)
            if not theirs or dimension.id in dossier.dimensions_without_data:
                text = NO_DATA
            else:
                text = _render_external(theirs)
            cell = ws.cell(row=row, column=column + 1, value=text)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if text == NO_DATA:
                cell.fill = PatternFill("solid", fgColor=AMBER)
                cell.font = Font(italic=True, color="7F6000")
            column += 2

        ws.row_dimensions[row].height = 170
        row += 1

    ws.column_dimensions["A"].width = 34
    for i in range(2, 2 + len(DIMENSIONS) * 2):
        ws.column_dimensions[get_column_letter(i)].width = 56
    ws.freeze_panes = "B3"


def _render_external(items: list[Item]) -> str:
    """Reference profile: what the occupation requires, per the sources."""
    declared = [i for i in items if i.subtype != DERIVED_SUBTYPE]
    lines: list[str] = []
    by_subtype: dict[str, list[Item]] = {}
    for item in sorted(declared, key=lambda i: (-i.confidence, i.canonical_text)):
        by_subtype.setdefault(item.subtype or "", []).append(item)

    for subtype, group in by_subtype.items():
        if subtype and len(by_subtype) > 1:
            lines.append(f"— {subtype.upper()} —")
        for item in group:
            sources = ", ".join(sorted({c.source_id for c in item.citations}))
            flag = "" if item.confidence >= 0.7 else " ⚠"
            head = f"• {item.canonical_text}"
            if item.level:
                head += f" [{item.level}]"
            lines.append(f"{head}  ({sources} · conf {item.confidence:.2f}){flag}")
            if item.definition:
                lines.append(f"    {item.definition[:240]}")
        lines.append("")
    return "\n".join(lines).strip()


def _render_internal(items: list[Item], people: int) -> str:
    """
    What the incumbents say the role involves, aggregated across them.

    Two numbers, both stated by people rather than computed here: how many named
    the item, and the mean criticality they gave it. An item 3 of 3 incumbents
    raise at criticality 9 is a different signal from one a single person
    mentioned, and that difference is what phase 3 needs to reason with.
    """
    declared = [i for i in items if i.subtype != DERIVED_SUBTYPE]
    derived = [i for i in items if i.subtype == DERIVED_SUBTYPE]

    buckets: dict[str, list[Item]] = defaultdict(list)
    for item in declared:
        buckets[_fold(item.canonical_text)].append(item)

    rows = []
    for group in buckets.values():
        ratings = [i.criticality for i in group if i.criticality is not None]
        rows.append((
            len({i.person_id for i in group}),
            sum(ratings) / len(ratings) if ratings else None,
            max(group, key=lambda i: len(i.canonical_text)).canonical_text,
        ))
    rows.sort(key=lambda r: (-r[0], -(r[1] or 0)))

    lines: list[str] = []
    for count, criticality, text in rows:
        share = f"{count}/{people}" if people else str(count)
        rating = f" · crit {criticality:.1f}" if criticality is not None else ""
        lines.append(f"• {text}  ({share} personas{rating})")

    if derived:
        seen = {_fold(i.canonical_text) for i in declared}
        extra = {_fold(i.canonical_text): i for i in derived
                 if _fold(i.canonical_text) not in seen}
        if extra:
            lines.append("")
            lines.append("— INFERIDO DE CREDENCIALES (no declarado) —")
            for item in list(extra.values())[:12]:
                lines.append(f"◦ {item.canonical_text}  (conf {item.confidence:.2f})")
    return "\n".join(lines).strip()


# =========================================================================
def _all_items(dossiers: list[RoleDossier],
               internal: dict[str, list[Item]]) -> Iterable[tuple[str, Item]]:
    for dossier in dossiers:
        for item in dossier.items:
            yield dossier.role_name, item
        for item in internal.get(dossier.role_id, []):
            yield dossier.role_name, item


def _sheet_items(ws, dossiers: list[RoleDossier],
                 internal: dict[str, list[Item]]) -> None:
    """The normalised table. This is what phases 3 and 4 consume."""
    columns = ["item_id", "role_id", "role_name", "dimension_id", "dimension",
               "origin", "person_id", "subtype", "canonical_text", "definition",
               "level", "numeric_value", "unit", "criticality",
               "independent_sources", "top_tier", "confidence", "state",
               "sources", "urls", "citation_count", "extracted_at"]
    for j, name in enumerate(columns, 1):
        ws.cell(row=1, column=j, value=name)
        _header_style(ws.cell(row=1, column=j), NAVY)

    labels = {d.id: d.label for d in DIMENSIONS}
    row = 2
    for role_name, item in _all_items(dossiers, internal):
        values = [
            item.item_id, item.role_id, role_name, item.dimension_id,
            labels.get(item.dimension_id, ""), item.origin.value, item.person_id,
            item.subtype, item.canonical_text, item.definition, item.level,
            item.numeric_value, item.unit, item.criticality,
            item.independent_sources,
            item.top_tier.value if item.top_tier else None,
            round(item.confidence, 4), item.state.value,
            ", ".join(sorted({c.source_id for c in item.citations})),
            " | ".join(sorted({c.url for c in item.citations}))[:2000],
            len(item.citations), item.extracted_at.isoformat(timespec="seconds"),
        ]
        for j, value in enumerate(values, 1):
            cell = ws.cell(row=row, column=j, value=value)
            if columns[j - 1] == "confidence" and isinstance(value, float):
                cell.fill = PatternFill("solid",
                                        fgColor=GREEN if value >= 0.7 else AMBER)
            if columns[j - 1] == "origin":
                cell.fill = PatternFill(
                    "solid", fgColor=BLUE if value == "internal" else GREEN)
        row += 1

    widths = {"canonical_text": 60, "definition": 70, "urls": 50,
              "item_id": 20, "person_id": 20}
    for j, name in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(j)].width = widths.get(name, 16)
    ws.freeze_panes = "D2"
    if row > 2:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{row - 1}"


def _sheet_evidence(ws, dossiers: list[RoleDossier],
                    internal: dict[str, list[Item]]) -> None:
    columns = ["item_id", "role_id", "origin", "dimension_id", "canonical_text",
               "evidence_id", "source_id", "tier", "url", "quote",
               "literal_ratio", "entailment"]
    for j, name in enumerate(columns, 1):
        ws.cell(row=1, column=j, value=name)
        _header_style(ws.cell(row=1, column=j), NAVY)
    row = 2
    for _, item in _all_items(dossiers, internal):
        for citation in item.citations:
            values = [item.item_id, item.role_id, item.origin.value,
                      item.dimension_id, item.canonical_text, citation.evidence_id,
                      citation.source_id, citation.tier.value, citation.url,
                      citation.quote, round(citation.literal_ratio, 3),
                      round(citation.entailment, 3)]
            for j, value in enumerate(values, 1):
                ws.cell(row=row, column=j, value=value)
            row += 1
    for j, name in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(j)].width = (
            60 if name in ("canonical_text", "quote", "url") else 16)
    ws.freeze_panes = "A2"


def _sheet_quality(ws, dossiers: list[RoleDossier],
                   internal: dict[str, list[Item]]) -> None:
    columns = ["cargo", "dimension", "externo_items", "externo_conf",
               "interno_items", "interno_personas", "interno_derivados", "estado"]
    for j, name in enumerate(columns, 1):
        ws.cell(row=1, column=j, value=name)
        _header_style(ws.cell(row=1, column=j), NAVY)
    row = 2
    for dossier in sorted(dossiers, key=lambda d: d.role_name):
        mine = internal.get(dossier.role_id, [])
        for dimension in DIMENSIONS:
            external = dossier.items_for(dimension.id)
            inner = [i for i in mine if i.dimension_id == dimension.id]
            derived = sum(1 for i in inner if i.subtype == DERIVED_SUBTYPE)
            confidence = (sum(i.confidence for i in external) / len(external)
                          if external else 0.0)
            if external and inner:
                status = "COMPARABLE"     # ready for phase 3
            elif external:
                status = "SOLO EXTERNO"
            elif inner:
                status = "SOLO INTERNO"
            else:
                status = "SIN DATOS"
            values = [dossier.role_name, dimension.label, len(external),
                      round(confidence, 3), len(inner),
                      len({i.person_id for i in inner if i.person_id}),
                      derived, status]
            for j, value in enumerate(values, 1):
                cell = ws.cell(row=row, column=j, value=value)
                if j == len(columns):
                    cell.fill = PatternFill("solid", fgColor={
                        "COMPARABLE": GREEN, "SOLO EXTERNO": AMBER,
                        "SOLO INTERNO": BLUE, "SIN DATOS": SALMON}[status])
            row += 1
    for j in range(1, len(columns) + 1):
        ws.column_dimensions[get_column_letter(j)].width = 36 if j <= 2 else 16
    ws.freeze_panes = "C2"

"""
Phase 2 — reading the internal form.

Design note, because it explains why this module is short.

Phase 1 needed an LLM extractor to turn prose into atomic items. Phase 2 does
not: the form already asks one item per cell. "Realizar revision de codigo" IS
the function. That removes the most fragile agent in the chain, and with it most
of the hallucination surface — nothing here is generated, only read.

What still needs code is the mess real respondents produce: blank answers with a
rating filled in, one cell holding three comma-separated competencies, the same
sentence pasted into two fields, a self-reported "Experiencia" filed under
technical skills. That is deterministic cleanup, not inference.

## Privacy

Emails, full names and national ID numbers exist in the export and are never
stored. They are read once to derive a pseudonymous `person_id` and dropped
before anything reaches the store or a model. The ID number adds nothing to
competency analysis, so keeping it would be risk without benefit.

## Grounding

Each response becomes an `Evidence` row with `url = form://<person_id>/<column>`
and the answer as its text. Gates G1-G3 then apply unchanged: an internal item
must cite a real form cell, and its quote must literally appear in the answer.
The rule does not relax because the data is internal — that is what makes a
development plan defensible when someone disputes it.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from ..core.schemas import Evidence, RawItem, Tier

# Internal sources are Tier A about the person and worthless about the
# occupation. Phase 3 must never let a self-report outrank O*NET on what the
# role requires — but on what this person does, nothing beats the incumbent.
INTERNAL_TIER = Tier.A
INTERNAL_SOURCE_ID = "internal_form"

# Splitting one cell into several items. Conservative on purpose: over-splitting
# turns "Diseñar, entrenar y evaluar modelos" into three false items.
SPLIT_PATTERN = re.compile(r"\s*;\s*|\s+\|\s+|\s*\u2022\s*")
FILLER = {"n/a", "na", "no aplica", "ninguno", "ninguna", "-", "--", "none",
          "no", "nada", "x", ".", "sin definir", "por definir"}
MIN_LENGTH = 4


def fold(text: str) -> str:
    """Lowercase, strip accents and non-breaking spaces, collapse whitespace."""
    text = str(text).replace("\xa0", " ")
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.split())


def person_key(*identifiers: Any, salt: str = "aletheia") -> str:
    """
    Pseudonymous, stable key. Same person across form editions maps to the same
    id; the id cannot be reversed into the identifiers.

    Salted because the identifier space is small — Colombian ID numbers are
    guessable, and an unsalted hash would be trivially reversible by brute force.
    """
    raw = "|".join(fold(i) for i in identifiers if i not in (None, ""))
    if not raw:
        raise ValueError("no identifiers supplied for person_key")
    return "p_" + hashlib.sha256((salt + "|" + raw).encode("utf-8")).hexdigest()[:16]


# =========================================================================
@dataclass
class FormSpec:
    identity: dict
    repeated_blocks: list[dict]
    single_fields: list[dict]
    multi_select: list[dict]

    @classmethod
    def load(cls, path: str | Path = "config/internal_form.yaml") -> "FormSpec":
        cfg = yaml.safe_load(open(path, encoding="utf-8"))
        return cls(identity=cfg["identity"],
                   repeated_blocks=cfg.get("repeated_blocks", []),
                   single_fields=cfg.get("single_fields", []),
                   multi_select=cfg.get("multi_select", []))

    def enrichable_subtypes(self) -> set[str]:
        return {b["subtype"] for b in self.repeated_blocks if b.get("enrich")}


@dataclass
class Response:
    """One person's answers, already stripped of identifiers."""
    person_id: str
    role_label: str
    area: str | None = None
    tenure: str | None = None
    answers: dict[str, str] = field(default_factory=dict)   # column -> answer
    ratings: dict[str, float] = field(default_factory=dict)  # column -> 1-10
    # Original spreadsheet column order. Ratings are matched to items by
    # position, so this must be the sheet's order — not the order two separate
    # dicts happen to iterate in.
    column_order: list[str] = field(default_factory=list)


class FormReader:
    """
    Reads the exported spreadsheet. Column matching is fold()-based so that a
    change in accents, capitalisation or non-breaking spaces between Forms
    exports does not silently drop a whole dimension.
    """

    def __init__(self, spec: FormSpec | None = None, salt: str = "aletheia"):
        self.spec = spec or FormSpec.load()
        self.salt = salt

    # ------------------------------------------------------------- reading
    def read(self, path: str | Path) -> list[Response]:
        import pandas as pd

        path = Path(path)
        if path.suffix.lower() in (".csv", ".tsv"):
            df = pd.read_csv(path, dtype=str,
                             sep="\t" if path.suffix.lower() == ".tsv" else ",")
        else:
            df = pd.read_excel(path, dtype=str)
        df = df.fillna("")

        columns = list(df.columns)
        folded = {fold(c): c for c in columns}
        pii_columns = self._match_pii(folded)
        role_column = self._match_one(folded, self.spec.identity["role"])
        area_column = self._match_one(folded, self.spec.identity.get("area", ""))
        tenure_column = self._match_one(folded, self.spec.identity.get("tenure", ""))

        if role_column is None:
            raise ValueError(
                f"Role column not found ('{self.spec.identity['role']}'). "
                f"Columns present: {columns[:8]}...")

        responses: list[Response] = []
        for _, row in df.iterrows():
            identifiers = [row[c] for c in pii_columns if c in row]
            if not any(str(i).strip() for i in identifiers):
                continue   # empty row
            response = Response(
                person_id=person_key(*identifiers, salt=self.salt),
                role_label=str(row[role_column]).strip(),
                area=str(row[area_column]).strip() if area_column else None,
                tenure=str(row[tenure_column]).strip() if tenure_column else None,
                column_order=[c for c in columns if c not in pii_columns],
            )
            for column in columns:
                if column in pii_columns:
                    continue   # identifiers never travel further than person_key
                value = str(row[column]).strip()
                if not value:
                    continue
                rating = _as_rating(value)
                if rating is not None and _looks_like_rating_column(column):
                    response.ratings[column] = rating
                else:
                    response.answers[column] = value
            responses.append(response)
        return responses

    def _match_pii(self, folded: dict[str, str]) -> list[str]:
        found = []
        for wanted in self.spec.identity.get("pii", []):
            column = self._match_one(folded, wanted)
            if column:
                found.append(column)
        return found

    @staticmethod
    def _match_one(folded: dict[str, str], wanted: str) -> str | None:
        if not wanted:
            return None
        target = fold(wanted)
        if target in folded:
            return folded[target]
        for key, original in folded.items():   # prefix match: Forms adds suffixes
            if key.startswith(target) or target in key:
                return original
        return None

    # -------------------------------------------------------- to raw items
    def to_raw_items(self, response: Response) -> tuple[list[RawItem], list[Evidence]]:
        """
        Produce atomic items plus the evidence backing them. Ratings are attached
        by position: `Responsabilidad 3` pairs with the third rating column that
        follows it, which is how Forms lays out repeated blocks.
        """
        items: list[RawItem] = []
        evidence: list[Evidence] = []
        rating_lookup = _ratings_by_position(response)

        folded_answers = {fold(c): (c, v) for c, v in response.answers.items()}

        def emit(column: str, answer: str, dimension: str, subtype: str | None,
                 criticality: float | None = None, numeric: bool = False,
                 unit: str | None = None) -> None:
            for piece in _split_answer(answer):
                ev = Evidence(
                    url=f"form://{response.person_id}/{_slug(column)}",
                    source_id=INTERNAL_SOURCE_ID, tier=INTERNAL_TIER,
                    title=f"{column} — {response.role_label}",
                    text=(f"Pregunta: {column}\n"
                          f"Cargo declarado: {response.role_label}\n"
                          f"Respuesta: {answer}"),
                    language="es")
                evidence.append(ev)
                value = None
                if numeric:
                    value = _first_number(piece)
                items.append(RawItem(
                    dimension_id=dimension, subtype=subtype,
                    canonical_text=piece, criticality=criticality,
                    numeric_value=value, unit=unit if numeric else None,
                    person_id=response.person_id,
                    evidence_ids=[ev.evidence_id], quotes=[piece[:280]]))

        # repeated blocks
        for block in self.spec.repeated_blocks:
            for n in range(1, int(block.get("count", 6)) + 1):
                wanted = fold(block["pattern"].format(n=n))
                match = folded_answers.get(wanted)
                if match is None:
                    match = next((v for k, v in folded_answers.items()
                                  if k == wanted), None)
                if match is None:
                    continue
                column, answer = match
                emit(column, answer, block["dimension"], block.get("subtype"),
                     criticality=rating_lookup.get(column))

        # single fields
        for spec in self.spec.single_fields:
            match = folded_answers.get(fold(spec["column"]))
            if match is None:
                continue
            column, answer = match
            emit(column, answer, spec["dimension"], spec.get("subtype"),
                 numeric=bool(spec.get("numeric")), unit=spec.get("unit"))

        # multi-select
        for spec in self.spec.multi_select:
            match = next((v for k, v in folded_answers.items()
                          if k.startswith(fold(spec["column"])[:40])), None)
            if match is None:
                continue
            column, answer = match
            separator = spec.get("separator", ";")
            for choice in [c.strip() for c in answer.split(separator) if c.strip()]:
                ev = Evidence(
                    url=f"form://{response.person_id}/{_slug(column)}",
                    source_id=INTERNAL_SOURCE_ID, tier=INTERNAL_TIER,
                    title=f"{column} — {response.role_label}",
                    text=f"Pregunta: {column}\nRespuesta: {answer}", language="es")
                evidence.append(ev)
                items.append(RawItem(
                    dimension_id=spec["dimension"], subtype=spec.get("subtype"),
                    canonical_text=choice, person_id=response.person_id,
                    evidence_ids=[ev.evidence_id], quotes=[choice[:280]]))

        return _drop_duplicates(items), evidence


# =========================================================================
def _looks_like_rating_column(column: str) -> bool:
    folded = fold(column)
    return "asigne de 1 a 10" in folded or "que tan crucial" in folded


def _as_rating(value: str) -> float | None:
    try:
        number = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 10 else None


def _ratings_by_position(response: Response) -> dict[str, float]:
    """
    Map each item column to the rating column that immediately follows it in the
    sheet. The rating headers are non-unique ("...crucial es 2", "...crucial es
    3"), so position is the only reliable link — which is why `column_order`
    must come from the spreadsheet and not from the parsed dicts.
    """
    lookup: dict[str, float] = {}
    ordered = response.column_order
    for index, column in enumerate(ordered):
        if _looks_like_rating_column(column):
            continue
        for following in ordered[index + 1: index + 2]:
            if following in response.ratings:
                lookup[column] = response.ratings[following]
    return lookup


def _split_answer(answer: str) -> list[str]:
    """
    Split only on unambiguous separators. Commas are left alone: "Diseñar,
    entrenar y evaluar modelos" is one activity, not three, and splitting it
    would manufacture items the respondent never wrote.
    """
    pieces = [p.strip(" .;,-\u2022") for p in SPLIT_PATTERN.split(answer)]
    return [p for p in pieces
            if len(p) >= MIN_LENGTH and fold(p) not in FILLER]


def _first_number(text: str) -> float | None:
    match = re.search(r"\d+(?:[.,]\d+)?", text)
    return float(match.group().replace(",", ".")) if match else None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")[:60]


def _drop_duplicates(items: list[RawItem]) -> list[RawItem]:
    """
    Same answer pasted into two fields is common ("Implementar lineamientos de
    desarrollo al equipo" appearing as Function 1 and Function 3). Keep the
    first, and keep the highest rating of the two.
    """
    seen: dict[tuple[str, str], RawItem] = {}
    for item in items:
        key = (item.dimension_id, fold(item.canonical_text))
        if key in seen:
            existing = seen[key]
            if (item.criticality or 0) > (existing.criticality or 0):
                existing.criticality = item.criticality
            continue
        seen[key] = item
    return list(seen.values())

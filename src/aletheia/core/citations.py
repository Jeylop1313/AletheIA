"""
Citation verification. No model runs here.

The rule the store already states: no item exists without an evidence_id that
exists in the database. This module extends that rule one step further out — to
the report — so that no claim reaches a committee without an item_id that
exists in the database either.

Why it is needed. The last run produced an HR report whose selection-criteria
section asserted external backing for ten behavioural competencies. Cross-
checking against section 1 of the same document, three of the ten were real;
the other seven — Teamwork, Problem-solving, Leadership, Communication and the
rest — were invented, and one run earlier they carried the word "inferido",
which reads as authorised rather than as made up. Nobody could tell by reading.

Two layers, and deliberately not a third:

  EXISTENCE   the cited item_id is in the database. Catches the fabricated
              claim: "Teamwork (external)" cites nothing that exists, because
              no such item was ever extracted.

  TYPE        the item is of the kind the sentence claims. A line asserting
              external backing must cite an item with origin='external'.
              Catches the claim that cites something real and describes it
              wrongly.

  Not built: whether the cited item actually supports the sentence. That needs
  semantic judgement — G4 with entailment — and it is weeks of work for a
  failure mode that has not yet occurred. It is a known limit of the
  instrument, and the annex says so rather than implying full verification.

The order matters and is the cheap part of the design: identifiers are emitted
by the writer while it writes, from the material it was given, and verified
afterwards. Attaching them afterwards would not be verification — it would be
attribution, and a model asked to attach sources to finished prose produces
plausible ones. That is the failure phase 1 was hardened against.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .schemas import Item, Origin
from .store import EvidenceStore

# it_ / ev_ followed by 16 hex chars — the format both _seal() methods produce.
ID_PATTERN = re.compile(r"\[((?:it|ev)_[0-9a-f]{6,32})\]")

# Wording that asserts what KIND of evidence backs a claim. If a line says this
# and cites an item of another origin, the line is wrong even though its id is
# real.
#
# The negative list matters as much as the positive one. The first run removed
# eleven rows of the training table — every one of them reading "Comprar
# externa" — because the word "externa" was read as a claim about where the
# evidence came from. It is not: buying training outside instead of building it
# in-house is an investment decision and says nothing about the source of the
# item. The check was right in mechanism and too blunt in wording, and it
# deleted a whole section of a deliverable.
EXTERNAL_CLAIM = re.compile(
    r"\b(extern[oa]s?|est[aá]ndar ocupacional|mercado|O\*?NET|ESCO|"
    r"referencia de mercado|doble respaldo)\b", re.I)
INTERNAL_CLAIM = re.compile(
    r"\b(intern[oa]s?|declarad[oa]s?|el formulario|los titulares|"
    r"quienes ocupan el cargo)\b", re.I)

# Phrases where "externa" / "interna" describe an INVESTMENT DECISION, not the
# provenance of the evidence. Stripped before the two patterns above are tried.
DECISION_WORDING = re.compile(
    r"\b(comprar|compra de|contratar|adquirir|construir|desarrollar|"
    r"tercerizar)\s+(la\s+)?(formaci[oó]n|capacitaci[oó]n|entrenamiento|"
    r"curso[s]?)?\s*(extern[oa]s?|intern[oa]s?)\b"
    r"|\bformaci[oó]n\s+(extern[oa]|intern[oa])\b"
    r"|\bcapacitaci[oó]n\s+(extern[oa]|intern[oa])\b"
    r"|\bproveedor(es)?\s+extern[oa]s?\b", re.I)


@dataclass
class LineVerdict:
    line_number: int
    text: str
    ids: list[str] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    origin_mismatch: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.unknown_ids and not self.origin_mismatch

    @property
    def anchored(self) -> bool:
        return bool(self.ids)

    @property
    def reason(self) -> str:
        if self.unknown_ids:
            return f"id inexistente: {', '.join(self.unknown_ids)}"
        if self.origin_mismatch:
            return f"origen no coincide: {', '.join(self.origin_mismatch)}"
        return ""


@dataclass
class Verification:
    lines: list[LineVerdict] = field(default_factory=list)
    known: dict[str, Item] = field(default_factory=dict)

    @property
    def removed(self) -> list[LineVerdict]:
        return [line for line in self.lines if not line.ok]

    @property
    def anchored(self) -> list[LineVerdict]:
        return [line for line in self.lines if line.anchored and line.ok]

    @property
    def cited_ids(self) -> list[str]:
        seen: list[str] = []
        for line in self.anchored:
            for item_id in line.ids:
                if item_id not in seen:
                    seen.append(item_id)
        return seen

    def summary(self) -> str:
        return (f"{len(self.anchored)} afirmaciones ancladas, "
                f"{len(self.removed)} retiradas, "
                f"{len(self.cited_ids)} items citados")


# ==========================================================================
def load_known_items(store: EvidenceStore) -> dict[str, Item]:
    """Every item in the database, by id. One pass, no model."""
    known: dict[str, Item] = {}
    for origin in (Origin.INTERNAL.value, Origin.EXTERNAL.value):
        for role_id in store.roles_with_items(origin):
            for item in store.load_items(role_id, origin):
                known[item.item_id] = item
    return known


def verify(text: str, known: dict[str, Item]) -> Verification:
    """
    Check line by line. A line is the unit because that is how these reports
    are written — a bullet, a table row — and because removing a whole
    paragraph for one bad citation would take true statements with it.
    """
    result = Verification(known=known)
    for number, line in enumerate(text.splitlines(), 1):
        ids = ID_PATTERN.findall(line)
        verdict = LineVerdict(line_number=number, text=line, ids=ids)
        # "Comprar externa" is a decision, not a provenance claim. Removing the
        # phrase before testing keeps the origin check on the words that
        # actually assert where the evidence came from.
        claim_text = DECISION_WORDING.sub(" ", line)
        for item_id in ids:
            item = known.get(item_id)
            if item is None:
                verdict.unknown_ids.append(item_id)
                continue
            says_external = bool(EXTERNAL_CLAIM.search(claim_text))
            says_internal = bool(INTERNAL_CLAIM.search(claim_text))
            if says_external and not says_internal and item.origin != Origin.EXTERNAL:
                verdict.origin_mismatch.append(
                    f"{item_id} es {item.origin.value}, la frase dice externo")
            elif says_internal and not says_external and item.origin != Origin.INTERNAL:
                verdict.origin_mismatch.append(
                    f"{item_id} es {item.origin.value}, la frase dice interno")
        result.lines.append(verdict)
    return result


def strip_ids(text: str) -> str:
    """
    Remove the markers from the body. The board prompt is right that a board
    does not read identifiers; traceability belongs in the annex and in the
    database. The markers exist so the check can happen, not so the reader
    sees them.
    """
    cleaned = ID_PATTERN.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return re.sub(r" +([.,;:)])", r"\1", cleaned)


def apply(text: str, verification: Verification,
          drop_unverified: bool = True) -> str:
    """
    Return the body with failing lines removed.

    Lines carrying no identifier are kept: headings, transitions and framing
    sentences legitimately cite nothing. What gets removed is a line that
    claims a source and gets it wrong — a fabricated id, or a real id of the
    wrong kind. That asymmetry is on purpose: silence is not the failure being
    guarded against, false attribution is.
    """
    if not drop_unverified:
        return strip_ids(text)
    bad = {line.line_number for line in verification.removed}
    kept = [line for number, line in enumerate(text.splitlines(), 1)
            if number not in bad]
    return strip_ids("\n".join(kept))


def annex(verification: Verification, role_names: dict[str, str] | None = None,
          limit: int = 200) -> str:
    """
    Part 7 of the approved report anatomy: the traceability annex. Every claim
    that survived, with the item behind it — and an explicit statement of what
    this check does NOT establish, so nobody reads it as full verification.
    """
    names = role_names or {}
    lines = ["## Anexo de trazabilidad", "",
             f"Verificacion automatica: {verification.summary()}.", ""]

    if verification.cited_ids:
        lines += ["| item_id | origen | cargo | enunciado |",
                  "|---------|--------|-------|-----------|"]
        for item_id in verification.cited_ids[:limit]:
            item = verification.known[item_id]
            lines.append(
                f"| `{item_id}` | {item.origin.value} | "
                f"{names.get(item.role_id, item.role_id)} | "
                f"{item.canonical_text[:90]} |")
        lines.append("")

    if verification.removed:
        lines += ["### Afirmaciones retiradas antes de la entrega", ""]
        for line in verification.removed:
            lines.append(f"- linea {line.line_number}: {line.reason}")
            lines.append(f"  > {strip_ids(line.text).strip()[:150]}")
        lines.append("")

    lines += [
        "### Alcance de esta verificacion", "",
        "Se comprobo que cada identificador citado existe en la base y que su "
        "origen coincide con lo que la frase afirma. NO se comprobo que el "
        "item citado respalde semanticamente la afirmacion: eso exige juicio "
        "de contenido y no esta implementado. Es un limite conocido del "
        "instrumento.",
    ]
    return "\n".join(lines)

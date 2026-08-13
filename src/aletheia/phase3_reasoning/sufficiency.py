"""
Sufficiency — how thin is the evidence behind each concept.

No model runs here. Every number is a COUNT over rows that phases 1 and 2
already wrote, so this costs nothing and cannot hallucinate.

It exists because of what the last run did. The refuter dismissed all five
hypotheses with the same sentence — "one role, a handful of people" — and it
did not deduce that: `Observation.detail` had already spelled the counts out in
prose, and the model copied them back. Counting is arithmetic; paying a
reasoner to do it is both expensive and, as that run showed, unreliable. The
counts belong here, computed once, and travel as fields rather than as
sentences buried in text.

Two rules the counting has to respect:

  Derived items do not count as declarations. An item carrying
  DERIVED_SUBTYPE was inferred from a credential, not stated by anyone.
  Counting it as a declaration would defend a development plan on a competency
  nobody ever claimed.

  Internal and external never mix. `people` only means anything for internal
  items: phase 1 items describe an occupation, not a person, and their
  `person_id` is always None.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from ..core.schemas import DERIVED_SUBTYPE, Item, Origin
from ..core.store import EvidenceStore


def normalise(text: str) -> str:
    """
    Fold case, whitespace and accents so "Análisis Estadístico" and "analisis
    estadistico" count as one concept. Deliberately conservative: it does not
    stem or translate, because merging concepts that are merely similar would
    destroy the rare item this whole layer exists to find.
    """
    folded = unicodedata.normalize("NFKD", text.strip().lower())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(folded.split())


@dataclass
class ConceptCount:
    """One concept, and how much of the organisation actually declared it."""
    label: str                                  # first spelling seen
    key: str                                    # normalised
    dimension_id: str
    people: int = 0                             # distinct respondents
    roles: list[str] = field(default_factory=list)
    item_ids: list[str] = field(default_factory=list)
    criticalities: list[float] = field(default_factory=list)
    has_external: bool = False                  # exists as an external item too
    derived_only: bool = False                  # only ever inferred, never stated

    @property
    def role_count(self) -> int:
        return len(self.roles)

    @property
    def single_person(self) -> bool:
        return self.people == 1

    @property
    def single_role(self) -> bool:
        return self.role_count == 1

    @property
    def mean_criticality(self) -> float | None:
        if not self.criticalities:
            return None
        return sum(self.criticalities) / len(self.criticalities)

    @property
    def max_criticality(self) -> float | None:
        return max(self.criticalities) if self.criticalities else None


@dataclass
class RoleCount:
    role_id: str
    people: int = 0
    internal_items: int = 0
    external_items: int = 0

    @property
    def has_external_profile(self) -> bool:
        return self.external_items > 0

    @property
    def thin(self) -> bool:
        """Fewer than two respondents: no contrast between incumbents."""
        return self.people < 2


@dataclass
class Sufficiency:
    concepts: dict[str, ConceptCount] = field(default_factory=dict)
    roles: dict[str, RoleCount] = field(default_factory=dict)

    # ------------------------------------------------------------------
    @property
    def people(self) -> int:
        return sum(r.people for r in self.roles.values())

    def shared(self, minimum: int = 2) -> list[ConceptCount]:
        """Concepts declared in `minimum` roles or more, most shared first."""
        out = [c for c in self.concepts.values() if c.role_count >= minimum]
        return sorted(out, key=lambda c: (-c.role_count, -(c.mean_criticality or 0)))

    def confined(self) -> list[ConceptCount]:
        """Concepts living in a single role. Where the rare signal hides."""
        return sorted((c for c in self.concepts.values() if c.single_role),
                      key=lambda c: -(c.max_criticality or 0))

    def for_item(self, item_id: str) -> ConceptCount | None:
        for concept in self.concepts.values():
            if item_id in concept.item_ids:
                return concept
        return None

    def gaps(self, role_names: dict[str, str] | None = None) -> list[str]:
        """
        Thin spots, stated plainly. These are facts about the sample, not
        findings about the organisation, and they must not be presented as
        reasons a hypothesis failed.
        """
        names = role_names or {}
        out: list[str] = []
        for role_id, role in sorted(self.roles.items()):
            if role.thin:
                out.append(f"{names.get(role_id, role_id)}: "
                           f"{role.people} respuesta(s). Sin contraste entre "
                           f"titulares del mismo cargo.")
        missing = [names.get(r, r) for r, c in sorted(self.roles.items())
                   if not c.has_external_profile]
        if missing:
            out.append("Sin perfil externo (fase 1): " + ", ".join(missing))
        return out


# ==========================================================================
def compute(store: EvidenceStore) -> Sufficiency:
    """Read both origins for every role and count. One pass, no model."""
    role_ids = sorted(set(store.roles_with_items(Origin.INTERNAL.value))
                      | set(store.roles_with_items(Origin.EXTERNAL.value)))
    result = Sufficiency()
    external_keys: set[str] = set()
    derived_keys: set[str] = set()

    for role_id in role_ids:
        internal = store.load_items(role_id, Origin.INTERNAL.value)
        external = store.load_items(role_id, Origin.EXTERNAL.value)
        result.roles[role_id] = RoleCount(
            role_id=role_id,
            people=len({i.person_id for i in internal if i.person_id}),
            internal_items=len(internal),
            external_items=len(external))

        for item in external:
            external_keys.add(normalise(item.canonical_text))

        for item in internal:
            key = normalise(item.canonical_text)
            if item.subtype == DERIVED_SUBTYPE:
                # Recorded so the concept can be flagged, never counted as a
                # declaration.
                derived_keys.add(key)
                continue
            concept = result.concepts.get(key)
            if concept is None:
                concept = ConceptCount(label=item.canonical_text, key=key,
                                       dimension_id=item.dimension_id)
                result.concepts[key] = concept
            if role_id not in concept.roles:
                concept.roles.append(role_id)
            concept.item_ids.append(item.item_id)
            if item.criticality is not None:
                concept.criticalities.append(item.criticality)

    # `people` per concept counts distinct respondents across all roles, so it
    # is resolved after the sweep rather than per role.
    people_by_key: dict[str, set[str]] = {}
    for role_id in role_ids:
        for item in store.load_items(role_id, Origin.INTERNAL.value):
            if item.subtype == DERIVED_SUBTYPE or not item.person_id:
                continue
            people_by_key.setdefault(normalise(item.canonical_text),
                                     set()).add(item.person_id)
    for key, concept in result.concepts.items():
        concept.people = len(people_by_key.get(key, ()))
        concept.has_external = key in external_keys

    for key in derived_keys - set(result.concepts):
        # Inferred from a credential and never declared by anyone. Kept visible
        # instead of dropped, but marked, so nothing downstream can read it as
        # something a person said.
        result.concepts[key] = ConceptCount(
            label=key, key=key, dimension_id="", derived_only=True)

    return result


# ==========================================================================
def as_prompt_block(sufficiency: Sufficiency,
                    role_names: dict[str, str] | None = None,
                    limit: int = 60) -> str:
    """
    Compact block for the manager's prompt. Counts as fields, never as prose:
    a sentence like "only one role reports this" invites the model to repeat
    the judgement instead of making its own.
    """
    names = role_names or {}
    lines = ["## SUFICIENCIA (conteos, sin interpretacion)"]
    for role_id, role in sorted(sufficiency.roles.items()):
        lines.append(f"- {names.get(role_id, role_id)}: personas={role.people} "
                     f"items_internos={role.internal_items} "
                     f"perfil_externo={'si' if role.has_external_profile else 'no'}")

    lines.append("\n### Conceptos en varios cargos")
    for concept in sufficiency.shared()[:limit]:
        crit = (f" crit={concept.mean_criticality:.1f}"
                if concept.mean_criticality is not None else "")
        lines.append(f"- {concept.label} | cargos={concept.role_count} "
                     f"personas={concept.people}{crit} "
                     f"externo={'si' if concept.has_external else 'no'}")

    lines.append("\n### Conceptos en un solo cargo")
    for concept in sufficiency.confined()[:limit]:
        crit = (f" crit={concept.max_criticality:.1f}"
                if concept.max_criticality is not None else "")
        lines.append(f"- {concept.label} | personas={concept.people}{crit} "
                     f"externo={'si' if concept.has_external else 'no'}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    store = EvidenceStore(sys.argv[1] if len(sys.argv) > 1 else "out/aletheia.db")
    s = compute(store)
    print(f"cargos: {len(s.roles)}   personas: {s.people}   "
          f"conceptos: {len(s.concepts)}")
    print(f"  en varios cargos : {len(s.shared())}")
    print(f"  en un solo cargo : {len(s.confined())}")
    print(f"  con contraparte externa: "
          f"{sum(1 for c in s.concepts.values() if c.has_external)}")
    print("\nvacios:")
    for gap in s.gaps():
        print(f"  - {gap}")
    store.close()

"""
Phase 3, layer 1 — reading and contrast.

No model runs in this module. Everything here is counting and comparison over
the raw items, which is what a hypothesis has to rest on. Keeping it mechanical
means an observation can always be traced back to rows in the database, and the
reasoner upstream cannot invent one.

## Why the internal data arrives raw

Phases 1 and 2 aggregate for display: the workbook shows "3/3 people, criticality
9.0". This layer must NOT read that. A summary keeps what repeats, and the
strategic signal lives in what does not repeat — the finding that started this
project was one function, in one role, mentioned by one person, months before
leadership named it a priority. Aggregate first and it disappears.

So the quality gates' logic is inverted here. G5 rewards multi-source consensus
and G7 discards dimensions with few items; both are right for the JobBank and
wrong for this. What protects against hallucination downstream is not consensus
but refutation — see `agents.py`.

## The three contrasts

Data alone means nothing. Meaning comes from comparison, and there are exactly
three frames worth comparing against:

    A · vs the occupational standard   always available (phase 1)
    B · vs declared strategy           optional (only if OKRs were uploaded)
    C · vs the previous run            optional (second run onwards)

Each degrades on its own. Without OKRs the report answers "where do we stand
against the market" instead of "can we execute what we said". Without history
there is no movement reading. A never fails.
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Optional

from ..core.schemas import ContrastKind, Item, Observation, Origin
from ..core.store import EvidenceStore
from ..core.taxonomy import DIMENSIONS

# An item this critical held by one person is a dependency worth naming.
CONCENTRATION_CRITICALITY = 7.0
# Above this, an internal concept is considered already covered by the standard.
# Deliberately high: a false "uncatalogued" is noise the reasoner can dismiss,
# while a false "covered" hides exactly the signal this layer exists to find.
MATCH_THRESHOLD = float(os.getenv("ALETHEIA_MATCH_THRESHOLD", "0.62"))
# Appearing in this many unrelated roles is convergence, not coincidence.
CONVERGENCE_ROLES = 3


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text).lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.split())


def tokens(text: str) -> set[str]:
    stop = {"de", "la", "el", "los", "las", "un", "una", "y", "o", "en", "a",
            "del", "al", "para", "por", "con", "sin", "que", "se", "su", "sus",
            "the", "of", "and", "or", "in", "to", "for", "with", "on", "as"}
    return {w for w in re.findall(r"\w+", fold(text)) if w not in stop and len(w) > 3}


# =========================================================================
@dataclass
class Entry:
    """One concept as it appears across the organisation."""
    label: str
    dimension_id: str
    items: list[Item] = field(default_factory=list)

    @property
    def role_ids(self) -> set[str]:
        return {i.role_id for i in self.items}

    @property
    def people(self) -> int:
        return len({i.person_id for i in self.items if i.person_id})

    @property
    def max_criticality(self) -> Optional[float]:
        ratings = [i.criticality for i in self.items if i.criticality is not None]
        return max(ratings) if ratings else None

    @property
    def mean_criticality(self) -> Optional[float]:
        ratings = [i.criticality for i in self.items if i.criticality is not None]
        return sum(ratings) / len(ratings) if ratings else None

    @property
    def item_ids(self) -> list[str]:
        return [i.item_id for i in self.items]


class Inventory:
    """
    Every internal item, grouped by concept ACROSS roles.

    Grouping is exact match after folding — deliberately blunt. A looser
    grouping would merge concepts that are only superficially alike, which is
    the same error the precedent layer guards against, one level down. Where two
    labels are the same concept written differently, that is for the reasoner to
    notice, not for a threshold to decide.
    """

    def __init__(self, store: EvidenceStore, role_ids: Iterable[str] | None = None):
        self.store = store
        self.role_ids = list(role_ids or store.roles_with_items(Origin.INTERNAL.value))
        self.entries: dict[tuple[str, str], Entry] = {}
        self._load()

    def _load(self) -> None:
        for role_id in self.role_ids:
            for item in self.store.load_items(role_id, Origin.INTERNAL.value):
                key = (item.dimension_id, fold(item.canonical_text))
                entry = self.entries.get(key)
                if entry is None:
                    entry = Entry(label=item.canonical_text,
                                  dimension_id=item.dimension_id)
                    self.entries[key] = entry
                # Keep the most informative wording as the label.
                if len(item.canonical_text) > len(entry.label):
                    entry.label = item.canonical_text
                entry.items.append(item)

    def all(self) -> list[Entry]:
        return list(self.entries.values())

    def by_dimension(self, dimension_id: str) -> list[Entry]:
        return [e for e in self.entries.values() if e.dimension_id == dimension_id]

    @property
    def people(self) -> int:
        return len({i.person_id for e in self.entries.values()
                    for i in e.items if i.person_id})

    def as_prompt_block(self, limit: int = 200_000) -> str:
        """
        The whole inventory, unsummarised, for the reasoner. ~450 lines for 18
        people is roughly 30k tokens: it fits whole in a modern context window,
        so there is no reason to compress it and every reason not to.
        """
        blocks: list[str] = []
        for dimension in DIMENSIONS:
            entries = sorted(self.by_dimension(dimension.id),
                             key=lambda e: (-len(e.role_ids), -e.people))
            if not entries:
                continue
            lines = [f"\n### {dimension.label}"]
            for entry in entries:
                roles = ", ".join(sorted(entry.role_ids))
                rating = (f" crit={entry.mean_criticality:.1f}"
                          if entry.mean_criticality is not None else "")
                lines.append(f"- {entry.label} | personas={entry.people}"
                             f"{rating} | cargos=[{roles}]")
            blocks.append("\n".join(lines))
        text = "\n".join(blocks)
        return text[:limit]


# =========================================================================
# CONTRAST A — against the occupational standard (always available)
# =========================================================================
def contrast_standard(inventory: Inventory, store: EvidenceStore) -> list[Observation]:
    """
    Two readings come out of the same comparison, and both matter.

    Uncatalogued: internal work no occupational dictionary covers — work the
    organisation invented, or an emerging capability. Either is strategically
    interesting, and it is the reading this whole layer exists for.

    Convergence: the same concept surfacing in roles that share no reporting
    line. That is how a posture like trust & safety becomes visible without
    anyone declaring it.
    """
    observations: list[Observation] = []

    external: dict[str, list[str]] = defaultdict(list)
    for role_id in inventory.role_ids:
        for item in store.load_items(role_id, Origin.EXTERNAL.value):
            external[item.dimension_id].append(item.canonical_text)

    matcher = _Matcher(external)

    # A dimension with no external profile cannot be contrasted — and going
    # quiet about it is dangerous, because that is exactly where the finding
    # that started this project lived: a job function, in a dimension phase 1
    # had returned empty. Silence would read as "nothing uncatalogued here".
    dimensions_present = {e.dimension_id for e in inventory.all()}
    for dimension_id in sorted(dimensions_present):
        if external.get(dimension_id):
            continue
        blind = [e for e in inventory.by_dimension(dimension_id)]
        observations.append(Observation(
            kind=ContrastKind.STANDARD,
            label=f"Dimension sin perfil externo: {dimension_id}",
            detail=(f"{len(blind)} concepto(s) internos no se pueden contrastar "
                    "contra el estandar ocupacional porque la fase 1 no produjo "
                    "datos para esta dimension. Todo lo de aqui podria ser "
                    "trabajo no catalogado y no hay forma de saberlo."),
            role_ids=sorted({r for e in blind for r in e.role_ids}),
            item_ids=[i for e in blind for i in e.item_ids]))

    for entry in inventory.all():
        if not external.get(entry.dimension_id):
            continue          # already reported as a blind dimension above
        nearest, score = matcher.nearest(entry.dimension_id, entry.label)
        if score >= MATCH_THRESHOLD:
            continue
        near_note = (f' Lo mas cercano en el estandar: "{nearest}" '
                     f"(parecido {score:.2f}, por debajo del umbral "
                     f"{MATCH_THRESHOLD:.2f})." if nearest else "")
        observations.append(Observation(
            kind=ContrastKind.STANDARD,
            label=f"Sin contraparte en el estandar: {entry.label}",
            detail=(f"Aparece en {len(entry.role_ids)} cargo(s) y "
                    f"{entry.people} persona(s), dimension {entry.dimension_id}."
                    f"{near_note} "
                    "Ningun diccionario ocupacional recolectado lo contempla."),
            role_ids=sorted(entry.role_ids), item_ids=entry.item_ids,
            people=entry.people, max_criticality=entry.max_criticality,
            single_person=entry.people == 1))

    for entry in inventory.all():
        if len(entry.role_ids) >= CONVERGENCE_ROLES:
            observations.append(Observation(
                kind=ContrastKind.STANDARD,
                label=f"Convergencia entre cargos: {entry.label}",
                detail=(f"Mencionado en {len(entry.role_ids)} cargos distintos "
                        f"por {entry.people} personas."),
                role_ids=sorted(entry.role_ids), item_ids=entry.item_ids,
                people=entry.people, max_criticality=entry.max_criticality))

    for entry in inventory.all():
        rating = entry.max_criticality
        if entry.people == 1 and rating is not None and rating >= CONCENTRATION_CRITICALITY:
            observations.append(Observation(
                kind=ContrastKind.STANDARD,
                label=f"Dependencia de una sola persona: {entry.label}",
                detail=(f"Criticidad declarada {rating:.1f}/10 y una sola "
                        f"persona lo reporta, en {sorted(entry.role_ids)}."),
                role_ids=sorted(entry.role_ids), item_ids=entry.item_ids,
                people=1, max_criticality=rating, single_person=True))
    return observations


class _Matcher:
    """
    Finds the nearest standard concept for an internal one.

    Lexical overlap fails here for a reason that has already bitten this project
    once, in gate G4: the internal form is answered in Spanish and O*NET is in
    English. "Adaptabilidad" and "Adaptability" share no tokens, so a word-based
    comparison marked every standard behavioural competency as uncatalogued —
    and when 70% of the inventory is flagged, the flag means nothing.

    The multilingual embedder already loaded for G6 crosses that gap. Note what
    it does and does not do here: it RETRIEVES the nearest candidate and reports
    the similarity. It does not rule. The observation carries the candidate and
    the score so the reasoner, which reads the text, decides whether that
    counts as coverage. A cosine is not a verdict.

    Falls back to lexical overlap when the embedder is unavailable, which is
    wrong across languages but better than nothing.
    """

    def __init__(self, external: dict[str, list[str]]):
        self.external = external
        self.model = _load_embedder()
        self._cache: dict[str, object] = {}

    def nearest(self, dimension_id: str, label: str) -> tuple[str, float]:
        reference = self.external.get(dimension_id, [])
        if not reference:
            return "", 0.0
        if self.model is None:
            best, score = "", 0.0
            for candidate in reference:
                overlap = _jaccard(label, candidate)
                if overlap > score:
                    best, score = candidate, overlap
            return best, score

        vectors = self._cache.get(dimension_id)
        if vectors is None:
            vectors = self.model(reference)
            self._cache[dimension_id] = vectors
        query = self.model([label])[0]
        best_index, best_score = 0, -1.0
        for index, vector in enumerate(vectors):
            score = float(sum(a * b for a, b in zip(query, vector)))
            if score > best_score:
                best_index, best_score = index, score
        return reference[best_index], max(0.0, best_score)


def _jaccard(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _load_embedder():
    """Same model G6 already uses. Nothing new is being installed here."""
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
        return lambda texts: model.encode(list(texts), normalize_embeddings=True)
    except Exception:
        return None


# =========================================================================
# CONTRAST B — against declared strategy (optional)
# =========================================================================
def contrast_strategy(inventory: Inventory, strategy_text: str) -> list[Observation]:
    """
    Only runs if a strategy document was uploaded. Without it the report cannot
    answer "can we execute what we said", and the layer loses its sharpest
    reading: work that runs AHEAD of the declaration is only visible when there
    is a declaration to run ahead of.

    The match is intentionally crude: token overlap flags candidates, and the
    reasoner decides what they mean. A stricter rule here would only hide
    material from the model that is better placed to judge it.
    """
    if not strategy_text.strip():
        return []
    declared = tokens(strategy_text)
    observations: list[Observation] = []

    for entry in inventory.all():
        if tokens(entry.label) & declared:
            observations.append(Observation(
                kind=ContrastKind.STRATEGY,
                label=f"Capacidad alineada con lo declarado: {entry.label}",
                detail=(f"Coincide con terminos del documento de estrategia. "
                        f"{entry.people} persona(s), {len(entry.role_ids)} cargo(s)."),
                role_ids=sorted(entry.role_ids), item_ids=entry.item_ids,
                people=entry.people, max_criticality=entry.max_criticality,
                single_person=entry.people == 1))

    covered = set()
    for entry in inventory.all():
        covered |= tokens(entry.label)
    orphan = declared - covered
    if orphan:
        observations.append(Observation(
            kind=ContrastKind.STRATEGY,
            label="Prioridades declaradas sin respaldo interno visible",
            detail=("Terminos presentes en la estrategia y ausentes del "
                    "inventario interno: " + ", ".join(sorted(orphan)[:40])),
            role_ids=[], item_ids=[]))
    return observations


# =========================================================================
# CONTRAST C — against the previous run (optional)
# =========================================================================
def contrast_history(inventory: Inventory,
                     previous: dict[str, dict]) -> list[Observation]:
    """
    Movement, not state. A capability that appeared in one role and now appears
    in four is a direction, visible without anyone declaring anything. The
    purest direction sensor the system has, and it only costs keeping the
    runs.

    `previous` is the snapshot written by `snapshot()` on an earlier run.
    """
    if not previous:
        return []
    observations: list[Observation] = []
    current = snapshot(inventory)

    for key, now in current.items():
        before = previous.get(key)
        if before is None:
            observations.append(Observation(
                kind=ContrastKind.HISTORY,
                label=f"Capacidad nueva: {now['label']}",
                detail=(f"No aparecia en la corrida anterior. Ahora en "
                        f"{now['roles']} cargo(s), {now['people']} persona(s)."),
                role_ids=now["role_ids"], item_ids=now["item_ids"],
                people=now["people"], max_criticality=now.get("max_criticality")))
        elif now["roles"] > before["roles"]:
            observations.append(Observation(
                kind=ContrastKind.HISTORY,
                label=f"Capacidad en expansion: {now['label']}",
                detail=(f"Pasa de {before['roles']} a {now['roles']} cargos "
                        f"entre corridas."),
                role_ids=now["role_ids"], item_ids=now["item_ids"],
                people=now["people"], max_criticality=now.get("max_criticality")))

    for key, before in previous.items():
        if key not in current:
            observations.append(Observation(
                kind=ContrastKind.HISTORY,
                label=f"Capacidad que desaparecio: {before['label']}",
                detail=(f"Estaba en {before['roles']} cargo(s) y ya no se "
                        "reporta. Puede ser salida de personal, cambio de "
                        "foco, o simplemente que no respondieron."),
                role_ids=before.get("role_ids", []), item_ids=[]))
    return observations


def snapshot(inventory: Inventory) -> dict[str, dict]:
    """Serialisable state of a run, for the next run to compare against."""
    out: dict[str, dict] = {}
    for (dimension_id, key), entry in inventory.entries.items():
        out[f"{dimension_id}|{key}"] = {
            "label": entry.label,
            "roles": len(entry.role_ids),
            "role_ids": sorted(entry.role_ids),
            "people": entry.people,
            "item_ids": entry.item_ids,
            "max_criticality": entry.max_criticality,
        }
    return out

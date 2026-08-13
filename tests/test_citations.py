"""
The verifier has to catch the two failures that actually happened.

Run 1 of the HR report asserted external backing for ten behavioural
competencies. Three existed; seven — Teamwork, Problem-solving, Leadership,
Communication and the rest — were invented, and an earlier run labelled them
"(inferido)", which reads as authorised rather than as fabricated.

No network, no model.

The store is opened inside a context manager and always closed. On Linux a
temporary directory holding an open SQLite file deletes fine; on Windows it
raises WinError 32, so a test that leaves the connection open passes on one
machine and fails on the other.
"""
from __future__ import annotations

from contextlib import contextmanager

from aletheia.core import citations
from aletheia.core.schemas import Item, Origin
from aletheia.core.store import EvidenceStore


@contextmanager
def _fixture(tmp_path):
    """Yields (known_items, internal_id, external_id) and closes the store."""
    store = EvidenceStore(str(tmp_path / "t.db"))
    try:
        items = [
            Item(role_id="r1", dimension_id="behavioral_competencies",
                 origin=Origin.INTERNAL, person_id="p1",
                 canonical_text="Trabajo en equipo", criticality=8),
            Item(role_id="r1", dimension_id="behavioral_competencies",
                 origin=Origin.EXTERNAL, canonical_text="Integrity"),
        ]
        store.save_items(items)
        yield (citations.load_known_items(store),
               items[0].item_id, items[1].item_id)
    finally:
        store.close()


def test_fabricated_id_is_removed(tmp_path):
    with _fixture(tmp_path) as (known, internal, _):
        text = (f"- Teamwork (externo, inferido) [it_{'0' * 16}]\n"
                f"- Trabajo en equipo declarado por los titulares [{internal}]")
        verification = citations.verify(text, known)
        body = citations.apply(text, verification)
        assert "Teamwork" not in body
        assert "Trabajo en equipo" in body
        assert len(verification.removed) == 1


def test_real_id_wrong_origin_is_removed(tmp_path):
    """Cites something that exists and describes it as something it is not."""
    with _fixture(tmp_path) as (known, internal, _):
        text = (f"- Trabajo en equipo, con respaldo del estandar "
                f"ocupacional [{internal}]")
        verification = citations.verify(text, known)
        assert citations.apply(text, verification).strip() == ""
        assert "origen no coincide" in verification.removed[0].reason


def test_correct_external_claim_survives(tmp_path):
    with _fixture(tmp_path) as (known, _, external):
        text = (f"- Integrity, respaldado por el estandar ocupacional "
                f"externo [{external}]")
        verification = citations.verify(text, known)
        assert not verification.removed
        assert "Integrity" in citations.apply(text, verification)


def test_unanchored_prose_survives(tmp_path):
    """
    Headings and transitions cite nothing and must not be deleted. Silence is
    not the failure being guarded against; false attribution is.
    """
    with _fixture(tmp_path) as (known, _, _external):
        text = "### Banco de criterios de seleccion\n\nA continuacion, los criterios."
        verification = citations.verify(text, known)
        assert citations.apply(text, verification).strip() == text.strip()


def test_markers_are_stripped_from_the_body(tmp_path):
    with _fixture(tmp_path) as (known, internal, _):
        text = f"- Trabajo en equipo, declarado por los titulares [{internal}]."
        body = citations.apply(text, citations.verify(text, known))
        assert internal not in body
        assert "  " not in body          # no double space where the marker was
        assert body.rstrip().endswith(".")


def test_annex_lists_survivors_and_removals(tmp_path):
    with _fixture(tmp_path) as (known, _, external):
        text = (f"- Integrity, del estandar externo [{external}]\n"
                f"- Teamwork (externo) [it_{'f' * 16}]")
        annex = citations.annex(citations.verify(text, known), {"r1": "Research"})
        assert external in annex
        assert "retiradas" in annex.lower()
        assert "NO se comprobo" in annex      # the limit is stated, not implied


def test_investment_decision_is_not_a_provenance_claim(tmp_path):
    """
    "Comprar externa" is where to buy training, not where the evidence came
    from. The first run removed eleven rows of the training table over that
    word, deleting a whole section of the deliverable.
    """
    with _fixture(tmp_path) as (known, internal, _):
        text = (f"| Programacion en Python | 9.0 | Comprar externa | [{internal}]\n"
                f"- Se sugiere formacion externa para este item [{internal}]\n"
                f"- Contratar proveedores externos de capacitacion [{internal}]")
        verification = citations.verify(text, known)
        assert not verification.removed, verification.removed[0].reason if verification.removed else ""
        assert "Python" in citations.apply(text, verification)


if __name__ == "__main__":
    import pathlib
    import tempfile

    failures = 0
    for name, function in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        # ignore_cleanup_errors keeps a stray file handle from turning a passing
        # test into a traceback on Windows.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            try:
                function(pathlib.Path(directory))
                print(f"ok    {name}")
            except AssertionError as error:
                failures += 1
                print(f"FALLO {name}: {error}")
    print(f"\n{failures} fallo(s)" if failures else "\ntodas pasan")

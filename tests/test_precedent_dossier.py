"""
The precedent dossier must not lose a whole stream to truncation.

Written against the failure, not against the function. The old code cut
`evidence[:60]` over a list built in thread-completion order, so whether the
negative-case stream reached the extractor depended on which thread finished
first. That failure is invisible in the output: a dossier of successes reads
exactly like a world where the action always works.

Runs without network or model.
"""
from __future__ import annotations

from aletheia.core.schemas import Evidence, Tier
from aletheia.phase3_reasoning.agents import format_precedent_dossier


def _chunk(source_id: str, tier: Tier, n: int) -> Evidence:
    return Evidence(url=f"https://{source_id}.example/{n}", source_id=source_id,
                    tier=tier, title=f"{source_id} {n}", chunk_index=n,
                    text=f"{source_id} fragmento {n}. " + "x" * 400)


def _arrival_order() -> list[Evidence]:
    """
    The realistic bad case: three fat streams land first, the negative stream —
    the one with no domain filter, and therefore the slowest — lands last and
    small.
    """
    evidence: list[Evidence] = []
    for n in range(40):
        evidence.append(_chunk("precedent_academic", Tier.A, n))
    for n in range(30):
        evidence.append(_chunk("precedent_institutional", Tier.A, n))
    for n in range(30):
        evidence.append(_chunk("precedent_domain_authority", Tier.B, n))
    for n in range(6):
        evidence.append(_chunk("precedent_negative", Tier.B, n))
    return evidence


def test_negative_stream_survives_truncation():
    evidence = _arrival_order()
    # A budget far below the total, so truncation certainly bites.
    dossier = format_precedent_dossier(evidence, limit=20_000)
    assert "precedent_negative" in dossier, "the negative stream was cut entirely"
    for source_id in ("precedent_academic", "precedent_institutional",
                      "precedent_domain_authority"):
        assert source_id in dossier, f"{source_id} was cut entirely"


def test_old_flat_cut_would_have_lost_it():
    """Pins the regression: the previous rule drops the negative stream."""
    flat = _arrival_order()[:60]
    assert not any(e.source_id == "precedent_negative" for e in flat)


def test_silent_stream_does_not_waste_its_share():
    """Three streams present must split the budget three ways, not four."""
    evidence = [e for e in _arrival_order()
                if e.source_id != "precedent_domain_authority"]
    dossier = format_precedent_dossier(evidence, limit=20_000)
    assert "precedent_domain_authority" not in dossier
    assert "precedent_negative" in dossier


def test_order_is_stable_across_arrival_orders():
    """
    Same evidence, different completion order, same dossier. Phase 1 already
    paid for an unstable sort once, when alphabetical source_id order dropped
    O*NET behind cinterfor.
    """
    forward = _arrival_order()
    backward = list(reversed(forward))
    assert format_precedent_dossier(forward, limit=20_000) == \
        format_precedent_dossier(backward, limit=20_000)


def test_empty_input():
    assert format_precedent_dossier([]) == ""


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")

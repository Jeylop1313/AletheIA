"""
Phase 3 — Reasoning layer.

Turns the item base into strategic hypotheses. Not a relation layer: the data is
already related by phases 1 and 2 plus a little iteration. What this adds is
inference, and the discipline that makes inference defensible.

Its premise is an observed finding, not a framework: resource allocation
precedes announcement. Someone is assigned to work on something before it
becomes a declared priority, so the real work is a leading indicator of the real
strategy — and HR is the only function holding that data consolidated. That is
what moves People from a passive position to an active one.

Consequence for the design: this layer reads the raw items, never the aggregate.
A summary keeps what repeats, and the signal lives in what does not.

Grounded in two documented bodies of work rather than invention — analogical
strategic reasoning (Gavetti & Rivkin) for the precedent layer, and
evidence-based management (Barends & Rousseau) for weighing unequal sources.
"""
from .pipeline import Phase3Pipeline
from .reading import Inventory, contrast_history, contrast_standard, contrast_strategy

__all__ = ["Phase3Pipeline", "Inventory", "contrast_standard",
           "contrast_strategy", "contrast_history"]

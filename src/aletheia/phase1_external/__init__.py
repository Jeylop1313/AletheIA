"""
Phase 1 — External data control.

Researches the reference profile of each critical role across the six dimensions,
using occupational dictionaries (tier A) and job boards (tier B). Produces Items
with origin=EXTERNAL.
"""
from .pipeline import Phase1Pipeline

__all__ = ["Phase1Pipeline"]

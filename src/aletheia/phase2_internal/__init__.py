"""
Phase 2 — Internal data control.

Reads the internal form (an extended Rothwell questionnaire) and produces Items
with origin=INTERNAL and a pseudonymous person_id, in the SAME six dimensions
and the SAME schema as phase 1.

Two things distinguish it from phase 1:

  - No extractor agent. The form already asks one item per cell, so atomisation
    is free. What remains is deterministic cleanup of real-world mess.
  - A criticality rating (1-10) per item, which phase 3 uses to weight the gap.
    It maps onto O*NET's Importance scale captured in phase 1.

The grounding rule does not relax for internal data: an item claiming a person
holds a competency must cite the form cell that says so, with a literal quote.
Gates G1-G7 apply unchanged.
"""
from .enrichment import CredentialEnricher
from .form_reader import FormReader, FormSpec, person_key
from .pipeline import Phase2Pipeline

__all__ = ["Phase2Pipeline", "FormReader", "FormSpec", "CredentialEnricher",
           "person_key"]

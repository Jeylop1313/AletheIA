# AletheIA

Occupational architecture built on grounded reasoning agents. Reference role
profiles from official occupational dictionaries, matched against internal
competency data, to support career paths, development plans and workforce strategy.

Prose in the repo is English. Prompt bodies and workbook labels stay Spanish,
because the deliverable is Spanish.

## Phases

| Phase | Folder | Status | Produces |
|---|---|---|---|
| 1 · External data control | `phase1_external/` | **implemented** | `Item(origin=EXTERNAL)` |
| 2 · Internal data control | `phase2_internal/` | stub | `Item(origin=INTERNAL)` |
| 3 · Linking | `phase3_linking/` | stub | gap map |
| 4 · Reasoning layer | `phase4_reasoning/` | stub | plans and recommendations |

`core/` holds what all four share: the `Item` schema, the store, the LLM client,
the six-dimension taxonomy and the quality gates. Phase 2 reuses the gates
unchanged — only the tier weights differ.

## Setup

```bash
pip install -e ".[verifiers]"
cp .env.example .env          # fill in the keys
set -a && source .env && set +a
```

## Run

```bash
# once, after downloading https://www.onetcenter.org/database.html
python -m aletheia.cli ingest-onet data/onet_raw --version "O*NET 30.3"

# review the plan before spending a single search
python -m aletheia.cli phase1 --plan-only --roles ai_ml_research_scientist

# one role, then all ten
python -m aletheia.cli phase1 --roles ai_ml_research_scientist -v
python -m aletheia.cli phase1
```

## Quality gates

| Gate | Blocks |
|---|---|
| G1 grounding | items with no `evidence_id` |
| G2 real source | `evidence_id` absent from the store |
| G3 literal quote | "paraphrased" quotes the model invented |
| G4 entailment | quote exists but does not support the claim |
| G5 consensus | confidence = tier × sources × recency × grounding |
| G6 dedup | the same competency restated differently |
| G7 abstention | unsupported dimension → "No se encontraron datos especificos" |

`python tests/test_quality_gates.py` runs them against synthetic data containing
deliberate traps (fabricated id, paraphrased quote, tier-B-only item). Expected
rejection rate on that fixture: 66.7%. A high rejection rate is the system
working; 0% would be the alarming number.

Architecture notes: `docs/00_ARCHITECTURE_PHASE1.md`.

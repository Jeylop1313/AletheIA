# AletheIA

Occupational architecture with evidence-grounded agents.

The premise is an observed finding, not a framework: **resource allocation
precedes announcement.** Someone is assigned to work on something before it
becomes a declared priority — so the aggregate of the work people actually
describe doing is a leading indicator of the real strategy, and HR is the only
function holding that data consolidated.

The system reads that data, contrasts it against occupational standards, and
produces strategic hypotheses that can be checked. Every claim it makes is
traceable to a row in a database, or it does not get written.

---

## The problem this is built around

An LLM asked to "research a role and cite your sources" will satisfy that
instruction by writing a domain name at the end of a paragraph, whether or not
it read the page. Every design decision here follows from taking that failure
seriously.

Three things fall out of it:

**Agents do not search.** They receive a pre-collected evidence dossier where
every chunk carries an `evidence_id`, and they may only assert what they can
cite with one. "Don't make things up" stops being a plea and becomes checkable
downstream.

**Quality gates run on the output, not on trust.** Seven of them (`core/quality.py`),
shared across all phases: anchoring, real URL, literal quotation, cascaded
entailment, consensus, deduplication, abstention. An item that fails is
rejected, and the rejection is counted. Last clean phase-1 run: 135 raw items,
111 verified, 17.8% rejection, and `G3_quote_not_literal` at zero.

**Abstention is a valid answer.** A dimension with no supporting evidence is
reported as empty rather than filled in. That is why the failures in this
project have all been silent ones — the system reports something false with
perfect composure instead of raising — and why so much of the work has gone into
making absence representable. "There was none", "it could not be evaluated" and
"we did not look" are three different states, and collapsing them is the bug
that keeps coming back one level down.

---

## Architecture

```
PHASE 1 — external          O*NET 30.3 (local SQLite) · ESCO · job boards
  planner → parallel collectors → per-dimension sub-agents (isolated context)
  → supervisor loop → writer → extractor → quality gates → store

PHASE 2 — internal          extended Rothwell form
  PII stripped at the door · pseudonymous person_id · criticality 1-10
  credentials optionally enriched into inferred skills, kept distinguishable
  from declared ones

PHASE 3 — reasoning
  layer 1 (no model): inventory + three contrasts — occupational standard,
                      declared strategy (optional), previous run (optional)
  hypothesiser → precedent search → structural mapping → refuter
  → board report + HR report → citation verifier

PHASE 4 — delivery          not implemented
```

Two nodes are worth singling out.

**The structural mapper** decides whether a precedent is analogous by causal
mechanism or merely by vocabulary. The similarity criterion is written *before*
searching, never after — analogies built on surface similarity are the
documented failure mode of this kind of reasoning, and writing the criterion
afterwards means justifying what you already found. Grounded in Gavetti &
Rivkin (HBR 2005).

**The refuter** is a separate agent that never sees the argument that produced
the hypothesis. Seeing the reasoning would mean inheriting it, and evaluating
the coherence of an argument instead of the solidity of a finding.

---

## What is measured, not assumed

The interesting numbers in this repo came from experiments, and the scripts that
produced them are in `scripts/`.

**Effective context length.** The precedent extractor was returning zero from a
295,000-character dossier. Same material, four batch sizes:

| chars per call | precedents extracted |
|---------------:|---------------------:|
| 87,736         | 1                    |
| 46,035         | 0                    |
| 23,261         | 12                   |
| 11,810         | 13                   |

There is a cliff around 23k characters — a fraction of the model's advertised
window. Batches are now filled by character budget, not by item count, because
item count silently assumes something about piece size that turned out to be
false. (`scripts/calibrar_tanda.py`)

**Threshold calibration.** The bilingual matcher's threshold is not a guess: it
is set by running your own concepts against the reference set and checking that
the two groups separate. If they overlap, no threshold separates them and the
approach needs rethinking rather than tuning — the script says so.
(`scripts/verificar_bilingue.py`)

**Source selection.** Web search returns topical matches; academic search
returns mechanism matches. Searching for precedents on "AI security veto
authority" returned a list of US federal agencies from an executive order —
perfect topic match, no mechanism match. The same query against OpenAlex
returned anaesthesiology safety reviews and outbreak after-action reports:
different sector, same causal mechanism, which is exactly what the similarity
criterion asks for. (`scripts/medir_openalex.py`)

---

## Running it

Python 3.11+. Credentials go in `.env` (see `core/config.py`); an
OpenAI-compatible endpoint is expected.

```bash
pip install -e .

# once: load the downloadable O*NET database into SQLite
python -m aletheia.cli ingest-onet data/onet_raw --version "O*NET 30.3"

# see the research plan before spending a single search
python -m aletheia.cli phase1 --plan-only --roles ai_ml_research_scientist
python -m aletheia.cli phase1 --roles ai_ml_research_scientist

# internal data (a synthetic form can be generated first)
python -m aletheia.cli phase2 --synthetic --run

# reasoning layer; --read-only runs layer 1 with no model calls and no cost
python -m aletheia.cli phase3 --read-only
python -m aletheia.cli phase3 --context "sector, size, maturity stage"
```

Tests run with no network and no model:

```bash
python tests/test_citations.py
python tests/test_precedent_dossier.py
```

Optionality is a property of the architecture, not a flag. Each contrast
degrades on its own: without an OKR document the board report drops from "can we
execute what we said" to "where we stand against the market" — still useful, a
different conversation.

---

## Honest limits

- **Phase 4 does not exist.** Delivery and follow-up are designed, not built.
- **Only synthetic internal data so far.** 15 responses across 5 roles. The
  instrument correctly reports that this is too thin to support organisational
  conclusions, which is the right behaviour and also means the reports are
  currently thin.
- **The precedent layer yields little.** Roughly one solid precedent per
  30 abstracts. Case studies with outcomes arrive as full documents, and the
  section-aware chunking that would recover them is not built.
- **Citation verification is structural, not semantic.** It checks that a cited
  `item_id` exists and that its origin matches what the sentence claims. It does
  not check that the item supports the sentence — that needs entailment
  judgement and is stated as a known limit inside the generated annex rather
  than quietly implied.
- **No failed cases retrieved, ever.** Across every measurement, with queries
  written specifically to find them. Survivorship bias survived two source
  changes and is unresolved.

---

## Grounding

- Gavetti & Rivkin, *How Strategists Really Think* (HBR, 2005) — analogical
  strategic reasoning and its surface-similarity failure mode.
- Barends & Rousseau, *Evidence-Based Management* — weighing unequal sources.
- O\*NET 30.3, ESCO, Cinterfor, SENA — occupational reference data.

Code and comments in English; prompt bodies and workbook labels in Spanish,
because the deliverables are Spanish.

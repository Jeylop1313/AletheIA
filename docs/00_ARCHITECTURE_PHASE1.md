# AletheIA — Phase 1: External Data Control
## Research architecture (Deep Research applied to occupational taxonomies)

---

## 1. What Google Deep Research actually does (and why it matters)

Research done before design. Findings that genuinely changed our code:

| Finding | Source | Implication for AletheIA |
|---|---|---|
| The agent **plans sub-questions** before searching, runs targeted searches, reads the sources and synthesises — all inside one agentic flow | Gemini API docs | We need an explicit `Planner`, not a "search and summarise" |
| A typical query consumes **~80 searches** (Deep Research) or **~160** (Deep Research Max), with 250k–900k input tokens | Gemini API docs | 10 roles × 6 dimensions is a real budget of ~1,500–3,000 searches. Cache aggressively |
| **Iterative planning**: at each step the model grounds itself in what it has gathered, identifies what is missing and decides whether to continue | Gemini blog | Reflection loop with per-dimension gap detection |
| **Async task manager** with shared planner↔executor state, so a failure does not restart the task | Gemini blog | State persisted in SQLite; resumable per `(role, dimension)` |
| **Collaborative planning**: the user approves or edits the plan before execution | Gemini API | `--plan-only` mode, so the plan is validated before spending tokens |
| Recommended pattern: Deep Research for the report, **a lightweight model for downstream extraction** | MindStudio / Google | Agent 1 = expensive reasoner; Agent 2 (extractor) = cheap model |
| Open Deep Research (LangChain, MIT): **supervisor + parallel sub-researchers with isolated context**, each compressing findings before returning them | LangChain blog / repo | One sub-agent per dimension, isolated context, compression before return |
| The supervisor uses a `think_tool` (reflection) to decide whether to delegate more or move to synthesis | Open Deep Research | `Supervisor.assess()` returns an explicit CONTINUE / SUFFICIENT decision |

### What makes AletheIA different

Deep Research is **open domain**: it does not know what it will search for. AletheIA is
**closed domain**: we know in advance there are 10 roles × 6 dimensions = 60 cells, and we
know which sources are authoritative. That buys us something Google cannot do:

> **The plan is not inferred, it is declared.** And Tier A sources are not scraped — they
> come from structured connectors: a local snapshot of the O\*NET database and the ESCO API.

This yields better grounding than a generic Deep Research in this specific domain.

**Design note on O\*NET.** The original design used the O\*NET Web Services API. It was
replaced by a local snapshot of the downloadable database (`sources/onet_db.py`) for four
reasons: the API does not permit personal use, the database is CC-BY and permits commercial
use; a versioned snapshot makes results reproducible ("O\*NET 30.3" is auditable, "the API
at some point in August" is not); 60 cells against local tables take seconds instead of
~180 HTTP calls; and the database ships tables the API does not expose, preserving the
`Importance` and `Level` scales per descriptor. The API connector remains available as a
fallback in `sources/web.py`.

---

## 2. Anti-hallucination: the state of the art we apply

The 2026 production pattern for verification is a **cost-increasing cascade**: cheap
heuristic → NLI classifier → LLM judge only in the grey band. And verification must operate
at the level of the **atomic claim**, not the whole response.

We apply seven gates (see `core/quality.py`):

| # | Gate | What it blocks |
|---|---|---|
| G1 | **Grounding** — every item carries an `evidence_id` plus a literal `quote` | Claims invented from the model's parametric memory |
| G2 | **Verified source** — the `evidence_id` must exist in the `EvidenceStore` (it was really retrieved) | Fabricated citations to non-existent sources (the classic failure) |
| G3 | **Literal verification** — the `quote` must appear in the chunk (exact or fuzzy ≥ 0.88) | "Paraphrased" quotes the model made up |
| G4 | **Cascaded entailment** — lexical overlap → multilingual NLI → LLM judge | The quote exists but does not support the claim |
| G5 | **Multi-source consensus** — `confidence = f(tier, independent sources, recency, grounding)` | A trend from a single job ad presented as a standard |
| G6 | **Semantic deduplication** — cosine ≥ 0.90 merges items | The same competency restated with different wording |
| G7 | **Abstention rule** — a dimension below threshold → `"No se encontraron datos especificos"` | Filler where there is no data |

Hard rule: **the report writer never sees its parametric memory, only the `EvidenceStore`.**
`temperature=0` throughout the chain.

These gates live in `core/`, not in `phase1_external/`, because phase 2 reuses them unchanged
with `origin=INTERNAL`. Only the tier weights differ — an internal assessment is authoritative
about the person, not about the occupation.

---

## 3. Execution graph

```
                    ┌──────────────────────────────────────────┐
                    │  ROLE (1 of 10)                          │
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
   [optional        │  PLANNER                                 │
    human           │  role → aliases, SOC/ESCO codes,         │
    approval]  ◄────┤  queries per (dimension × source)        │
    --plan-only     └──────────────────┬───────────────────────┘
                                       ▼
        ┌──────────────┬──────────────┬┴─────────────┬──────────────┬──────────────┐
        ▼              ▼              ▼              ▼              ▼              ▼
   ┌─────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐
   │ CREDEN- │   │ BEHAVIO- │   │ SKILLS + │   │   JOB    │   │ RESPONSI-│   │   WORK   │  6 sub-agents
   │ TIALS   │   │ RAL      │   │ KNOWLEDGE│   │FUNCTIONS │   │ BILITIES │   │EXPERIENCE│  in parallel
   └────┬────┘   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────┬─────┘  isolated context
        └──────────────┴──────────────┴──────────────┴──────────────┴──────────────┘
                                       │  Tier A: O*NET local DB, ESCO API, OcupaCol, SENA, Cinterfor
                                       │  Tier B: LinkedIn, Indeed, Computrabajo, OCC, elempleo
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │  EVIDENCE STORE (SQLite)                 │
                    │  url · sha256 · tier · date · chunks     │
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │  SUPERVISOR (reflection)                 │──┐ gaps → re-plan
                    │  is coverage sufficient per dimension?   │◄─┘ (max N iterations)
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │  AGENT 1 · REPORTER                      │  uses the user's PROMPT
                    │  .md report, 6 sections + citations      │  (reasoner model)
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │  AGENT 2 · EXTRACTOR                     │  (lightweight model)
                    │  report → atomic items + evidence_id     │
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │  QUALITY GATES  G1…G7                    │
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │  JobBank.xlsx  +  aletheia.db            │
                    │  "JobBank" sheet (view) · "Items" (DB)   │
                    └──────────────────────────────────────────┘
```

Extraction runs **section by section**, not over the whole report at once: small batches
hallucinate less, and it keeps a failure in one dimension from losing the other five.

---

## 4. Data contract towards phases 2–4

The `JobBank` sheet mirrors the original layout (`Cargo` plus `Interno`/`Externo` per
dimension) and exists for presentation. The **real table** is `Items`, normalised:

```
item_id · role_id · dimension_id · origin(internal|external) · subtype ·
canonical_text · definition · level · numeric_value · unit ·
citations[evidence_id, url, source_id, tier, quote, literal_ratio, entailment] ·
independent_sources · top_tier · confidence · state · extracted_at
```

Phase 2 writes to the same table with `origin='internal'` (internal assessments and CVs).
Phase 3 matches incumbent↔successor over embedded `canonical_text`. Phase 4 reasons over the
gaps. That is why the atomic row — not the text block — is the unit: matching
"Comunicacion efectiva" against "Comunica resultados a audiencias no tecnicas" is a semantic
similarity problem over short statements, and it is not solvable over paragraphs.

**On the requested merge:** `Competencias Tecnicas` and `Conocimientos` are merged into a
single dimension, `technical_skills_knowledge`. The `subtype` field (`skill` | `knowledge`)
is preserved per item, so the two can be separated later without re-running any research.

**Dimension identifiers** are English in code, with Spanish labels for the workbook:

| `dimension_id` | Workbook label |
|---|---|
| `academic_credentials` | Titulos Academicos |
| `behavioral_competencies` | Competencias Conductuales |
| `technical_skills_knowledge` | Competencias Tecnicas y Conocimientos |
| `job_functions` | Funciones |
| `responsibilities` | Responsabilidades |
| `work_experience` | Experiencia Laboral |

---

## 5. Where the code lives

| Concern | Module |
|---|---|
| The six dimensions | `core/taxonomy.py` |
| Data contract | `core/schemas.py` |
| Persistence and audit trail | `core/store.py` |
| LLM clients (reasoner / extractor) | `core/llm.py` |
| Quality gates G1–G7 | `core/quality.py` |
| O\*NET local snapshot | `sources/onet_db.py` |
| ESCO, job boards, O\*NET API fallback | `sources/web.py` |
| Prompts (Spanish bodies, English names) | `phase1_external/prompts.py` |
| Planner, Collector, Researcher, Supervisor, Reporter, Extractor | `phase1_external/agents.py` |
| Orchestration and resumability | `phase1_external/pipeline.py` |
| Workbook export | `export/jobbank_excel.py` |

The prompt bodies stay in Spanish deliberately: the report and the workbook are Spanish
deliverables, and changing the prompt language would change the language of the output.

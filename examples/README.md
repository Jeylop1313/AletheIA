# Example outputs

Three files from a single complete phase-3 run, against **synthetic internal
data**: 15 responses across 5 AI roles. Organisation names are replaced with a
generic marker; no real person's data is here, and none could be — phase 2
replaces respondent identifiers with a pseudonymous `person_id` before anything
reaches the store.

| File | What it shows |
|---|---|
| `informe_junta_ejemplo.md` | Board report. Answers one question: can we execute what we said? |
| `informe_gestion_humana_ejemplo.md` | HR committee report. Answers a different one: who, and how? |
| `informe_gestion_humana_trazabilidad_ejemplo.md` | The traceability annex generated alongside it |

## What to look at

**The two reports are separate on purpose.** Merging them ruins both: a board is
bored by individual detail, and an HR committee is left without the operational
material. Same engine, same database, two outputs.

**Read the annex first if you only read one.** It reports 69 anchored claims, 0
removed, 101 items cited — and then states plainly what the check does *not*
establish. Structural verification proves the cited item exists and that its
origin matches what the sentence claims. It does not prove the item supports the
sentence; that needs entailment judgement and is not implemented. Saying so is
the point.

That check exists because of a specific failure. An earlier run produced a
selection-criteria section asserting external occupational backing for ten
behavioural competencies. Three existed. The other seven were invented, one run
carrying the word *"inferido"*, which reads as authorised rather than as
fabricated. Nobody could tell by reading. Now a claim citing an id that does not
exist is removed before delivery, and the removal is listed in the annex.

**The board report has no findings, and that is the correct output.** Five
hypotheses, none survived refutation. With 15 responses across 5 roles, the
honest answer is that the data cannot support organisational conclusions — so
the report says that, once, as a property of the sample rather than five times
as five separate conclusions. It also declares which analysis layers ran and
which did not, because "we searched and found nothing" and "we did not search"
are different statements and a reader cannot otherwise tell them apart.

## Reproducing

```bash
python -m aletheia.cli phase2 --synthetic --run
python -m aletheia.cli phase3 --context "sector, size, maturity stage"
```

Reports land in `out/`, which is not versioned.

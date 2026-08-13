"""
Delete precedent evidence before a clean run.

    py scripts/limpiar_precedentes.py --ver      # inventory, deletes nothing
    py scripts/limpiar_precedentes.py            # asks, then deletes

Phase 1 already taught this lesson: evidence accumulates between runs, so the
same configuration gives different results depending on how many times it has
been run. The precedent layer has the same problem plus one of its own.

Evidence is stored under `hyp:<hypothesis_id>`, and the id is a hash of the
hypothesis statement. Two consequences:

  Same statement, second run  -> same id, and today's evidence is added to
                                 yesterday's under the same key.
  Statement reworded slightly -> different id, and yesterday's evidence stays
                                 in the database attached to a hypothesis that
                                 no longer exists. Nothing points at it and
                                 nothing reports it.

The second one is why this script lists orphans separately: they are invisible
in every other view.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

DB = "out/aletheia.db"
FINDINGS = "out/phase3_findings.json"
SOLO_VER = "--ver" in sys.argv


def current_hypothesis_ids() -> set[str]:
    """Ids present in the last run's findings file, if it exists."""
    path = Path(FINDINGS)
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    ids = {h.get("hypothesis_id") for h in data.get("survived", [])}
    for group in ("discarded", "not_evaluated"):
        for pair in data.get(group, []):
            if pair and isinstance(pair, list) and pair[0]:
                ids.add(pair[0].get("hypothesis_id"))
    return {i for i in ids if i}


connection = sqlite3.connect(DB)
connection.row_factory = sqlite3.Row

rows = connection.execute(
    "SELECT role_id, COUNT(*) AS n FROM evidence "
    "WHERE role_id LIKE 'hyp:%' GROUP BY role_id ORDER BY n DESC").fetchall()

if not rows:
    print("No hay evidencia de precedentes en la base. Nada que limpiar.")
    connection.close()
    sys.exit(0)

known = current_hypothesis_ids()
total = sum(row["n"] for row in rows)
print(f"Evidencia de precedentes: {total} fragmentos en {len(rows)} hipotesis\n")

orphans = []
for row in rows:
    hypothesis_id = row["role_id"].split(":", 1)[1]
    if known and hypothesis_id not in known:
        orphans.append(row["role_id"])
        mark = "  <-- huerfana: no esta en la ultima corrida"
    else:
        mark = ""
    print(f"  {row['role_id']:<24} {row['n']:>5} fragmentos{mark}")

if orphans:
    print(f"\n{len(orphans)} hipotesis huerfanas. Su evidencia quedo de una "
          f"corrida\nanterior con un enunciado distinto: nada la referencia y "
          f"nada la reporta.")

if SOLO_VER:
    print("\n--ver: no se borro nada.")
    connection.close()
    sys.exit(0)

print(f"\nSe van a BORRAR los {total} fragmentos de precedentes.")
print("La evidencia de fases 1 y 2 no se toca.")
if input("Escribe 'si' para continuar: ").strip().lower() != "si":
    print("Cancelado.")
    connection.close()
    sys.exit(0)

deleted = connection.execute(
    "DELETE FROM evidence WHERE role_id LIKE 'hyp:%'").rowcount
connection.commit()
connection.execute("VACUUM")
connection.close()
print(f"\nBorrados {deleted} fragmentos.")
print("Los informes y phase3_findings.json NO se tocaron: copialos a mano si "
      "quieres conservarlos antes de la proxima corrida.")

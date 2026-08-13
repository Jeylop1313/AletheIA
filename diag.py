import sqlite3, re
c = sqlite3.connect("out/aletheia.db")

print("=== AUDITORIA DE EXTRACCION ===")
for r in c.execute("SELECT stage, substr(detail,1,220) FROM audit WHERE stage LIKE 'extraction%' ORDER BY id DESC LIMIT 20"):
    print(r[0], "|", r[1])

md = c.execute("SELECT markdown FROM reports").fetchone()[0]
print()
print("=== INFORME ===")
print("largo:", len(md), "| marcas ev_:", len(re.findall(r"ev_[0-9a-f]{16}", md)))
print("dice 'no se encontraron':", md.lower().count("no se encontraron"))
print()
print(md[:1200])

import sqlite3, re
c = sqlite3.connect("out/aletheia.db")

print("=== lotes de work_experience ===")
for r in c.execute("SELECT stage, substr(detail,1,180) FROM audit WHERE stage LIKE 'extraction:work_experience%' ORDER BY id DESC"):
    print(r[0], "|", r[1])

md = c.execute("SELECT markdown FROM reports").fetchone()[0]
i = md.find("6. Experiencia")
print()
print("=== seccion del informe ===")
print(md[i:i+1500] if i > 0 else "NO SE ENCONTRO LA SECCION")

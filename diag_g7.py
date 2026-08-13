import sqlite3, json
c = sqlite3.connect("out/aletheia.db")
print("=== rechazos registrados ===")
r = c.execute("SELECT detail FROM audit WHERE stage='quality_control' ORDER BY id DESC LIMIT 1").fetchone()
print(r[0][:1500] if r else "sin registro")

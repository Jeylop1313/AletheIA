import sqlite3
c = sqlite3.connect("out/aletheia.db")
n = c.execute("DELETE FROM evidence WHERE role_id='ai_ml_research_scientist' AND origin='external'").rowcount
c.execute("DELETE FROM items WHERE role_id='ai_ml_research_scientist' AND origin='external'")
c.commit()
print("borrados", n, "fragmentos externos")

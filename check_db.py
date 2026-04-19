import sqlite3, os
db = os.path.join(os.path.dirname(__file__), 'backend', 'pings.db')
conn = sqlite3.connect(db)
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print("Tables:", tables)
for t in tables:
    c.execute(f"SELECT COUNT(*) FROM {t}")
    print(f"  {t}: {c.fetchone()[0]} rows")
    c.execute(f"SELECT * FROM {t} ORDER BY rowid DESC LIMIT 3")
    for row in c.fetchall():
        print("   ", row)
conn.close()

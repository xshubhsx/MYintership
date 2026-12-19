import sqlite3, os, json
DB = os.path.join(os.path.dirname(__file__), 'stockflow.db')
conn = sqlite3.connect(DB)
rows = conn.execute("PRAGMA table_info(billing_history)").fetchall()
print('PRAGMA_billing_history:', json.dumps(rows))
conn.close()
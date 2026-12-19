import sqlite3, os, importlib.util

BASE = os.path.dirname(__file__)
DB = os.path.join(BASE, 'stockflow.db')
DB_PY = os.path.join(BASE, 'database.py')

print('DB_PATH:', DB)

spec = importlib.util.spec_from_file_location('database', DB_PY)
database = importlib.util.module_from_spec(spec)
spec.loader.exec_module(database)

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
conn.execute('PRAGMA foreign_keys = ON')
try:
    database.migrate_add_user_columns(conn)
    print('Migration function executed')
finally:
    conn.close()
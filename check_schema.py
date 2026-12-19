import sqlite3
conn = sqlite3.connect('stockflow.db')
cursor = conn.execute("PRAGMA table_info(products)")
print('Products table columns:')
for row in cursor.fetchall():
    print(f'  {row[1]} ({row[2]})')
print('\nAll tables:')
cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
for row in cursor.fetchall():
    print(f'  {row[0]}')
conn.close()

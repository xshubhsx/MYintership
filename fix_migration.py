import sqlite3
from contextlib import contextmanager

DB_PATH = 'stockflow.db'

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

# Connect and fix the migration manually
conn = get_conn()

try:
    # Check what's in products_new
    cursor = conn.execute("PRAGMA table_info(products_new)")
    print("products_new columns:")
    for row in cursor.fetchall():
        print(f"  {row[1]}")
    
    # Rename products to products_old
    try:
        conn.execute("ALTER TABLE products RENAME TO products_old")
        print("\nRenamed products -> products_old")
    except Exception as e:
        print(f"Could not rename products: {e}")
    
    # Rename products_new to products
    try:
        conn.execute("ALTER TABLE products_new RENAME TO products")
        print("Renamed products_new -> products")
    except Exception as e:
        print(f"Could not rename products_new: {e}")
    
    # Drop the old table
    try:
        conn.execute("DROP TABLE products_old")
        print("Dropped products_old")
    except Exception as e:
        print(f"Could not drop products_old: {e}")
    
    conn.commit()
    
    # Verify
    cursor = conn.execute("PRAGMA table_info(products)")
    print("\nFinal products table columns:")
    for row in cursor.fetchall():
        print(f"  {row[1]}")
        
finally:
    conn.close()

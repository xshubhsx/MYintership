import sqlite3

DB_PATH = 'stockflow.db'

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA foreign_keys = ON")

try:
    # Check if billing_history_items_new exists
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='billing_history_items_new'")
    has_new = cursor.fetchone() is not None
    
    if has_new:
        print("billing_history_items_new exists, performing migration...")
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE billing_history_items")
        conn.execute("ALTER TABLE billing_history_items_new RENAME TO billing_history_items")
        conn.execute("PRAGMA foreign_keys = ON")
        print("Migration complete")
    else:
        print("No billing_history_items_new table found, creating migration...")
        # Get current structure
        cursor = conn.execute("SELECT sql FROM sqlite_master WHERE name='billing_history_items'")
        old_schema = cursor.fetchone()[0]
        print(f"Old schema: {old_schema}")
        
        # Create new table with user_id
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("""
            CREATE TABLE billing_history_items_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bill_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL DEFAULT 1,
                product_id INTEGER,
                product_name TEXT NOT NULL,
                quantity REAL NOT NULL,
                unit_price REAL NOT NULL,
                total_price REAL NOT NULL,
                FOREIGN KEY (bill_id) REFERENCES billing_history(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
            )
        """)
        
        # Copy data - get user_id from billing_history
        conn.execute("""
            INSERT INTO billing_history_items_new (id, bill_id, user_id, product_id, product_name, quantity, unit_price, total_price)
            SELECT 
                bhi.id, bhi.bill_id, bh.user_id, bhi.product_id, bhi.product_name, 
                bhi.quantity, bhi.unit_price, bhi.total_price
            FROM billing_history_items bhi
            JOIN billing_history bh ON bhi.bill_id = bh.id
        """)
        
        # Drop old and rename
        conn.execute("DROP TABLE billing_history_items")
        conn.execute("ALTER TABLE billing_history_items_new RENAME TO billing_history_items")
        conn.execute("PRAGMA foreign_keys = ON")
        print("Migration complete")
    
    conn.commit()
    
    # Verify
    cursor = conn.execute("PRAGMA table_info(billing_history_items)")
    cols = [row[1] for row in cursor.fetchall()]
    print(f"Final billing_history_items columns: {cols}")
    
finally:
    conn.close()

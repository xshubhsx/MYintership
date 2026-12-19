import sqlite3

DB_PATH = 'stockflow.db'

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA foreign_keys = ON")

try:
    # Fix billing_history if needed
    cursor = conn.execute("PRAGMA table_info(billing_history)")
    cols = {row[1] for row in cursor.fetchall()}
    print("billing_history columns:", cols)
    
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'billing_history%'")
    tables = [row[0] for row in cursor.fetchall()]
    print("billing_history tables:", tables)
    
    if 'billing_history_new' in tables:
        # Disable foreign keys temporarily
        conn.execute("PRAGMA foreign_keys = OFF")
        
        # Drop billing_history if it exists (without user_id)
        if 'user_id' not in cols:
            try:
                conn.execute("DROP TABLE billing_history")
                print("Dropped old billing_history")
            except Exception as e:
                print(f"Could not drop billing_history: {e}")
        
        # Rename billing_history_new
        try:
            conn.execute("ALTER TABLE billing_history_new RENAME TO billing_history")
            print("Renamed billing_history_new -> billing_history")
        except Exception as e:
            print(f"Could not rename billing_history_new: {e}")
        
        conn.execute("PRAGMA foreign_keys = ON")
    
    # Fix billing_history_items if needed
    cursor = conn.execute("PRAGMA table_info(billing_history_items)")
    cols = {row[1] for row in cursor.fetchall()}
    print("billing_history_items columns:", cols)
    
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'billing_history_items%'")
    tables = [row[0] for row in cursor.fetchall()]
    print("billing_history_items tables:", tables)
    
    if 'billing_history_items_new' in tables:
        conn.execute("PRAGMA foreign_keys = OFF")
        
        if 'user_id' not in cols:
            try:
                conn.execute("DROP TABLE billing_history_items")
                print("Dropped old billing_history_items")
            except Exception as e:
                print(f"Could not drop billing_history_items: {e}")
        
        try:
            conn.execute("ALTER TABLE billing_history_items_new RENAME TO billing_history_items")
            print("Renamed billing_history_items_new -> billing_history_items")
        except Exception as e:
            print(f"Could not rename billing_history_items_new: {e}")
        
        conn.execute("PRAGMA foreign_keys = ON")
    
    conn.commit()
    
    # Final verification
    for table in ['products', 'billing_history', 'billing_history_items']:
        cursor = conn.execute(f"PRAGMA table_info({table})")
        cols = [row[1] for row in cursor.fetchall()]
        print(f"\n{table} columns: {cols}")
        
finally:
    conn.close()

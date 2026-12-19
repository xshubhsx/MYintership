import sqlite3, os, uuid, datetime
DB = os.path.join(os.path.dirname(__file__), 'stockflow.db')
print('DB:', DB)
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
# pick a user or create one
user = cur.execute('SELECT id FROM users LIMIT 1').fetchone()
if not user:
    cur.execute("INSERT INTO users (username, password_hash, shop_name, shop_address, created_at, updated_at) VALUES (?,?,?,?,datetime('now'),datetime('now'))", ('sim_user','x','Shop','Addr'))
    user_id = cur.lastrowid
else:
    user_id = user['id']
print('user_id:', user_id)
# create a product
cur.execute("INSERT INTO products (user_id, product_name, category, supplier, quantity, unit_price, total_price, stock_status, entry_date, last_updated) VALUES (?,?,?,?,?,?,?,?,datetime('now'),datetime('now'))", (user_id, 'SimProduct', 'Test', 'Supplier', 10, 5.0, 50.0, 'In Stock'))
product_id = cur.lastrowid
print('product_id:', product_id)
# simulate bill
subtotal = 2 * 5.0
discount = 0.0
final_amount = subtotal - discount
now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
bill_number = 'SIM-'+uuid.uuid4().hex[:8]
cur.execute('INSERT INTO billing_history (user_id, bill_number, bill_date, total_amount, discount, final_amount, created_at) VALUES (?,?,?,?,?,?,?)', (user_id, bill_number, datetime.date.today().isoformat(), subtotal, discount, final_amount, now))
bill_id = cur.lastrowid
cur.execute('INSERT INTO billing_history_items (bill_id, user_id, product_id, product_name, quantity, unit_price, total_price, created_at) VALUES (?,?,?,?,?,?,?,?)', (bill_id, user_id, product_id, 'SimProduct', 2, 5.0, subtotal, now))
# update product qty
cur.execute('UPDATE products SET quantity = quantity - ?, total_price = quantity * unit_price, stock_status = ?, last_updated = ? WHERE id = ?', (2, 'In Stock', now, product_id))
conn.commit()
print('Inserted bill_id:', bill_id)
# fetch and print bill and items
bill = cur.execute('SELECT * FROM billing_history WHERE id=?', (bill_id,)).fetchone()
items = cur.execute('SELECT * FROM billing_history_items WHERE bill_id=?', (bill_id,)).fetchall()
print('BILL:', dict(bill))
print('ITEMS:', [dict(i) for i in items])
conn.close()
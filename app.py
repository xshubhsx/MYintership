import os
import random
import string
import math
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

from flask import Flask, jsonify, request, send_from_directory, session

try:
    from database import (
        get_db, init_db, now_iso, today_str, stock_status_for,
        create_user, get_user_by_username, get_user_by_id, check_password,
    )
    from ai_assistant import answer_question
except ImportError:
    from .database import (
        get_db, init_db, now_iso, today_str, stock_status_for,
        create_user, get_user_by_username, get_user_by_id, check_password,
    )
    from .ai_assistant import answer_question

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-secret-key-change-in-production")
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
AI_REQUESTS = defaultdict(deque)
AI_REQUESTS_LOCK = threading.Lock()


# ---- manual CORS (no flask-cors dependency needed) ----
@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,DELETE,OPTIONS"
    return resp


def err(message, status=400):
    return jsonify({"error": message}), status


def get_current_user():
    """Get the current authenticated user from session. Returns user dict or None."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    return get_user_by_id(user_id)


def require_auth(f):
    """Decorator to require authentication on an endpoint."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return err("Not authenticated", 401)
        return f(*args, **kwargs)
    return decorated


# ============================================================
# Authentication Routes
# ============================================================
@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    password_confirm = data.get("password_confirm") or ""
    shop_name = (data.get("shop_name") or "").strip()
    shop_address = (data.get("shop_address") or "").strip()
    
    if not username:
        return err("Username is required.")
    if not password:
        return err("Password is required.")
    if password != password_confirm:
        return err("Passwords do not match.")
    if not shop_name:
        return err("Shop name is required.")
    if not shop_address:
        return err("Shop address is required.")
    
    try:
        user = create_user(username, password, shop_name, shop_address)
        return jsonify({
            "message": "Account Created Successfully",
            "user": user
        }), 201
    except ValueError as e:
        return err(str(e), 400)


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    
    if not username or not password:
        return err("Username and password are required.")
    
    user = get_user_by_username(username)
    if not user or not check_password(password, user["password_hash"]):
        return err("Invalid username or password.", 401)
    
    # Set session
    session.permanent = True
    session["user_id"] = user["id"]
    
    return jsonify({
        "message": "Login successful",
        "user": {
            "id": user["id"],
            "username": user["username"],
            "shop_name": user["shop_name"],
            "shop_address": user["shop_address"],
        }
    })


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Logged out successfully"})


@app.route("/api/auth/check", methods=["GET"])
def check_auth():
    user = get_current_user()
    if user:
        return jsonify({
            "authenticated": True,
            "user": {
                "id": user["id"],
                "username": user["username"],
                "shop_name": user["shop_name"],
                "shop_address": user["shop_address"],
            }
        })
    return jsonify({"authenticated": False})


@app.route("/api/user/profile", methods=["GET"])
@require_auth
def user_profile():
    user = get_current_user()
    return jsonify({
        "id": user["id"],
        "username": user["username"],
        "shop_name": user["shop_name"],
        "shop_address": user["shop_address"],
        "created_at": user["created_at"],
    })


def row_to_product(r):
    return {
        "id": r["id"],
        "product_name": r["product_name"],
        "category": r["category"],
        "supplier": r["supplier"],
        "quantity": r["quantity"],
        "unit_price": r["unit_price"],
        "total_price": r["total_price"],
        "stock_status": r["stock_status"],
        "entry_date": r["entry_date"],
        "last_updated": r["last_updated"],
    }


# ============================================================
# Static frontend
# ============================================================
@app.route("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


# ============================================================
# Dashboard
# ============================================================
@app.route("/api/dashboard")
@require_auth
def dashboard():
    user = get_current_user()
    with get_db() as conn:
        products = conn.execute(
            "SELECT * FROM products WHERE user_id = ?", (user["id"],)
        ).fetchall()
        total_items = len(products)
        total_inventory_value = sum(p["total_price"] for p in products)
        low_stock = sum(1 for p in products if p["stock_status"] in ("Low Stock", "Out of Stock"))
        total_bills = conn.execute(
            "SELECT COUNT(*) c FROM billing_history WHERE user_id = ?", (user["id"],)
        ).fetchone()["c"]
        sales_value = conn.execute(
            "SELECT COALESCE(SUM(final_amount),0) s FROM billing_history WHERE user_id = ?",
            (user["id"],)
        ).fetchone()["s"]
        return jsonify(
            {
                "total_items": total_items,
                "total_inventory_value": round(total_inventory_value, 2),
                "sales_value": round(sales_value, 2),
                "low_stock": low_stock,
                "total_bills": total_bills,
            }
        )


# ============================================================
# Products / Inventory
# ============================================================
@app.route("/api/products", methods=["GET"])
@require_auth
def list_products():
    user = get_current_user()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM products WHERE user_id = ? ORDER BY product_name",
            (user["id"],)
        ).fetchall()
        return jsonify([row_to_product(r) for r in rows])


@app.route("/api/products", methods=["POST"])
@require_auth
def add_stock():
    user = get_current_user()
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("product_name") or "").strip()
    category = (data.get("category") or "").strip()
    supplier = (data.get("supplier") or "").strip()
    try:
        quantity = float(data.get("quantity"))
        unit_price = float(data.get("unit_price"))
    except (TypeError, ValueError):
        return err("Quantity and unit price must be valid numbers.")

    if not name or not category:
        return err("Product name and category are required.")
    if quantity <= 0:
        return err("Quantity must be greater than zero.")
    if unit_price < 0:
        return err("Unit price cannot be negative.")

    with get_db() as conn:
        existing = conn.execute(
            "SELECT * FROM products WHERE user_id = ? AND product_name = ?",
            (user["id"], name)
        ).fetchone()
        now = now_iso()
        if existing:
            new_qty = existing["quantity"] + quantity
            new_total = new_qty * unit_price
            conn.execute(
                """UPDATE products SET quantity=?, unit_price=?, total_price=?,
                   supplier=?, category=?, stock_status=?, last_updated=? WHERE id=?""",
                (
                    new_qty,
                    unit_price,
                    new_total,
                    supplier or existing["supplier"],
                    category,
                    stock_status_for(new_qty),
                    now,
                    existing["id"],
                ),
            )
            product_id = existing["id"]
        else:
            total_price = quantity * unit_price
            cur = conn.execute(
                """INSERT INTO products
                   (user_id, product_name, category, supplier, quantity, unit_price, total_price,
                    stock_status, entry_date, last_updated)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    user["id"],
                    name,
                    category,
                    supplier,
                    quantity,
                    unit_price,
                    total_price,
                    stock_status_for(quantity),
                    now,
                    now,
                ),
            )
            product_id = cur.lastrowid

        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        return jsonify({"message": "Stock Added Successfully", "product": row_to_product(row)})


@app.route("/api/products/<int:product_id>", methods=["PUT"])
@require_auth
def update_product(product_id):
    user = get_current_user()
    data = request.get_json(force=True, silent=True) or {}
    with get_db() as conn:
        existing = conn.execute(
            "SELECT * FROM products WHERE id=? AND user_id=?",
            (product_id, user["id"])
        ).fetchone()
        if not existing:
            return err("Product not found.", 404)

        category = data.get("category", existing["category"])
        supplier = data.get("supplier", existing["supplier"])
        unit_price = float(data.get("unit_price", existing["unit_price"]))
        quantity = float(data.get("quantity", existing["quantity"]))
        total_price = quantity * unit_price
        now = now_iso()

        conn.execute(
            """UPDATE products SET category=?, supplier=?, unit_price=?, quantity=?,
               total_price=?, stock_status=?, last_updated=? WHERE id=?""",
            (category, supplier, unit_price, quantity, total_price, stock_status_for(quantity), now, product_id),
        )
        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        return jsonify({"message": "Product updated", "product": row_to_product(row)})


@app.route("/api/products/remove-stock", methods=["POST"])
@require_auth
def remove_stock():
    user = get_current_user()
    data = request.get_json(force=True, silent=True) or {}
    try:
        product_id = int(data.get("product_id"))
        quantity = float(data.get("quantity"))
    except (TypeError, ValueError):
        return err("product_id and quantity are required.")

    if quantity <= 0:
        return err("Quantity must be greater than zero.")

    with get_db() as conn:
        product = conn.execute(
            "SELECT * FROM products WHERE id=? AND user_id=?",
            (product_id, user["id"])
        ).fetchone()
        if not product:
            return err("Product not found.", 404)
        if quantity > product["quantity"]:
            return err("Insufficient stock available", 400)

        new_qty = product["quantity"] - quantity
        new_total = new_qty * product["unit_price"]
        now = now_iso()
        conn.execute(
            "UPDATE products SET quantity=?, total_price=?, stock_status=?, last_updated=? WHERE id=?",
            (new_qty, new_total, stock_status_for(new_qty), now, product_id),
        )
        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        return jsonify({"message": "Stock Removed Successfully", "product": row_to_product(row)})


@app.route("/api/low-stock")
@require_auth
def low_stock():
    user = get_current_user()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM products WHERE user_id = ? AND stock_status IN ('Low Stock','Out of Stock') ORDER BY quantity",
            (user["id"],)
        ).fetchall()
        return jsonify([row_to_product(r) for r in rows])


# ============================================================
# Billing
# ============================================================
def generate_bill_number(conn, user_id):
    today = datetime.now().strftime("%Y%m%d")
    count = conn.execute(
        "SELECT COUNT(*) c FROM billing_history WHERE user_id = ? AND bill_number LIKE ?",
        (user_id, f"SF-{today}-%",)
    ).fetchone()["c"]
    suffix = str(count + 1).zfill(4)
    return f"SF-{today}-{suffix}"


@app.route("/api/billing/generate", methods=["POST"])
@require_auth
def generate_bill():
    user = get_current_user()
    data = request.get_json(force=True, silent=True) or {}
    items = data.get("items") or []
    try:
        discount = float(data.get("discount") or 0)
    except (TypeError, ValueError):
        return err("Discount must be a valid number.")
    customer_name = (data.get("customer_name") or "").strip()
    customer_mobile_number = (data.get("customer_mobile_number") or "").strip()

    if customer_mobile_number and not customer_mobile_number.isdigit():
        return err("Customer mobile number must contain only digits.")
    if customer_mobile_number and len(customer_mobile_number) != 10:
        return err("Customer mobile number must be 10 digits.")

    if not items:
        return err("At least one item is required to generate a bill.")

    with get_db() as conn:
        # validate all items first (so a bad item doesn't partially bill)
        requested_quantities = {}
        for item in items:
            if not isinstance(item, dict):
                return err("Each bill item must be an object.")
            try:
                product_id = int(item.get("product_id"))
                qty = float(item.get("quantity"))
            except (TypeError, ValueError):
                return err("Each item needs a valid product_id and quantity.")
            if not math.isfinite(qty) or qty <= 0:
                return err("Quantity must be a finite number greater than zero.")
            requested_quantities[product_id] = requested_quantities.get(product_id, 0) + qty
            if not math.isfinite(requested_quantities[product_id]):
                return err("Combined product quantity must be a finite number.")

        resolved = []
        subtotal = 0.0
        for product_id, qty in requested_quantities.items():
            product = conn.execute(
                "SELECT * FROM products WHERE id=? AND user_id=?",
                (product_id, user["id"])
            ).fetchone()
            if not product:
                return err(f"Product id {product_id} not found.", 404)
            if qty > product["quantity"]:
                return err(f"Insufficient stock available for {product['product_name']}", 400)

            line_total = qty * product["unit_price"]
            subtotal += line_total
            resolved.append((product, qty, product["unit_price"], line_total))

        if not math.isfinite(discount) or discount < 0 or discount > subtotal:
            return err("Discount must be between 0 and the subtotal.")

        final_amount = subtotal - discount
        now = now_iso()
        bill_number = generate_bill_number(conn, user["id"])

        cur = conn.execute(
            """INSERT INTO billing_history (user_id, bill_number, bill_date, total_amount, discount, final_amount, customer_name, customer_mobile_number, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (user["id"], bill_number, today_str(), subtotal, discount, final_amount, customer_name, customer_mobile_number, now),
        )
        bill_id = cur.lastrowid

        for product, qty, unit_price, line_total in resolved:
            conn.execute(
                """INSERT INTO billing_history_items
                   (bill_id, user_id, product_id, product_name, quantity, unit_price, total_price, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (bill_id, user["id"], product["id"], product["product_name"], qty, unit_price, line_total, now),
            )
            new_qty = product["quantity"] - qty
            conn.execute(
                "UPDATE products SET quantity=?, total_price=?, stock_status=?, last_updated=? WHERE id=?",
                (new_qty, new_qty * unit_price, stock_status_for(new_qty), now, product["id"]),
            )

        bill_row = conn.execute("SELECT * FROM billing_history WHERE id=?", (bill_id,)).fetchone()
        item_rows = conn.execute(
            "SELECT * FROM billing_history_items WHERE bill_id=? AND user_id=?", (bill_id, user["id"])
        ).fetchall()

        return jsonify(
            {
                "message": "Bill Generated Successfully!",
                "bill": _bill_to_dict(bill_row, item_rows),
            }
        )


def _bill_to_dict(bill_row, item_rows):
    return {
        "id": bill_row["id"],
        "bill_number": bill_row["bill_number"],
        "bill_date": bill_row["bill_date"],
        "total_amount": bill_row["total_amount"],
        "discount": bill_row["discount"],
        "final_amount": bill_row["final_amount"],
        "customer_name": bill_row["customer_name"] if "customer_name" in bill_row.keys() else "",
        "customer_mobile_number": bill_row["customer_mobile_number"] if "customer_mobile_number" in bill_row.keys() else "",
        "created_at": bill_row["created_at"],
        "items": [
            {
                "product_name": i["product_name"],
                "quantity": i["quantity"],
                "unit_price": i["unit_price"],
                "total_price": i["total_price"],
            }
            for i in item_rows
        ],
    }


@app.route("/api/billing-history")
@require_auth
def billing_history():
    user = get_current_user()
    search = request.args.get("q", "").strip()
    with get_db() as conn:
        if search:
            bills = conn.execute(
                "SELECT * FROM billing_history WHERE user_id = ? AND bill_number LIKE ? ORDER BY id DESC",
                (user["id"], f"%{search}%")
            ).fetchall()
        else:
            bills = conn.execute(
                "SELECT * FROM billing_history WHERE user_id = ? ORDER BY id DESC",
                (user["id"],)
            ).fetchall()

        result = []
        for b in bills:
            items = conn.execute(
                "SELECT * FROM billing_history_items WHERE bill_id=? AND user_id=?", (b["id"], user["id"])
            ).fetchall()
            result.append(_bill_to_dict(b, items))
        return jsonify(result)


@app.route("/api/billing/<int:bill_id>")
@require_auth
def get_bill(bill_id):
    user = get_current_user()
    with get_db() as conn:
        bill = conn.execute(
            "SELECT * FROM billing_history WHERE id=? AND user_id=?",
            (bill_id, user["id"])
        ).fetchone()
        if not bill:
            return err("Bill not found.", 404)
        items = conn.execute(
            "SELECT * FROM billing_history_items WHERE bill_id=? AND user_id=?", (bill_id, user["id"])
        ).fetchall()
        return jsonify(_bill_to_dict(bill, items))


# ============================================================
# Sales by date
# ============================================================
@app.route("/api/sales-by-date")
@require_auth
def sales_by_date():
    user = get_current_user()
    date = request.args.get("date") or today_str()
    with get_db() as conn:
        bills = conn.execute(
            "SELECT * FROM billing_history WHERE user_id = ? AND bill_date=? ORDER BY id",
            (user["id"], date)
        ).fetchall()
        bill_ids = [b["id"] for b in bills]

        total_bills = len(bills)
        total_sales = sum(b["final_amount"] for b in bills)

        product_rows = []
        total_qty_sold = 0
        if bill_ids:
            placeholders = ",".join("?" * len(bill_ids))
            product_rows = conn.execute(
                f"""SELECT product_name, SUM(quantity) qty, unit_price, SUM(total_price) total
                    FROM billing_history_items WHERE user_id = ? AND bill_id IN ({placeholders})
                    GROUP BY product_name ORDER BY total DESC""",
                [user["id"]] + bill_ids,
            ).fetchall()
            total_qty_sold = sum(p["qty"] for p in product_rows)

        return jsonify(
            {
                "date": date,
                "total_bills": total_bills,
                "total_products_sold": len(product_rows),
                "total_quantity_sold": total_qty_sold,
                "total_sales": round(total_sales, 2),
                "products": [
                    {
                        "product_name": p["product_name"],
                        "quantity_sold": p["qty"],
                        "unit_price": p["unit_price"],
                        "total_sales": p["total"],
                    }
                    for p in product_rows
                ],
            }
        )


# ============================================================
# Analytics
# ============================================================
@app.route("/api/analytics")
@require_auth
def analytics():
    user = get_current_user()
    default_end = datetime.now().date()
    default_start = default_end - timedelta(days=29)
    start_date = request.args.get("start_date", default_start.isoformat())
    end_date = request.args.get("end_date", default_end.isoformat())
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except ValueError:
        return err("Dates must use YYYY-MM-DD format.")
    if start.isoformat() != start_date or end.isoformat() != end_date:
        return err("Dates must use YYYY-MM-DD format.")
    if start > end:
        return err("Start date must be on or before end date.")

    with get_db() as conn:
        products = conn.execute(
            "SELECT * FROM products WHERE user_id = ?", (user["id"],)
        ).fetchall()
        total_inventory_value = sum(p["total_price"] for p in products)
        total_sales = conn.execute(
            "SELECT COALESCE(SUM(final_amount),0) s FROM billing_history WHERE user_id = ?",
            (user["id"],)
        ).fetchone()["s"]

        top_selling = conn.execute(
            """SELECT product_name, SUM(quantity) qty, SUM(total_price) revenue
               FROM billing_history_items WHERE user_id = ?
               GROUP BY product_name
               ORDER BY revenue DESC LIMIT 5""",
            (user["id"],)
        ).fetchall()

        low_stock_rows = [p for p in products if p["stock_status"] in ("Low Stock", "Out of Stock")]

        sales_by_date_rows = conn.execute(
            """SELECT bill_date, SUM(final_amount) total
               FROM billing_history WHERE user_id = ?
               GROUP BY bill_date ORDER BY bill_date DESC LIMIT 14""",
            (user["id"],)
        ).fetchall()

        sales_by_product_rows = conn.execute(
            """SELECT product_name, SUM(quantity) qty, SUM(total_price) revenue
               FROM billing_history_items WHERE user_id = ?
               GROUP BY product_name ORDER BY revenue DESC""",
            (user["id"],)
        ).fetchall()

        sales_by_product_range = conn.execute(
            """SELECT bhi.product_name, SUM(bhi.quantity) qty, SUM(bhi.total_price) revenue
               FROM billing_history_items bhi
               JOIN billing_history bh ON bh.id = bhi.bill_id AND bh.user_id = bhi.user_id
               WHERE bhi.user_id = ? AND bh.bill_date >= ? AND bh.bill_date <= ?
               GROUP BY bhi.product_name ORDER BY revenue DESC""",
            (user["id"], start_date, end_date),
        ).fetchall()

        return jsonify(
            {
                "total_inventory_value": round(total_inventory_value, 2),
                "total_sales": round(total_sales, 2),
                "date_range": {"start_date": start_date, "end_date": end_date},
                "product_distribution": [
                    {
                        "product_name": p["product_name"],
                        "quantity": p["quantity"],
                        "unit_price": p["unit_price"],
                        "stock_value": p["total_price"],
                        "stock_status": p["stock_status"],
                    }
                    for p in products
                ],
                "sales_by_product_range": [
                    {"product_name": r["product_name"], "quantity_sold": r["qty"], "revenue": r["revenue"]}
                    for r in sales_by_product_range
                ],
                "top_selling_products": [
                    {"product_name": r["product_name"], "quantity_sold": r["qty"], "revenue": r["revenue"]}
                    for r in top_selling
                ],
                "low_stock_products": [row_to_product(p) for p in low_stock_rows],
                "sales_by_date": [
                    {"date": r["bill_date"], "total": r["total"]} for r in sales_by_date_rows
                ],
                "sales_by_product": [
                    {"product_name": r["product_name"], "quantity_sold": r["qty"], "revenue": r["revenue"]}
                    for r in sales_by_product_rows
                ],
            }
        )


# ============================================================
# AI Assistant
# ============================================================
@app.route("/api/ai/ask", methods=["POST"])
@require_auth
def ai_ask():
    user = get_current_user()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return err("Request body must be a JSON object.")
    question = data.get("question")
    if not isinstance(question, str):
        return err("A question is required.")
    question = question.strip()
    if not question:
        return err("A question is required.")
    if len(question) > 2000:
        return err("Questions must be 2,000 characters or fewer.")

    history = data.get("history", [])
    if not isinstance(history, list) or len(history) > 12:
        return err("Conversation history is invalid.")
    safe_history = []
    for entry in history:
        if not isinstance(entry, dict) or entry.get("role") not in ("user", "assistant"):
            return err("Conversation history is invalid.")
        content = entry.get("content")
        if not isinstance(content, str) or len(content) > 2000:
            return err("Conversation history is invalid.")
        safe_history.append({"role": entry["role"], "content": content})

    now = time.monotonic()
    with AI_REQUESTS_LOCK:
        user_requests = AI_REQUESTS[user["id"]]
        while user_requests and now - user_requests[0] >= 60:
            user_requests.popleft()
        if len(user_requests) >= 10:
            return err("Too many assistant requests. Please wait a minute and try again.", 429)
        user_requests.append(now)

    answer = answer_question(question, user["id"], safe_history)
    return jsonify({"question": question, "answer": answer})



# ============================================================
# Error handlers
# ============================================================
@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found"}), 404
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.errorhandler(500)
def server_error(e):
    return jsonify({"error": "Internal server error. Please try again."}), 500


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="127.0.0.1", port=port, debug=True)

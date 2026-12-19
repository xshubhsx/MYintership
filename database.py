"""
StockFlow database layer.

Supports SQLite by default and MySQL when DB_HOST is configured.
The schema is written to work in both systems using a small wrapper.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash

project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(project_root, ".env"))

DB_PATH = os.environ.get("STOCKFLOW_DB_PATH", os.path.join(os.path.dirname(__file__), "stockflow.db"))
DB_HOST = os.environ.get("DB_HOST")
DB_PORT = int(os.environ.get("DB_PORT", 3306)) if os.environ.get("DB_PORT") else None
DB_USER = os.environ.get("DB_USER", "root")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
DB_NAME = os.environ.get("DB_NAME", "stock_management_db")
USE_MYSQL = bool(DB_HOST)

if USE_MYSQL:
    try:
        import mysql.connector
        from mysql.connector import errorcode
    except ImportError as exc:
        raise ImportError(
            "mysql-connector-python is required when using MySQL. "
            "Install it with `pip install mysql-connector-python`."
        ) from exc

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    shop_name TEXT NOT NULL,
    shop_address TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    supplier TEXT,
    quantity REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL DEFAULT 0,
    total_price REAL NOT NULL DEFAULT 0,
    stock_status TEXT NOT NULL DEFAULT 'In Stock',
    entry_date TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    UNIQUE(user_id, product_name),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS billing_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    bill_number TEXT NOT NULL,
    bill_date TEXT NOT NULL,
    total_amount REAL NOT NULL,
    discount REAL NOT NULL DEFAULT 0,
    final_amount REAL NOT NULL,
    customer_name TEXT DEFAULT '',
    customer_mobile_number TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, bill_number),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS billing_history_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    product_id INTEGER,
    product_name TEXT NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL NOT NULL,
    total_price REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (bill_id) REFERENCES billing_history(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
);
"""

LOW_STOCK_THRESHOLD = 10


class DBConnection:
    def __init__(self, conn, mysql_mode=False):
        self._conn = conn
        self._mysql = mysql_mode

    def cursor(self):
        if self._mysql:
            return self._conn.cursor(dictionary=True)
        return self._conn.cursor()

    def _convert_query(self, query: str) -> str:
        if not self._mysql:
            return query
        return query.replace("?", "%s")

    def execute(self, query: str, params=None):
        params = params or ()
        if self._mysql:
            query = self._convert_query(query)
            cursor = self._conn.cursor(dictionary=True)
            cursor.execute(query, params)
            return cursor
        return self._conn.execute(query, params)

    def executescript(self, script: str):
        if self._mysql:
            cursor = self._conn.cursor(dictionary=True)
            statement = []
            for line in script.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("--") or stripped.startswith("#"):
                    continue
                statement.append(stripped)
                if stripped.endswith(";"):
                    sql = " ".join(statement).rstrip(";")
                    cursor.execute(sql)
                    statement = []
            if statement:
                cursor.execute(" ".join(statement))
            return cursor
        return self._conn.executescript(script)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_conn():
    if USE_MYSQL:
        connect_kwargs = {
            "host": DB_HOST,
            "user": DB_USER,
            "password": DB_PASSWORD,
            "autocommit": False,
        }
        if DB_PORT:
            connect_kwargs["port"] = DB_PORT

        if DB_NAME:
            connect_kwargs["database"] = DB_NAME

        try:
            raw = mysql.connector.connect(**connect_kwargs)
        except mysql.connector.Error as exc:
            if exc.errno == errorcode.ER_BAD_DB_ERROR and DB_NAME:
                raw = mysql.connector.connect(host=DB_HOST, user=DB_USER, password=DB_PASSWORD, port=DB_PORT or 3306)
                raw.autocommit = False
                wrapper = DBConnection(raw, mysql_mode=True)
                wrapper.executescript(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}`; USE `{DB_NAME}`;")
                return wrapper
            raise

        return DBConnection(raw, mysql_mode=True)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Ensure SQLite schema migrations run on connect so runtime code
    # that inserts `created_at` won't fail if the DB was created earlier.
    try:
        migrate_add_user_columns(conn)
    except Exception:
        # Migration is best-effort here; avoid crashing the app on connect.
        pass
    return DBConnection(conn, mysql_mode=False)


@contextmanager
def get_db():
    """Context manager giving a connection with automatic commit/rollback."""
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_db() as conn:
        if USE_MYSQL:
            schema_path = os.path.join(os.path.dirname(__file__), "..", "database", "schema.sql")
            with open(schema_path, "r", encoding="utf-8") as schema_file:
                conn.executescript(schema_file.read())
            migrate_mysql_schema(conn)
        else:
            conn.executescript(SCHEMA)
            migrate_add_user_columns(conn)


def migrate_add_user_columns(conn):
    """Safely add user_id columns to existing sqlite tables if they don't exist."""
    if USE_MYSQL:
        return

    try:
        cursor = conn.execute("PRAGMA table_info(products)")
        columns = {row[1] for row in cursor.fetchall()}

        if "user_id" not in columns:
            conn.execute("""
                CREATE TABLE products_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL DEFAULT 1,
                    product_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    supplier TEXT,
                    quantity REAL NOT NULL DEFAULT 0,
                    unit_price REAL NOT NULL DEFAULT 0,
                    total_price REAL NOT NULL DEFAULT 0,
                    stock_status TEXT NOT NULL DEFAULT 'In Stock',
                    entry_date TEXT NOT NULL,
                    last_updated TEXT NOT NULL,
                    UNIQUE(user_id, product_name),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
            """)
            conn.execute("""
                INSERT INTO products_new (id, user_id, product_name, category, supplier, quantity, unit_price, total_price, stock_status, entry_date, last_updated)
                SELECT id, 1, product_name, category, supplier, quantity, unit_price, total_price, stock_status, entry_date, last_updated FROM products
            """)
            conn.execute("DROP TABLE products")
            conn.execute("ALTER TABLE products_new RENAME TO products")

        cursor = conn.execute("PRAGMA table_info(billing_history)")
        columns = {row[1] for row in cursor.fetchall()}

        if "user_id" not in columns:
            conn.execute("""
                CREATE TABLE billing_history_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL DEFAULT 1,
                    bill_number TEXT NOT NULL,
                    bill_date TEXT NOT NULL,
                    total_amount REAL NOT NULL,
                    discount REAL NOT NULL DEFAULT 0,
                    final_amount REAL NOT NULL,
                    customer_name TEXT DEFAULT '',
                    customer_mobile_number TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, bill_number),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
            """)
            conn.execute("""
                INSERT INTO billing_history_new (id, user_id, bill_number, bill_date, total_amount, discount, final_amount, customer_name, customer_mobile_number, created_at)
                SELECT id, 1, bill_number, bill_date, total_amount, discount, final_amount, '', '', created_at FROM billing_history
            """)
            conn.execute("DROP TABLE billing_history")
            conn.execute("ALTER TABLE billing_history_new RENAME TO billing_history")

        cursor = conn.execute("PRAGMA table_info(billing_history)")
        columns = {row[1] for row in cursor.fetchall()}
        if "customer_name" not in columns:
            try:
                conn.execute("ALTER TABLE billing_history ADD COLUMN customer_name TEXT DEFAULT ''")
            except Exception as ee:
                print(f"Note: could not add customer_name to billing_history: {ee}")
        if "customer_mobile_number" not in columns:
            try:
                conn.execute("ALTER TABLE billing_history ADD COLUMN customer_mobile_number TEXT DEFAULT ''")
            except Exception as ee:
                print(f"Note: could not add customer_mobile_number to billing_history: {ee}")

        cursor = conn.execute("PRAGMA table_info(billing_history_items)")
        columns = {row[1] for row in cursor.fetchall()}

        if "user_id" not in columns:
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
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (bill_id) REFERENCES billing_history(id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
                )
            """)
            conn.execute("""
                INSERT INTO billing_history_items_new (id, bill_id, user_id, product_id, product_name, quantity, unit_price, total_price, created_at)
                SELECT id, bill_id, 1, product_id, product_name, quantity, unit_price, total_price, strftime('%Y-%m-%d %H:%M:%S', 'now') FROM billing_history_items
            """)
            conn.execute("DROP TABLE billing_history_items")
            conn.execute("ALTER TABLE billing_history_items_new RENAME TO billing_history_items")

        # Ensure created_at exists on billing_history and billing_history_items
        cursor = conn.execute("PRAGMA table_info(billing_history)")
        bh_columns = {row[1] for row in cursor.fetchall()}
        if "created_at" not in bh_columns:
            try:
                # SQLite does not allow non-constant defaults when adding columns; add a nullable column then backfill.
                conn.execute("ALTER TABLE billing_history ADD COLUMN created_at TEXT")
                conn.execute("UPDATE billing_history SET created_at = datetime('now') WHERE created_at IS NULL")
            except Exception as ee:
                print(f"Note: could not add created_at to billing_history: {ee}")

        cursor = conn.execute("PRAGMA table_info(billing_history_items)")
        bhi_columns = {row[1] for row in cursor.fetchall()}
        if "created_at" not in bhi_columns:
            try:
                conn.execute("ALTER TABLE billing_history_items ADD COLUMN created_at TEXT")
                conn.execute("UPDATE billing_history_items SET created_at = datetime('now') WHERE created_at IS NULL")
            except Exception as ee:
                print(f"Note: could not add created_at to billing_history_items: {ee}")

        conn.commit()
    except Exception as e:
        print(f"Migration note: {e}")


def migrate_mysql_schema(conn):
    """Ensure MySQL tables have required multi-user columns and indexes."""
    try:
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(120) NOT NULL UNIQUE COLLATE utf8mb4_general_ci AFTER id")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash VARCHAR(255) NOT NULL AFTER username")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS shop_name VARCHAR(255) NOT NULL AFTER password_hash")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS shop_address TEXT NOT NULL AFTER shop_name")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER shop_address")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP AFTER created_at")

        conn.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS user_id INT NOT NULL DEFAULT 1 AFTER id")
        conn.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS entry_date DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER total_price")
        conn.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS last_updated DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER entry_date")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_products_user_status ON products(user_id, stock_status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_products_user ON products(user_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS unique_user_product ON products(user_id, product_name)")

        conn.execute("ALTER TABLE billing_history ADD COLUMN IF NOT EXISTS user_id INT NOT NULL DEFAULT 1 AFTER id")
        conn.execute("ALTER TABLE billing_history ADD COLUMN IF NOT EXISTS created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER final_amount")
        conn.execute("ALTER TABLE billing_history ADD COLUMN IF NOT EXISTS customer_name VARCHAR(255) DEFAULT '' AFTER final_amount")
        conn.execute("ALTER TABLE billing_history ADD COLUMN IF NOT EXISTS customer_mobile_number VARCHAR(20) DEFAULT '' AFTER customer_name")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_billing_user_date ON billing_history(user_id, bill_date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_billing_user ON billing_history(user_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS unique_user_bill ON billing_history(user_id, bill_number)")

        conn.execute("ALTER TABLE billing_history_items ADD COLUMN IF NOT EXISTS user_id INT NOT NULL DEFAULT 1 AFTER bill_id")
        conn.execute("ALTER TABLE billing_history_items ADD COLUMN IF NOT EXISTS created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER total_price")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_billing_items_user ON billing_history_items(user_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bill_items_bill ON billing_history_items(bill_id)")

        for table, column, ref_table, ref_column, constraint_name in [
            ("products", "user_id", "users", "id", "fk_products_user"),
            ("billing_history", "user_id", "users", "id", "fk_billing_history_user"),
            ("billing_history_items", "bill_id", "billing_history", "id", "fk_billing_history_items_bill"),
            ("billing_history_items", "user_id", "users", "id", "fk_billing_history_items_user"),
            ("billing_history_items", "product_id", "products", "id", "fk_billing_history_items_product"),
        ]:
            try:
                conn.execute(
                    f"ALTER TABLE {table} ADD CONSTRAINT {constraint_name} FOREIGN KEY ({column}) REFERENCES {ref_table}({ref_column}) ON DELETE CASCADE"
                )
            except Exception:
                pass
    except Exception as e:
        print(f"MySQL migration note: {e}")


def hash_password(password: str) -> str:
    """Hash a password using werkzeug."""
    return generate_password_hash(password)


def check_password(password: str, password_hash: str) -> bool:
    """Verify a password against its hash."""
    return check_password_hash(password_hash, password)


def create_user(username: str, password: str, shop_name: str, shop_address: str) -> dict:
    """Create a new user. Returns the user dict or raises exception if username exists."""
    username = username.strip().lower()
    shop_name = shop_name.strip()
    shop_address = shop_address.strip()

    with get_db() as conn:
        existing = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if existing:
            raise ValueError("Username already exists. Please choose another username.")

        if not username:
            raise ValueError("Username is required.")
        if not password:
            raise ValueError("Password is required.")
        if not shop_name:
            raise ValueError("Shop name is required.")
        if not shop_address:
            raise ValueError("Shop address is required.")

        now = now_iso()
        password_hash = hash_password(password)

        cur = conn.execute(
            """INSERT INTO users (username, password_hash, shop_name, shop_address, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (username, password_hash, shop_name, shop_address, now, now),
        )
        user_id = cur.lastrowid

        return {
            "id": user_id,
            "username": username,
            "shop_name": shop_name,
            "shop_address": shop_address,
        }


def get_user_by_username(username: str) -> dict:
    """Get user by username for login."""
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username.lower(),)).fetchone()
        if user:
            return dict(user)
        return None


def get_user_by_id(user_id: int) -> dict:
    """Get user by ID."""
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user:
            return dict(user)
        return None


def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str():
    return datetime.now().strftime("%Y-%m-%d")


def stock_status_for(quantity: float) -> str:
    if quantity <= 0:
        return "Out of Stock"
    if quantity <= LOW_STOCK_THRESHOLD:
        return "Low Stock"
    return "In Stock"


# ============================================================
# MIGRATING TO MYSQL
# ============================================================
# Run the app with DB_HOST, DB_USER, DB_PASSWORD, and DB_NAME set.
# Example .env:
# DB_HOST=127.0.0.1
# DB_USER=root
# DB_PASSWORD=
# DB_NAME=stock_management_db
#
# If MySQL is enabled, the wrapper will use `mysql-connector-python` and
# convert `?` placeholders into `%s` automatically.
#
# To install the connector:
#   pip install mysql-connector-python
""# Everything else (route logic, queries) is standard SQL and needs no change.

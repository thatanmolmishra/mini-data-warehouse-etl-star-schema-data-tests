"""Paths and reference values shared by the pipeline."""
from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = PROJECT_ROOT / "sql"
DDL_FILE = SQL_DIR / "ddl.sql"
ANALYTICS_DIR = SQL_DIR / "analytics"
CHECKS_FILE = Path(__file__).resolve().parent / "checks.json"
DEFAULT_RAW = PROJECT_ROOT / "data" / "raw"
DEFAULT_DB = PROJECT_ROOT / "warehouse.db"
DEFAULT_REPORTS = PROJECT_ROOT / "reports"

# Sources in load order: dimensions first so the fact load can look up surrogate keys.
SOURCES = ("stores", "products", "customers", "orders")

RAW_COLUMNS = {
    "stores": ["store_id", "store_name", "city", "region", "format", "opened_date", "updated_at"],
    "products": ["product_id", "product_name", "category", "brand", "list_price", "updated_at"],
    "customers": ["customer_id", "full_name", "email", "city", "segment", "signup_date", "updated_at"],
    "orders": ["order_id", "line_no", "order_date", "customer_id", "product_id", "store_id", "quantity",
               "unit_price", "discount_pct", "payment_method", "updated_at"],
}

CITIES = ["Delhi", "Mumbai", "Bengaluru", "Hyderabad", "Chennai", "Kolkata", "Pune", "Jaipur", "Lucknow",
          "Chandigarh", "Ahmedabad", "Indore"]
SEGMENTS = ["Premium", "Regular"]
PAYMENT_METHODS = ["UPI", "Card", "Cash on Delivery", "Wallet", "Net Banking"]
# Free-text spellings seen in the exports, keyed by lower-case letters only.
PAYMENT_ALIASES = {
    "upi": "UPI",
    "card": "Card",
    "cashondelivery": "Cash on Delivery",
    "cod": "Cash on Delivery",
    "wallet": "Wallet",
    "netbanking": "Net Banking",
}

# Accepted date formats, tried in order. Day-first, as in Indian exports.
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%Y/%m/%d", "%d-%m-%Y")

BEGINNING_OF_TIME = "1900-01-01"
END_OF_TIME = "9999-12-31"

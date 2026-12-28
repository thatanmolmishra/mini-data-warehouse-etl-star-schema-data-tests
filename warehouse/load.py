"""Load: dimensions (Type 1 and SCD Type 2), the date dimension and the sales fact."""
from __future__ import annotations

import calendar
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from warehouse.config import BEGINNING_OF_TIME, END_OF_TIME, RAW_COLUMNS
from warehouse.db import py_records, query_df


@dataclass
class LoadStats:
    inserted: int = 0
    updated: int = 0
    stale: int = 0
    new_versions: int = 0          # SCD2 only
    rejects: list[dict] = field(default_factory=list)


# ------------------------------------------------------------------ dim_date
def date_row(d: date) -> tuple:
    fy_start = d.year if d.month >= 4 else d.year - 1
    fiscal_quarter = ((d.month - 4) % 12) // 3 + 1
    return (int(d.strftime("%Y%m%d")), d.isoformat(), d.day, d.month, calendar.month_name[d.month],
            (d.month - 1) // 3 + 1, d.year, d.strftime("%Y-%m"), calendar.day_name[d.weekday()],
            int(d.weekday() >= 5), f"FY{fy_start}-{str(fy_start + 1)[-2:]}", fiscal_quarter)


def ensure_dim_date(conn: sqlite3.Connection, first: str, last: str) -> int:
    """Make sure every calendar day of the years spanned by [first, last] exists. Returns rows added."""
    start = date(int(first[:4]), 1, 1)
    end = date(int(last[:4]), 12, 31)
    before = conn.execute("SELECT COUNT(*) FROM dim_date").fetchone()[0]
    rows = [date_row(start + timedelta(days=i)) for i in range((end - start).days + 1)]
    conn.executemany("INSERT OR IGNORE INTO dim_date VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return conn.execute("SELECT COUNT(*) FROM dim_date").fetchone()[0] - before


# ------------------------------------------------------------------ Type 1 dimensions
def upsert_type1(conn: sqlite3.Connection, table: str, business_key: str, df: pd.DataFrame,
                 columns: list[str]) -> LoadStats:
    """Insert new members; overwrite attributes when the incoming row is newer (SCD Type 1)."""
    stats = LoadStats()
    current = {r[0]: r[1] for r in conn.execute(f"SELECT {business_key}, source_updated_at FROM {table}")}
    set_clause = ", ".join(f"{c} = ?" for c in columns)
    insert_cols = [business_key] + columns + ["source_updated_at"]
    for row in df.to_dict("records"):
        key, ts = row[business_key], row["updated_at"]
        values = [None if pd.isna(row[c]) else row[c] for c in columns]
        if key not in current:
            conn.execute(f"INSERT INTO {table} ({', '.join(insert_cols)}) VALUES ({', '.join('?' * len(insert_cols))})",
                         [key, *values, ts])
            stats.inserted += 1
        elif current[key] is not None and ts <= current[key]:
            stats.stale += 1
            continue
        else:
            conn.execute(f"UPDATE {table} SET {set_clause}, source_updated_at = ? WHERE {business_key} = ?",
                         [*values, ts, key])
            stats.updated += 1
        current[key] = ts
    return stats


# ------------------------------------------------------------------ SCD Type 2 customer
TYPE1_CUSTOMER_COLS = ["full_name", "email", "segment", "signup_date"]


def apply_scd2_customers(conn: sqlite3.Connection, df: pd.DataFrame) -> LoadStats:
    """Track city history (SCD Type 2); name, email, segment and signup date are Type 1.

    A city change closes the current version the day before the change and opens a new
    version from the change date. The first version is valid from the beginning of time so
    that any order of the customer finds a version.
    """
    stats = LoadStats()
    for row in df.sort_values(["customer_id", "updated_at"]).to_dict("records"):
        cur = conn.execute(
            "SELECT customer_key, city, valid_from, version, source_updated_at FROM dim_customer "
            "WHERE customer_id = ? AND is_current = 1", (row["customer_id"],)).fetchone()
        type1_values = [row[c] for c in TYPE1_CUSTOMER_COLS]
        if cur is None:
            conn.execute(
                "INSERT INTO dim_customer (customer_id, full_name, email, city, segment, signup_date, valid_from, "
                "valid_to, is_current, version, source_updated_at) VALUES (?,?,?,?,?,?,?,?,1,1,?)",
                (row["customer_id"], row["full_name"], row["email"], row["city"], row["segment"],
                 row["signup_date"], BEGINNING_OF_TIME, END_OF_TIME, row["updated_at"]))
            stats.inserted += 1
            continue
        if cur["source_updated_at"] is not None and row["updated_at"] <= cur["source_updated_at"]:
            stats.stale += 1
            continue
        change_date = row["updated_at"][:10]
        if row["city"] != cur["city"] and change_date > cur["valid_from"]:
            closed_to = (date.fromisoformat(change_date) - timedelta(days=1)).isoformat()
            conn.execute("UPDATE dim_customer SET valid_to = ?, is_current = 0 WHERE customer_key = ?",
                         (closed_to, cur["customer_key"]))
            conn.execute(
                "INSERT INTO dim_customer (customer_id, full_name, email, city, segment, signup_date, valid_from, "
                "valid_to, is_current, version, source_updated_at) VALUES (?,?,?,?,?,?,?,?,1,?,?)",
                (row["customer_id"], row["full_name"], row["email"], row["city"], row["segment"],
                 row["signup_date"], change_date, END_OF_TIME, cur["version"] + 1, row["updated_at"]))
            stats.new_versions += 1
        else:
            # same city (or a second change on the same day): overwrite the current version
            conn.execute("UPDATE dim_customer SET city = ?, source_updated_at = ? WHERE customer_key = ?",
                         (row["city"], row["updated_at"], cur["customer_key"]))
            stats.updated += 1
        # Type 1 attributes are corrected on every version of the customer
        conn.execute(f"UPDATE dim_customer SET {', '.join(c + ' = ?' for c in TYPE1_CUSTOMER_COLS)} "
                     "WHERE customer_id = ?", (*type1_values, row["customer_id"]))
    return stats


# ------------------------------------------------------------------ fact_sales
FACT_COLUMNS = ["order_id", "line_no", "date_key", "customer_key", "product_key", "store_key", "payment_method",
                "quantity", "unit_price", "discount_pct", "gross_amount", "discount_amount", "net_amount",
                "source_updated_at", "run_id"]


def _quarantine(rows: pd.DataFrame, reason: str) -> list[dict]:
    raw_cols = RAW_COLUMNS["orders"] + ["_source_file"]
    out = []
    for rec in rows[[f"_raw_{c}" for c in raw_cols]].to_dict("records"):
        raw = {c: rec[f"_raw_{c}"] for c in raw_cols}
        out.append({"source": "orders", "natural_key": f"{raw['order_id'].strip()}|{raw['line_no'].strip()}",
                    "reason": reason, "raw_record": json.dumps(raw, ensure_ascii=False)})
    return out


def lookup_keys(conn: sqlite3.Connection, lines: pd.DataFrame) -> pd.DataFrame:
    """Attach surrogate keys. The customer key is the version valid on the order date (SCD2)."""
    df = lines.copy()
    df["_row"] = range(len(df))
    products = query_df(conn, "SELECT product_id, product_key FROM dim_product")
    stores = query_df(conn, "SELECT store_id, store_key FROM dim_store")
    customers = query_df(conn, "SELECT customer_id, customer_key, valid_from, valid_to FROM dim_customer")
    df = df.merge(products, on="product_id", how="left").merge(stores, on="store_id", how="left")
    versions = df[["_row", "customer_id", "order_date"]].merge(customers, on="customer_id", how="inner")
    versions = versions[(versions["valid_from"] <= versions["order_date"]) & (versions["order_date"] <= versions["valid_to"])]
    key_by_row = versions.drop_duplicates("_row").set_index("_row")["customer_key"]
    df["customer_key"] = df["_row"].map(key_by_row)
    df["date_key"] = df["order_date"].str.replace("-", "", regex=False).astype("int64")
    return df.sort_values("_row").drop(columns="_row").reset_index(drop=True)


def load_facts(conn: sqlite3.Connection, lines: pd.DataFrame, run_id: int) -> LoadStats:
    """Upsert order lines on (order_id, line_no): new lines insert, newer corrections update."""
    stats = LoadStats()
    if lines.empty:
        return stats
    ensure_dim_date(conn, lines["order_date"].min(), lines["order_date"].max())
    df = lookup_keys(conn, lines)
    for col, reason in (("product_key", "unknown product_id (not in dim_product)"),
                        ("store_key", "unknown store_id (not in dim_store)"),
                        ("customer_key", "unknown customer_id (no dim_customer version on order date)")):
        missing = df[col].isna()
        if missing.any():
            stats.rejects += _quarantine(df[missing], reason)
            df = df[~missing]
    for col in ("product_key", "store_key", "customer_key"):
        df[col] = df[col].astype("int64")
    df = df.rename(columns={"updated_at": "source_updated_at"})
    df["run_id"] = run_id

    existing = query_df(conn, "SELECT order_id, line_no, source_updated_at AS loaded_ts FROM fact_sales")
    if existing.empty:
        existing = pd.DataFrame({"order_id": pd.Series(dtype=str), "line_no": pd.Series(dtype="int64"),
                                 "loaded_ts": pd.Series(dtype=str)})
    existing["line_no"] = existing["line_no"].astype("int64")
    df = df.merge(existing, on=["order_id", "line_no"], how="left")
    is_new = df["loaded_ts"].isna()
    is_newer = ~is_new & (df["source_updated_at"] > df["loaded_ts"])
    new_rows, changed = df[is_new], df[is_newer]
    stats.stale = int((~is_new & ~is_newer).sum())

    placeholders = ", ".join("?" for _ in FACT_COLUMNS)
    conn.executemany(f"INSERT INTO fact_sales ({', '.join(FACT_COLUMNS)}) VALUES ({placeholders})",
                     py_records(new_rows, FACT_COLUMNS))
    update_cols = FACT_COLUMNS[2:]
    conn.executemany(
        f"UPDATE fact_sales SET {', '.join(c + ' = ?' for c in update_cols)} WHERE order_id = ? AND line_no = ?",
        py_records(changed, update_cols + ["order_id", "line_no"]))
    stats.inserted, stats.updated = len(new_rows), len(changed)
    return stats

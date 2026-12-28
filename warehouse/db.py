"""SQLite connection helpers."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Iterable, Sequence

import pandas as pd

from warehouse.config import DDL_FILE


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open the warehouse in manual-transaction mode (we issue BEGIN/COMMIT ourselves)."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def sql_statements(text: str) -> list[str]:
    """Split a SQL script into statements (comments removed).

    ``executescript`` would COMMIT any open transaction, so DDL is run statement by statement
    to keep a full rebuild inside the same transaction as the load.
    """
    without_comments = re.sub(r"--[^\n]*", "", text)
    return [s.strip() for s in without_comments.split(";") if s.strip()]


def create_schema(conn: sqlite3.Connection) -> None:
    """Create every table that does not exist yet (idempotent, transaction-safe)."""
    for statement in sql_statements(DDL_FILE.read_text(encoding="utf-8")):
        conn.execute(statement)


WAREHOUSE_TABLES = ("fact_sales", "dim_customer", "dim_product", "dim_store", "dim_date",
                    "etl_watermark", "etl_rejected_rows")


def drop_warehouse(conn: sqlite3.Connection) -> None:
    """Drop the star schema, watermarks and quarantine for a full rebuild (run history is kept)."""
    for table in WAREHOUSE_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")


def py_records(df: pd.DataFrame, columns: Sequence[str]) -> list[tuple]:
    """Rows as tuples of plain Python values (sqlite3 does not accept numpy scalars or NaN)."""
    cols = []
    for c in columns:
        values = df[c].tolist()
        cols.append([None if (v is None or (isinstance(v, float) and v != v) or v is pd.NA) else v for v in values])
    return list(zip(*cols)) if cols else []


def query_df(conn: sqlite3.Connection, sql: str, params: Iterable = ()) -> pd.DataFrame:
    cur = conn.execute(sql, tuple(params))
    names = [d[0] for d in cur.description]
    return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=names)


def scalar(conn: sqlite3.Connection, sql: str, params: Iterable = ()):
    row = conn.execute(sql, tuple(params)).fetchone()
    return None if row is None else row[0]

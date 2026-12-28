"""Orchestration: one run = extract -> transform -> load -> data tests, in a single transaction.

If an error-level data test fails, the transaction is rolled back, so the warehouse and the
watermarks stay exactly as they were before the run. The run log entry is always written.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from warehouse import checks as dq
from warehouse.clean import parse_timestamp
from warehouse.config import CHECKS_FILE, DEFAULT_DB, DEFAULT_RAW
from warehouse.db import connect, create_schema, drop_warehouse
from warehouse.extract import stage
from warehouse.load import LoadStats, apply_scd2_customers, load_facts, upsert_type1
from warehouse.transform import transform_customers, transform_orders, transform_products, transform_stores


class DataTestsFailed(RuntimeError):
    pass


@dataclass
class RunResult:
    run_id: int
    mode: str
    status: str
    cutoff: str | None
    sources: dict[str, dict] = field(default_factory=dict)
    watermarks: dict[str, str] = field(default_factory=dict)
    checks: list[dq.CheckResult] = field(default_factory=list)
    message: str = ""

    @property
    def orders(self) -> dict:
        return self.sources.get("orders", {})


def _now() -> str:
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def _cutoff(as_of: str | None) -> str | None:
    return None if as_of is None else f"{pd.Timestamp(as_of).date().isoformat()} 23:59:59"


def _source_stats(extracted: int, duplicates: int, superseded: int, rejects: int, load: LoadStats) -> dict:
    return {"extracted": extracted, "duplicates": duplicates, "superseded": superseded, "rejected": rejects,
            "inserted": load.inserted, "updated": load.updated + load.new_versions, "new_versions": load.new_versions,
            "stale": load.stale}


def _write_run_log(conn: sqlite3.Connection, result: RunResult) -> None:
    o = result.orders
    passed = sum(c.passed for c in result.checks)
    conn.execute(
        "UPDATE etl_run_log SET finished_at = ?, status = ?, rows_extracted = ?, rows_duplicate = ?, "
        "rows_superseded = ?, rows_rejected = ?, rows_inserted = ?, rows_updated = ?, rows_stale = ?, "
        "source_stats = ?, checks_passed = ?, checks_failed = ?, message = ? WHERE run_id = ?",
        (_now() if result.status != "running" else None, result.status, o.get("extracted", 0), o.get("duplicates", 0),
         o.get("superseded", 0), o.get("rejected", 0), o.get("inserted", 0), o.get("updated", 0), o.get("stale", 0),
         json.dumps(result.sources), passed, len(result.checks) - passed, result.message, result.run_id))


def run_pipeline(db_path: str | Path = DEFAULT_DB, raw_dir: str | Path = DEFAULT_RAW, mode: str = "incremental",
                 as_of: str | None = None, checks_file: str | Path = CHECKS_FILE) -> RunResult:
    """Run a full rebuild or an incremental load and return what happened."""
    if mode not in ("full", "incremental"):
        raise ValueError("mode must be 'full' or 'incremental'")
    raw_dir = Path(raw_dir)
    conn = connect(db_path)
    create_schema(conn)
    cutoff = _cutoff(as_of)
    run_id = conn.execute("INSERT INTO etl_run_log (mode, started_at, status, cutoff) VALUES (?, ?, 'running', ?)",
                          (mode, _now(), cutoff)).lastrowid
    result = RunResult(run_id, mode, "running", cutoff)
    try:
        conn.execute("BEGIN")
        if mode == "full":
            drop_warehouse(conn)
            create_schema(conn)
        watermarks = {r[0]: r[1] for r in conn.execute("SELECT source, last_updated_at FROM etl_watermark")}
        staged = stage(conn, raw_dir, run_id, watermarks, cutoff)

        rejects: list[dict] = []
        t = transform_stores(staged["stores"])
        load = upsert_type1(conn, "dim_store", "store_id", t.clean,
                            ["store_name", "city", "region", "store_format", "opened_date"])
        result.sources["stores"] = _source_stats(len(staged["stores"]), t.duplicates, t.superseded, len(t.rejects), load)
        rejects += t.rejects

        t = transform_products(staged["products"])
        load = upsert_type1(conn, "dim_product", "product_id", t.clean,
                            ["product_name", "category", "brand", "list_price"])
        result.sources["products"] = _source_stats(len(staged["products"]), t.duplicates, t.superseded, len(t.rejects), load)
        rejects += t.rejects

        t = transform_customers(staged["customers"])
        load = apply_scd2_customers(conn, t.clean)
        result.sources["customers"] = _source_stats(len(staged["customers"]), t.duplicates, t.superseded,
                                                    len(t.rejects), load)
        rejects += t.rejects

        t = transform_orders(staged["orders"])
        load = load_facts(conn, t.clean, run_id)
        result.sources["orders"] = _source_stats(len(staged["orders"]), t.duplicates, t.superseded,
                                                 len(t.rejects) + len(load.rejects), load)
        rejects += t.rejects + load.rejects

        conn.executemany("INSERT INTO etl_rejected_rows (run_id, source, natural_key, reason, raw_record) "
                         "VALUES (?, ?, ?, ?, ?)",
                         [(run_id, r["source"], r["natural_key"], r["reason"], r["raw_record"]) for r in rejects])

        # advance each watermark to the newest updated_at that was read in this batch
        for source, df in staged.items():
            ts = df["updated_at"].map(parse_timestamp).dropna()
            if len(ts):
                newest = max(ts.max(), watermarks.get(source, ""))
                conn.execute("INSERT INTO etl_watermark (source, last_updated_at, run_id) VALUES (?, ?, ?) "
                             "ON CONFLICT(source) DO UPDATE SET last_updated_at = excluded.last_updated_at, "
                             "run_id = excluded.run_id", (source, newest, run_id))
        result.watermarks = {r[0]: r[1] for r in conn.execute("SELECT source, last_updated_at FROM etl_watermark")}

        _write_run_log(conn, result)          # visible to the reconciliation checks inside the transaction
        result.checks = dq.run_checks(conn, run_id, dq.load_definitions(checks_file))
        failed = dq.blocking_failures(result.checks)
        if failed:
            raise DataTestsFailed(f"{len(failed)} data test(s) failed: " + "; ".join(c.name for c in failed))
        result.status = "success"
        result.message = (f"loaded {result.orders['inserted']:,} new and {result.orders['updated']:,} corrected "
                          "order lines")
        _write_run_log(conn, result)
        dq.save_results(conn, run_id, result.checks)
        conn.execute("COMMIT")
    except Exception as exc:  # roll back everything the run changed, then record the failure
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        result.status = "failed"
        result.message = f"{type(exc).__name__}: {exc} (all changes rolled back)"
        result.watermarks = {r[0]: r[1] for r in conn.execute("SELECT source, last_updated_at FROM etl_watermark")} \
            if _table_exists(conn, "etl_watermark") else {}
        conn.execute("BEGIN")
        _write_run_log(conn, result)
        if result.checks:
            dq.save_results(conn, run_id, result.checks)
        conn.execute("COMMIT")
        if not isinstance(exc, DataTestsFailed):
            conn.close()
            raise
    conn.close()
    return result


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None

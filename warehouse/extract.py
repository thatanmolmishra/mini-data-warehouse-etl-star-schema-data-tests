"""Extract: read the raw CSV exports and land new rows in the staging tables.

Only rows whose ``updated_at`` is newer than the source's watermark (and not after the
optional cutoff) are staged. Staging holds the current batch only and keeps every value as
the original text, so a rejected row can be stored exactly as it arrived.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from warehouse.clean import parse_timestamp
from warehouse.config import RAW_COLUMNS, SOURCES
from warehouse.db import py_records


class SourceSchemaError(ValueError):
    """Raised when an export is missing an expected column."""


def source_files(raw_dir: Path, source: str) -> list[Path]:
    if source == "orders":
        return sorted((raw_dir / "orders").glob("orders_*.csv"))
    path = raw_dir / f"{source}.csv"
    return [path] if path.exists() else []


def read_source(raw_dir: Path, source: str) -> pd.DataFrame:
    """Read every file of one source as text (no type guessing, blanks stay blank)."""
    expected = RAW_COLUMNS[source]
    frames = []
    for path in source_files(raw_dir, source):
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
        missing = [c for c in expected if c not in df.columns]
        if missing:
            raise SourceSchemaError(f"{path.name}: missing column(s) {missing}")
        df = df[expected].copy()
        df["_source_file"] = path.name
        frames.append(df)
    if not frames:
        raise FileNotFoundError(f"no export files found for source '{source}' in {raw_dir}")
    return pd.concat(frames, ignore_index=True)


def select_new_rows(df: pd.DataFrame, watermark: str | None, cutoff: str | None) -> pd.DataFrame:
    """Rows newer than the watermark and not after the cutoff.

    Rows whose ``updated_at`` cannot be parsed are only taken on a first load (no watermark),
    where the transform step rejects them with a clear reason.
    """
    ts = df["updated_at"].map(parse_timestamp)
    keep = pd.Series(True, index=df.index)
    if watermark is not None:
        keep &= ts.notna() & (ts > watermark)
    if cutoff is not None:
        keep &= ts.isna() | (ts <= cutoff)
    return df[keep].reset_index(drop=True)


def stage(conn: sqlite3.Connection, raw_dir: Path, run_id: int, watermarks: dict[str, str],
          cutoff: str | None) -> dict[str, pd.DataFrame]:
    """Truncate staging, then insert the new rows of every source. Returns the staged frames."""
    staged: dict[str, pd.DataFrame] = {}
    for source in SOURCES:
        conn.execute(f"DELETE FROM stg_{source}")
        df = select_new_rows(read_source(raw_dir, source), watermarks.get(source), cutoff)
        df["_run_id"] = run_id
        cols = RAW_COLUMNS[source] + ["_source_file", "_run_id"]
        placeholders = ", ".join("?" for _ in cols)
        conn.executemany(f"INSERT INTO stg_{source} ({', '.join(cols)}) VALUES ({placeholders})",
                         py_records(df, cols))
        staged[source] = df
    return staged

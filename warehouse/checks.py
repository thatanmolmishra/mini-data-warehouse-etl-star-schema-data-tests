"""Declarative data-quality checks.

Checks are defined in ``checks.json`` (dbt-style test types). Each one is compiled to a SQL
query that returns the number of failing rows. A check passes when that number is 0.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from warehouse.config import CHECKS_FILE

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class CheckResult:
    name: str
    check_type: str
    severity: str
    failing_rows: int

    @property
    def passed(self) -> bool:
        return self.failing_rows == 0


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"invalid identifier in check definition: {name!r}")
    return name


def _quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def expand(definition: dict) -> list[dict]:
    """A not_null check over several columns becomes one check per column."""
    if definition["type"] == "not_null" and "columns" in definition:
        return [{**definition, "column": c, "columns": None} for c in definition["columns"]]
    return [definition]


def compile_check(check: dict) -> tuple[str, str]:
    """Return (name, SQL returning the failing-row count) for one check definition."""
    kind = check["type"]
    table = _ident(check["table"]) if "table" in check else None
    if kind == "not_null":
        col = _ident(check["column"])
        return check.get("name") or f"{table}.{col} not null", f"SELECT COUNT(*) FROM {table} WHERE {col} IS NULL"
    if kind == "unique":
        cols = ", ".join(_ident(c) for c in check["columns"])
        return (check.get("name") or f"{table} unique ({cols})",
                f"SELECT COALESCE(SUM(n - 1), 0) FROM (SELECT COUNT(*) AS n FROM {table} GROUP BY {cols} HAVING n > 1)")
    if kind == "relationships":
        col = _ident(check["column"])
        parent, parent_col = (_ident(p) for p in check["to"].split("."))
        return (check.get("name") or f"{table}.{col} -> {parent}.{parent_col}",
                f"SELECT COUNT(*) FROM {table} c LEFT JOIN {parent} p ON c.{col} = p.{parent_col} "
                f"WHERE c.{col} IS NOT NULL AND p.{parent_col} IS NULL")
    if kind == "accepted_values":
        col = _ident(check["column"])
        values = ", ".join(_quote(v) for v in check["values"])
        return (check.get("name") or f"{table}.{col} in accepted values",
                f"SELECT COUNT(*) FROM {table} WHERE {col} IS NOT NULL AND {col} NOT IN ({values})")
    if kind == "expression_is_true":
        return (check.get("name") or f"{table}: {check['expression']}",
                f"SELECT COUNT(*) FROM {table} WHERE NOT ({check['expression']})")
    if kind == "reconciliation":
        return check["name"], f"SELECT ABS(COALESCE(({check['left']}), 0) - COALESCE(({check['right']}), 0))"
    if kind == "custom_sql":
        return check["name"], check["sql"]
    raise ValueError(f"unknown check type: {kind}")


def load_definitions(path: Path = CHECKS_FILE) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [c for d in data["checks"] for c in expand(d)]


def run_checks(conn: sqlite3.Connection, run_id: int | None, definitions: list[dict] | None = None) -> list[CheckResult]:
    """Run every check; ``run_id`` is bound to ``:run_id`` in checks that use it."""
    definitions = load_definitions() if definitions is None else definitions
    results = []
    for check in definitions:
        name, sql = compile_check(check)
        row = conn.execute(sql, {"run_id": run_id} if ":run_id" in sql else {}).fetchone()
        failing = int(round(float(row[0]))) if row and row[0] is not None else 0
        results.append(CheckResult(name, check["type"], check.get("severity", "error"), failing))
    return results


def save_results(conn: sqlite3.Connection, run_id: int | None, results: list[CheckResult]) -> None:
    now = datetime.now().isoformat(sep=" ", timespec="seconds")
    conn.executemany(
        "INSERT INTO etl_check_results (run_id, check_name, check_type, severity, status, failing_rows, checked_at) "
        "VALUES (?,?,?,?,?,?,?)",
        [(run_id, r.name, r.check_type, r.severity, "pass" if r.passed else "fail", r.failing_rows, now) for r in results])


def blocking_failures(results: list[CheckResult]) -> list[CheckResult]:
    return [r for r in results if not r.passed and r.severity == "error"]

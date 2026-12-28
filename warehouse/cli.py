"""Command line interface.

    python -m warehouse run --full [--as-of YYYY-MM-DD]
    python -m warehouse run --incremental [--as-of YYYY-MM-DD]
    python -m warehouse checks
    python -m warehouse report
    python -m warehouse history
    python -m warehouse diagram
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from rich import box
from rich.console import Console
from rich.table import Table

from warehouse import checks as dq
from warehouse.config import DEFAULT_DB, DEFAULT_RAW, DEFAULT_REPORTS, PROJECT_ROOT
from warehouse.db import connect, create_schema, query_df, scalar
from warehouse.diagram import draw_star_schema
from warehouse.pipeline import run_pipeline
from warehouse.report import run_analytics, write_report

console = Console(width=int(os.environ.get("COLUMNS", "112")))


def _status(text: str) -> str:
    colour = {"success": "green", "pass": "green", "failed": "red", "fail": "red", "warn": "yellow"}.get(text, "white")
    return f"[bold {colour}]{text}[/]"


def checks_table(results: list[dq.CheckResult], title: str) -> Table:
    t = Table(title=title, title_justify="left")
    t.add_column("Check", no_wrap=True)
    t.add_column("Type", no_wrap=True)
    t.add_column("Severity")
    t.add_column("Failing", justify="right")
    t.add_column("Result")
    for r in results:
        label = "pass" if r.passed else ("fail" if r.severity == "error" else "warn")
        t.add_row(r.name, r.check_type, r.severity, f"{r.failing_rows:,}", _status(label))
    return t


def cmd_run(args) -> int:
    mode = "full" if args.full else "incremental"
    result = run_pipeline(args.db, args.raw, mode, args.as_of)
    cutoff = result.cutoff or "none (all rows)"
    console.rule(f"[bold]Run #{result.run_id} - {mode} load - cutoff {cutoff}")
    t = Table(title="Rows by source", title_justify="left")
    for col in ("Source", "Extracted", "Exact dups", "Superseded", "Rejected", "Inserted", "Updated", "Stale"):
        t.add_column(col, justify="left" if col == "Source" else "right")
    for source in ("stores", "products", "customers", "orders"):
        s = result.sources.get(source, {})
        updated = f"{s.get('updated', 0):,}"
        if s.get("new_versions"):
            updated += f" ({s['new_versions']} SCD2)"
        t.add_row(source, *(f"{s.get(k, 0):,}" for k in ("extracted", "duplicates", "superseded", "rejected", "inserted")),
                  updated, f"{s.get('stale', 0):,}")
    console.print(t)
    conn = connect(args.db)
    reasons = query_df(conn, "SELECT source, reason, COUNT(*) AS n FROM etl_rejected_rows WHERE run_id = ? "
                             "GROUP BY source, reason ORDER BY n DESC", (result.run_id,))
    if not reasons.empty:
        rt = Table(title="Quarantined to etl_rejected_rows", title_justify="left")
        rt.add_column("Source")
        rt.add_column("Reason")
        rt.add_column("Rows", justify="right")
        for r in reasons.itertuples(index=False):
            rt.add_row(r.source, r.reason, f"{r.n:,}")
        console.print(rt)
    if result.watermarks:
        order = ("stores", "products", "customers", "orders")
        console.print("Watermarks: " +
                      " | ".join(f"{k} {result.watermarks[k][:10]}" for k in order if k in result.watermarks))
    passed = sum(c.passed for c in result.checks)
    warns = sum((not c.passed) and c.severity == "warn" for c in result.checks)
    console.print(f"Data tests: {passed}/{len(result.checks)} passed" + (f", {warns} warning(s)" if warns else ""))
    if result.status != "success":
        failed = [c for c in result.checks if not c.passed]
        if failed:
            console.print(checks_table(failed, "Failed data tests"))
    fact_rows = scalar(conn, "SELECT COUNT(*) FROM fact_sales") if result.status == "success" else None
    conn.close()
    tail = f" | fact_sales now {fact_rows:,} rows" if fact_rows is not None else ""
    console.print(f"Status: {_status(result.status)} - {result.message}{tail}")
    return 0 if result.status == "success" else 1


def cmd_checks(args) -> int:
    conn = connect(args.db)
    create_schema(conn)
    run_id = scalar(conn, "SELECT MAX(run_id) FROM etl_run_log WHERE status = 'success'")
    results = dq.run_checks(conn, run_id)
    conn.close()
    console.print(checks_table(results, f"Data tests on {Path(args.db).name} (latest successful run #{run_id})"))
    blocking = dq.blocking_failures(results)
    passed = sum(r.passed for r in results)
    console.print(f"{passed} passed, {len(results) - passed} failed "
                  f"({len(blocking)} blocking). Definitions: warehouse/checks.json")
    return 1 if blocking else 0


def _cell(column: str, value) -> str:
    if isinstance(value, float) and value != value:
        return "-"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.1f}" if column.endswith("_pct") else f"{value:,.0f}"
    return "" if value is None else str(value)


def cmd_report(args) -> int:
    conn = connect(args.db)
    results = run_analytics(conn)
    conn.close()
    for r in results:
        if r.name in args.show.split(","):
            t = Table(title=r.title, title_justify="left")
            for c in r.frame.columns:
                t.add_column(c, justify="right" if r.frame[c].dtype.kind in "if" else "left")
            for row in r.frame.itertuples(index=False):
                t.add_row(*(_cell(c, v) for c, v in zip(r.frame.columns, row)))
            console.print(t)
    path = write_report(results, Path(args.out))
    console.print(f"Wrote {len(results)} query results (CSV), the chart and {path.relative_to(PROJECT_ROOT) if path.is_relative_to(PROJECT_ROOT) else path}")
    return 0


def cmd_history(args) -> int:
    conn = connect(args.db)
    log = query_df(conn, "SELECT run_id, mode, status, cutoff, rows_extracted, rows_duplicate, rows_superseded, "
                         "rows_rejected, rows_inserted, rows_updated, checks_passed, checks_failed FROM etl_run_log "
                         "ORDER BY run_id")
    conn.close()
    t = Table(title="etl_run_log (order lines per run)", title_justify="left", box=box.SIMPLE_HEAVY, pad_edge=False)
    for col in ("Run", "Mode", "Status", "Cutoff", "Extracted", "Deduped", "Rejected", "Inserted",
                "Updated", "Tests"):
        t.add_column(col, justify="left" if col in ("Mode", "Status", "Cutoff") else "right", no_wrap=True,
                     min_width=len(col))
    for r in log.itertuples(index=False):
        t.add_row(str(r.run_id), r.mode, _status(r.status), r.cutoff[:10] if isinstance(r.cutoff, str) else "-",
                  f"{r.rows_extracted:,}", f"{r.rows_duplicate + r.rows_superseded:,}", f"{r.rows_rejected:,}",
                  f"{r.rows_inserted:,}", f"{r.rows_updated:,}", f"{r.checks_passed}/{r.checks_passed + r.checks_failed}")
    console.print(t)
    return 0


def cmd_diagram(args) -> int:
    path = draw_star_schema(Path(args.out))
    console.print(f"Wrote {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="warehouse", description="Mini data warehouse: ETL, star schema, data tests")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite file (default: warehouse.db)")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="load the warehouse")
    mode = run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--full", action="store_true", help="rebuild everything from the exports")
    mode.add_argument("--incremental", action="store_true", help="load rows newer than the watermarks")
    run.add_argument("--as-of", default=None, help="only read rows updated on or before this date (replay history)")
    run.add_argument("--raw", default=str(DEFAULT_RAW), help="folder with the raw CSV exports")
    sub.add_parser("checks", help="run the data tests against the warehouse")
    rep = sub.add_parser("report", help="run sql/analytics/*.sql and write reports/")
    rep.add_argument("--out", default=str(DEFAULT_REPORTS))
    rep.add_argument("--show", default="01_monthly_revenue,02_top_products,04_city_revenue_scd2",
                     help="comma-separated query names to print")
    sub.add_parser("history", help="show the run log")
    dia = sub.add_parser("diagram", help="draw the star schema as a PNG")
    dia.add_argument("--out", default="docs/screenshots/star_schema.png")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"run": cmd_run, "checks": cmd_checks, "report": cmd_report, "history": cmd_history,
               "diagram": cmd_diagram}[args.command]
    return handler(args)

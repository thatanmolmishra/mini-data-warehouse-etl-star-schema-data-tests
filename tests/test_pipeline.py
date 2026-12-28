import shutil
import sqlite3

import pandas as pd
import pytest

from warehouse import checks as dq
from warehouse.extract import SourceSchemaError
from warehouse.pipeline import run_pipeline
from warehouse.report import run_analytics


def reasons(db, run_id=None):
    conn = sqlite3.connect(db)
    sql = "SELECT source, reason, COUNT(*) FROM etl_rejected_rows" + (" WHERE run_id = ?" if run_id else "") + \
          " GROUP BY source, reason"
    out = {(s, r): n for s, r, n in conn.execute(sql, (run_id,) if run_id else ())}
    conn.close()
    return out


def test_full_load_quarantines_exactly_the_injected_problems(full_db, injected):
    db, result = full_db
    assert result.status == "success"
    got = reasons(db)
    assert got[("orders", "missing customer_id")] == injected["order_null_customer"]
    assert got[("orders", "missing product_id")] == injected["order_null_product"]
    assert got[("orders", "non-positive quantity")] == injected["order_negative_quantity"]
    assert got[("orders", "unknown product_id (not in dim_product)")] == injected["order_unknown_product"]
    assert got[("customers", "missing customer_id")] == injected["customer_null_keys"]
    o = result.orders
    assert o["duplicates"] == injected["order_exact_duplicates"]
    assert o["superseded"] == injected["order_corrected_resends"]
    assert o["extracted"] == o["duplicates"] + o["superseded"] + o["rejected"] + o["inserted"] + o["updated"] + o["stale"]


def test_all_data_tests_pass_after_full_load(full_db):
    _, result = full_db
    assert result.checks and all(c.passed for c in result.checks)


def test_scd2_keeps_city_history_and_facts_use_the_version_valid_on_the_order_date(full_db, injected):
    db, _ = full_db
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM dim_customer WHERE version > 1").fetchone()[0] == injected["customer_city_changes"]
    # every fact points at the customer version whose window contains the order date
    bad = conn.execute("""
        SELECT COUNT(*) FROM fact_sales f
        JOIN dim_customer c ON c.customer_key = f.customer_key
        JOIN dim_date d ON d.date_key = f.date_key
        WHERE d.full_date NOT BETWEEN c.valid_from AND c.valid_to""").fetchone()[0]
    assert bad == 0
    # at least some movers have orders on both their old and new version
    movers = conn.execute("""
        SELECT COUNT(*) FROM (SELECT c.customer_id FROM fact_sales f JOIN dim_customer c USING (customer_key)
                              GROUP BY c.customer_id HAVING COUNT(DISTINCT c.customer_key) > 1)""").fetchone()[0]
    conn.close()
    assert movers > 20


def test_full_vs_incremental_give_the_same_warehouse(raw_dir, full_db, tmp_path):
    full, _ = full_db
    inc = tmp_path / "inc.db"
    runs = [run_pipeline(inc, raw_dir, "full", as_of="2026-05-31"),
            run_pipeline(inc, raw_dir, "incremental", as_of="2026-09-15"),
            run_pipeline(inc, raw_dir, "incremental")]
    assert [r.status for r in runs] == ["success"] * 3
    assert runs[1].orders["updated"] > 0          # corrections arriving in a later batch update loaded lines
    q = """SELECT f.order_id, f.line_no, f.quantity, f.net_amount, c.customer_id, c.city, p.product_id, s.store_id
           FROM fact_sales f JOIN dim_customer c USING (customer_key) JOIN dim_product p USING (product_key)
           JOIN dim_store s USING (store_key) ORDER BY 1, 2"""
    a = sqlite3.connect(full).execute(q).fetchall()
    b = sqlite3.connect(inc).execute(q).fetchall()
    assert len(a) > 10_000 and a == b
    # a rerun with nothing new is a no-op
    again = run_pipeline(inc, raw_dir, "incremental")
    assert again.status == "success" and again.orders["extracted"] == 0


def test_failing_data_test_rolls_back_the_whole_run(raw_dir, tmp_path):
    db = tmp_path / "rollback.db"
    first = run_pipeline(db, raw_dir, "full", as_of="2026-06-30")
    conn = sqlite3.connect(db)
    before = conn.execute("SELECT COUNT(*) FROM fact_sales").fetchone()[0]
    wm_before = dict(conn.execute("SELECT source, last_updated_at FROM etl_watermark").fetchall())
    conn.close()

    bad_checks = tmp_path / "checks.json"
    bad_checks.write_text('{"checks": [{"type": "custom_sql", "name": "always fails", "sql": "SELECT 7"}]}')
    failed = run_pipeline(db, raw_dir, "incremental", checks_file=bad_checks)
    assert failed.status == "failed" and "rolled back" in failed.message

    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM fact_sales").fetchone()[0] == before
    assert dict(conn.execute("SELECT source, last_updated_at FROM etl_watermark").fetchall()) == wm_before
    log = conn.execute("SELECT status, checks_failed FROM etl_run_log WHERE run_id = ?", (failed.run_id,)).fetchone()
    assert log == ("failed", 1)
    assert conn.execute("SELECT COUNT(*) FROM etl_rejected_rows WHERE run_id = ?", (failed.run_id,)).fetchone()[0] == 0
    conn.close()

    retry = run_pipeline(db, raw_dir, "incremental")
    assert first.status == retry.status == "success" and retry.orders["inserted"] > 0


def test_checks_catch_broken_referential_integrity_and_reconciliation(full_db, tmp_path):
    db = tmp_path / "broken.db"
    shutil.copy(full_db[0], db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO fact_sales (order_id, line_no, date_key, customer_key, product_key, store_key, "
                 "payment_method, quantity, unit_price, discount_pct, gross_amount, discount_amount, net_amount) "
                 "VALUES ('OX', 1, 20260101, 999999, 1, 1, 'Barter', 1, 10, 0, 10, 0, 10)")
    results = {r.name: r for r in dq.run_checks(conn, run_id=1)}
    conn.close()
    assert not results["fact_sales.customer_key -> dim_customer.customer_key"].passed
    assert not results["fact_sales.payment_method in accepted values"].passed
    assert not results["fact rows = inserted since full load"].passed
    assert results["fact_sales.product_key -> dim_product.product_key"].passed


def test_missing_source_column_fails_the_run_cleanly(raw_dir, tmp_path):
    broken = tmp_path / "raw"
    shutil.copytree(raw_dir, broken)
    stores = pd.read_csv(broken / "stores.csv", dtype=str).drop(columns=["city"])
    stores.to_csv(broken / "stores.csv", index=False)
    db = tmp_path / "schema.db"
    with pytest.raises(SourceSchemaError):
        run_pipeline(db, broken, "full")
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT status FROM etl_run_log").fetchone()[0] == "failed"
    conn.close()


def test_analytics_queries_agree_with_the_fact_table(full_db):
    db, _ = full_db
    conn = sqlite3.connect(db)
    results = {r.name: r.frame for r in run_analytics(conn)}
    total = conn.execute("SELECT SUM(net_amount) FROM fact_sales").fetchone()[0]
    conn.close()
    assert set(results) == {"01_monthly_revenue", "02_top_products", "03_customer_cohorts",
                            "04_city_revenue_scd2", "05_payment_mix"}
    assert results["01_monthly_revenue"]["net_revenue_inr"].sum() == pytest.approx(total, abs=12)
    scd2 = results["04_city_revenue_scd2"]
    assert scd2["revenue_city_at_order_inr"].sum() == pytest.approx(scd2["revenue_current_city_inr"].sum(), abs=12)
    assert len(results["02_top_products"]) == 10

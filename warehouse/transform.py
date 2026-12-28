"""Transform: clean, deduplicate and validate staged rows.

Every function returns the clean rows plus a list of rejects. A reject keeps the original
staged record (as JSON) and one human-readable reason, so nothing disappears silently.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from warehouse.clean import (blank_to_none, canonical_city, canonical_id, canonical_payment, canonical_segment,
                             parse_date, parse_int, parse_money, parse_timestamp, tidy_name)
from warehouse.config import RAW_COLUMNS


@dataclass
class TransformResult:
    clean: pd.DataFrame
    rejects: list[dict] = field(default_factory=list)
    duplicates: int = 0
    superseded: int = 0


def make_rejects(rows: pd.DataFrame, source: str, key_cols: list[str], reason: str) -> list[dict]:
    """Build quarantine records for ``rows`` (staged text columns are kept as they arrived)."""
    raw_cols = RAW_COLUMNS[source] + ["_source_file"]
    out = []
    for rec in rows[raw_cols].to_dict("records"):
        key = "|".join(str(rec.get(c, "")).strip() for c in key_cols)
        out.append({"source": source, "natural_key": key or None, "reason": reason,
                    "raw_record": json.dumps(rec, ensure_ascii=False)})
    return out


def drop_exact_duplicates(df: pd.DataFrame, source: str) -> tuple[pd.DataFrame, int]:
    """Remove rows that are byte-for-byte repeats of an earlier row (file name ignored)."""
    dup = df.duplicated(subset=RAW_COLUMNS[source], keep="first")
    return df[~dup].copy(), int(dup.sum())


def apply_rules(df: pd.DataFrame, rules: list[tuple[str, pd.Series]], source: str,
                key_cols: list[str]) -> tuple[pd.DataFrame, list[dict]]:
    """Apply ``(reason, failing_mask)`` rules in order; a row gets the first reason it fails."""
    rejects: list[dict] = []
    remaining = pd.Series(True, index=df.index)
    for reason, failing in rules:
        hit = remaining & failing.reindex(df.index, fill_value=False)
        if hit.any():
            rejects += make_rejects(df[hit], source, key_cols, reason)
        remaining &= ~hit
    return df[remaining].copy(), rejects


# ------------------------------------------------------------------ dimensions
def transform_stores(stg: pd.DataFrame) -> TransformResult:
    df, dups = drop_exact_duplicates(stg, "stores")
    df["store_id_c"] = df["store_id"].map(canonical_id)
    df["ts"] = df["updated_at"].map(parse_timestamp)
    df["opened"] = df["opened_date"].map(parse_date)
    df, rejects = apply_rules(df, [
        ("missing store_id", df["store_id_c"].isna()),
        ("unparseable updated_at", df["ts"].isna()),
    ], "stores", ["store_id"])
    clean = pd.DataFrame({
        "store_id": df["store_id_c"],
        "store_name": df["store_name"].map(tidy_name),
        "city": df["city"].map(tidy_name),
        "region": df["region"].map(tidy_name),
        "store_format": df["format"].map(tidy_name),
        "opened_date": df["opened"],
        "updated_at": df["ts"],
    }).sort_values(["store_id", "updated_at"])
    return TransformResult(clean.reset_index(drop=True), rejects, dups)


def transform_products(stg: pd.DataFrame) -> TransformResult:
    df, dups = drop_exact_duplicates(stg, "products")
    df["product_id_c"] = df["product_id"].map(canonical_id)
    df["ts"] = df["updated_at"].map(parse_timestamp)
    df["price"] = df["list_price"].map(parse_money)
    df, rejects = apply_rules(df, [
        ("missing product_id", df["product_id_c"].isna()),
        ("unparseable updated_at", df["ts"].isna()),
        ("invalid list_price", df["price"].isna() | (df["price"] < 0)),
    ], "products", ["product_id"])
    clean = pd.DataFrame({
        "product_id": df["product_id_c"],
        "product_name": df["product_name"].map(tidy_name),
        "category": df["category"].map(blank_to_none),
        "brand": df["brand"].map(tidy_name),
        "list_price": df["price"].astype(float),
        "updated_at": df["ts"],
    }).sort_values(["product_id", "updated_at"])
    return TransformResult(clean.reset_index(drop=True), rejects, dups)


def transform_customers(stg: pd.DataFrame) -> TransformResult:
    df, dups = drop_exact_duplicates(stg, "customers")
    df["customer_id_c"] = df["customer_id"].map(canonical_id)
    df["ts"] = df["updated_at"].map(parse_timestamp)
    df["city_c"] = df["city"].map(canonical_city)
    df["segment_c"] = df["segment"].map(canonical_segment)
    df["signup"] = df["signup_date"].map(parse_date)
    df, rejects = apply_rules(df, [
        ("missing customer_id", df["customer_id_c"].isna()),
        ("unparseable updated_at", df["ts"].isna()),
        ("city not in reference list", df["city_c"].isna()),
        ("unknown segment", df["segment_c"].isna()),
        ("unparseable signup_date", df["signup"].isna()),
    ], "customers", ["customer_id"])
    clean = pd.DataFrame({
        "customer_id": df["customer_id_c"],
        "full_name": df["full_name"].map(tidy_name),
        "email": df["email"].map(lambda v: None if blank_to_none(v) is None else blank_to_none(v).lower()),
        "city": df["city_c"],
        "segment": df["segment_c"],
        "signup_date": df["signup"],
        "updated_at": df["ts"],
    }).sort_values(["customer_id", "updated_at"])
    return TransformResult(clean.reset_index(drop=True), rejects, dups)


# ------------------------------------------------------------------ facts
def transform_orders(stg: pd.DataFrame) -> TransformResult:
    """Clean order lines. Surrogate-key lookups happen later, in the load step."""
    df, dups = drop_exact_duplicates(stg, "orders")
    df["order_id_c"] = df["order_id"].map(canonical_id)
    df["line"] = df["line_no"].map(parse_int)
    df["ts"] = df["updated_at"].map(parse_timestamp)
    key_cols = ["order_id", "line_no"]

    df, rejects = apply_rules(df, [
        ("missing order_id or line_no", df["order_id_c"].isna() | df["line"].isna()),
        ("unparseable updated_at", df["ts"].isna()),
    ], "orders", key_cols)

    # A corrected line is re-sent with the same key and a later updated_at: keep the latest.
    df = df.sort_values(["order_id_c", "line", "ts"], kind="stable")
    latest = ~df.duplicated(subset=["order_id_c", "line"], keep="last")
    superseded = int((~latest).sum())
    df = df[latest].copy()

    df["customer_id_c"] = df["customer_id"].map(canonical_id)
    df["product_id_c"] = df["product_id"].map(canonical_id)
    df["store_id_c"] = df["store_id"].map(canonical_id)
    df["date"] = df["order_date"].map(parse_date)
    df["qty"] = df["quantity"].map(parse_int)
    df["price"] = df["unit_price"].map(parse_money)
    df["disc"] = df["discount_pct"].map(parse_money)
    df["payment"] = df["payment_method"].map(canonical_payment)
    qty = pd.to_numeric(df["qty"], errors="coerce")
    disc = pd.to_numeric(df["disc"], errors="coerce")
    price = pd.to_numeric(df["price"], errors="coerce")

    df, more = apply_rules(df, [
        ("missing customer_id", df["customer_id_c"].isna()),
        ("missing product_id", df["product_id_c"].isna()),
        ("missing store_id", df["store_id_c"].isna()),
        ("unparseable order_date", df["date"].isna()),
        ("non-numeric quantity", qty.isna()),
        ("non-positive quantity", qty <= 0),
        ("invalid unit_price", price.isna() | (price < 0)),
        ("discount_pct outside 0-100", disc.isna() | (disc < 0) | (disc > 100)),
        ("unknown payment_method", df["payment"].isna()),
    ], "orders", key_cols)
    rejects += more

    quantity = df["qty"].astype("int64")
    unit_price = df["price"].astype(float)
    discount_pct = df["disc"].astype(float)
    gross = np.round(quantity * unit_price, 2)
    discount = np.round(gross * discount_pct / 100.0, 2)
    clean = pd.DataFrame({
        "order_id": df["order_id_c"],
        "line_no": df["line"].astype("int64"),
        "order_date": df["date"],
        "customer_id": df["customer_id_c"],
        "product_id": df["product_id_c"],
        "store_id": df["store_id_c"],
        "payment_method": df["payment"],
        "quantity": quantity,
        "unit_price": unit_price,
        "discount_pct": discount_pct,
        "gross_amount": gross,
        "discount_amount": discount,
        "net_amount": np.round(gross - discount, 2),
        "updated_at": df["ts"],
        # original staged text, kept so a later lookup failure can still quarantine the raw row
        **{f"_raw_{c}": df[c] for c in RAW_COLUMNS["orders"] + ["_source_file"]},
    })
    return TransformResult(clean.reset_index(drop=True), rejects, dups, superseded)

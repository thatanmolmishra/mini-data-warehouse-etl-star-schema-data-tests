-- Mini data warehouse DDL (SQLite). Idempotent: safe to run on every start.
-- Layers: stg_* (raw text, current batch only) -> dim_* / fact_sales (star schema) + etl_* (operations).

-- ---------------------------------------------------------------- staging
-- Every column is TEXT exactly as exported, so nothing is lost before cleaning.
CREATE TABLE IF NOT EXISTS stg_orders (
    order_id TEXT, line_no TEXT, order_date TEXT, customer_id TEXT, product_id TEXT, store_id TEXT,
    quantity TEXT, unit_price TEXT, discount_pct TEXT, payment_method TEXT, updated_at TEXT,
    _source_file TEXT, _run_id INTEGER
);
CREATE TABLE IF NOT EXISTS stg_customers (
    customer_id TEXT, full_name TEXT, email TEXT, city TEXT, segment TEXT, signup_date TEXT, updated_at TEXT,
    _source_file TEXT, _run_id INTEGER
);
CREATE TABLE IF NOT EXISTS stg_products (
    product_id TEXT, product_name TEXT, category TEXT, brand TEXT, list_price TEXT, updated_at TEXT,
    _source_file TEXT, _run_id INTEGER
);
CREATE TABLE IF NOT EXISTS stg_stores (
    store_id TEXT, store_name TEXT, city TEXT, region TEXT, format TEXT, opened_date TEXT, updated_at TEXT,
    _source_file TEXT, _run_id INTEGER
);

-- ---------------------------------------------------------------- dimensions
CREATE TABLE IF NOT EXISTS dim_date (
    date_key       INTEGER PRIMARY KEY,          -- YYYYMMDD
    full_date      TEXT NOT NULL UNIQUE,
    day_of_month   INTEGER NOT NULL,
    month          INTEGER NOT NULL,
    month_name     TEXT NOT NULL,
    quarter        INTEGER NOT NULL,
    year           INTEGER NOT NULL,
    year_month     TEXT NOT NULL,                -- YYYY-MM
    day_name       TEXT NOT NULL,
    is_weekend     INTEGER NOT NULL,
    fiscal_year    TEXT NOT NULL,                -- Indian FY (April-March), e.g. FY2026-27
    fiscal_quarter INTEGER NOT NULL
);

-- SCD Type 2 on city: one row per customer per period; history kept, surrogate key per version.
CREATE TABLE IF NOT EXISTS dim_customer (
    customer_key      INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id       TEXT NOT NULL,             -- business key
    full_name         TEXT,
    email             TEXT,
    city              TEXT,
    segment           TEXT,
    signup_date       TEXT,
    valid_from        TEXT NOT NULL,
    valid_to          TEXT NOT NULL,
    is_current        INTEGER NOT NULL,
    version           INTEGER NOT NULL,
    source_updated_at TEXT,
    UNIQUE (customer_id, version)
);
CREATE INDEX IF NOT EXISTS ix_dim_customer_bk ON dim_customer (customer_id, valid_from);

-- SCD Type 1: latest attributes overwrite.
CREATE TABLE IF NOT EXISTS dim_product (
    product_key       INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id        TEXT NOT NULL UNIQUE,
    product_name      TEXT,
    category          TEXT,
    brand             TEXT,
    list_price        REAL,
    source_updated_at TEXT
);

CREATE TABLE IF NOT EXISTS dim_store (
    store_key         INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id          TEXT NOT NULL UNIQUE,
    store_name        TEXT,
    city              TEXT,
    region            TEXT,
    store_format      TEXT,
    opened_date       TEXT,
    source_updated_at TEXT
);

-- ---------------------------------------------------------------- fact
-- Grain: one order line. Foreign keys are documented but not enforced by SQLite (as in most
-- cloud warehouses); referential integrity is verified by the data tests instead.
CREATE TABLE IF NOT EXISTS fact_sales (
    sales_key         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id          TEXT NOT NULL,             -- degenerate dimension
    line_no           INTEGER NOT NULL,
    date_key          INTEGER REFERENCES dim_date (date_key),
    customer_key      INTEGER REFERENCES dim_customer (customer_key),
    product_key       INTEGER REFERENCES dim_product (product_key),
    store_key         INTEGER REFERENCES dim_store (store_key),
    payment_method    TEXT,
    quantity          INTEGER,
    unit_price        REAL,
    discount_pct      REAL,
    gross_amount      REAL,
    discount_amount   REAL,
    net_amount        REAL,
    source_updated_at TEXT,
    run_id            INTEGER,
    UNIQUE (order_id, line_no)
);
CREATE INDEX IF NOT EXISTS ix_fact_sales_date ON fact_sales (date_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_customer ON fact_sales (customer_key);

-- ---------------------------------------------------------------- operations
CREATE TABLE IF NOT EXISTS etl_watermark (
    source          TEXT PRIMARY KEY,
    last_updated_at TEXT NOT NULL,              -- highest source updated_at already loaded
    run_id          INTEGER
);

CREATE TABLE IF NOT EXISTS etl_run_log (
    run_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    mode             TEXT NOT NULL,             -- full | incremental
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    status           TEXT NOT NULL,             -- running | success | failed
    cutoff           TEXT,                      -- only rows with updated_at <= cutoff were read
    rows_extracted   INTEGER DEFAULT 0,         -- order lines read from the exports
    rows_duplicate   INTEGER DEFAULT 0,         -- exact duplicates dropped
    rows_superseded  INTEGER DEFAULT 0,         -- older versions of a line re-sent in the same batch
    rows_rejected    INTEGER DEFAULT 0,         -- sent to etl_rejected_rows
    rows_inserted    INTEGER DEFAULT 0,
    rows_updated     INTEGER DEFAULT 0,         -- corrected lines that replaced a loaded line
    rows_stale       INTEGER DEFAULT 0,         -- older than what is already loaded
    source_stats     TEXT,                      -- JSON per source
    checks_passed    INTEGER DEFAULT 0,
    checks_failed    INTEGER DEFAULT 0,
    message          TEXT
);

CREATE TABLE IF NOT EXISTS etl_rejected_rows (
    reject_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER NOT NULL,
    source       TEXT NOT NULL,
    natural_key  TEXT,
    reason       TEXT NOT NULL,
    raw_record   TEXT NOT NULL                  -- JSON of the staged row
);

CREATE TABLE IF NOT EXISTS etl_check_results (
    run_id       INTEGER,
    check_name   TEXT NOT NULL,
    check_type   TEXT NOT NULL,
    severity     TEXT NOT NULL,
    status       TEXT NOT NULL,                 -- pass | fail
    failing_rows INTEGER NOT NULL,
    checked_at   TEXT NOT NULL
);

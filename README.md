# Mini Data Warehouse (ETL, Star Schema, Data Tests)

A small but complete batch data warehouse in Python and SQLite: it takes **messy CSV exports** from an Indian omnichannel retailer, lands them in staging, cleans and deduplicates them, and loads a **star schema** (with an SCD Type 2 customer dimension) through **incremental, watermark-based loads** that are protected by **declarative data tests** and roll back when a test fails.

![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green) ![SQLite](https://img.shields.io/badge/warehouse-SQLite-lightgrey)

![Star schema](docs/screenshots/star_schema.png)

## Why this project

Most analytics problems start as data problems: the same order exported twice, a date written three different ways, a product id that does not exist yet, a customer who moved from Pune to Delhi and suddenly "takes" all their old revenue with them. Dashboards built straight on such exports are wrong in ways nobody notices. This project shows the engineering in between: a repeatable ETL that keeps history, never silently drops a row, reconciles its own counts, and refuses to publish data that fails its tests.

## Features

- **Extract to staging**: every export is landed as raw text in `stg_*` tables with the source file name and run id, so a bad row can be stored exactly as it arrived.
- **Cleaning**: mixed date formats (`2026-03-05`, `05/03/2026`, `05-Mar-2026`, `2026/03/05`), stray whitespace and ALL-CAPS names, `₹1,299.00` style prices, free-text payment methods (`upi`, `COD`, `NET BANKING`) mapped to a reference list.
- **Deduplication**: exact duplicate rows are dropped; when a corrected order line is re-sent with a later `updated_at`, the latest version wins (also across runs, as an update of the loaded fact row).
- **Quarantine instead of silent drops**: null keys, negative quantities and unknown products go to `etl_rejected_rows` with a reason and the original record as JSON.
- **Star schema** with surrogate keys: `fact_sales` (one row per order line) with `dim_date` (Indian fiscal year), `dim_customer` (**SCD Type 2** on city), `dim_product` and `dim_store` (Type 1).
- **Incremental loads with a watermark** per source (`etl_watermark`), plus `--as-of` to replay history day by day. Late-arriving rows (exported weeks after the order) are picked up and matched to the customer version that was valid on the **order** date.
- **Run log** (`etl_run_log`) with row counts per outcome and per source.
- **26 declarative data tests** in `warehouse/checks.json` (not null, unique, relationships, accepted values, expressions, SCD2 integrity, row-count reconciliation). Any failing `error` test **fails the run and rolls back** the whole load, watermarks included.
- **Analytics SQL** in `sql/analytics/`: monthly revenue, top products with window functions, customer cohorts, SCD2 city attribution and payment mix, exported as CSV, a Markdown report and a chart.
- A star-schema diagram generated from the real DDL.

## Tech stack

| Tool | Why |
|---|---|
| Python 3.10+ | orchestration, cleaning functions, tests |
| SQLite (standard library `sqlite3`) | zero-setup SQL warehouse with transactional DDL, window functions and CTEs; the same SQL ideas carry over to Postgres, BigQuery or Snowflake |
| pandas | vectorised cleaning, deduplication and key lookups on each batch |
| rich | readable run, test and report output in the terminal |
| matplotlib | star-schema diagram and the revenue chart |
| pytest | unit tests for cleaners and end-to-end tests of the pipeline |

No ORM and no framework on purpose: the DDL, checks and analytics are plain SQL you can read.

## Project structure

```
mini-data-warehouse/
├── data/
│   ├── generate_data.py          # seeded generator of messy exports (simulated data)
│   └── raw/                      # customers.csv, products.csv, stores.csv, orders/orders_2026_MM.csv
├── sql/
│   ├── ddl.sql                   # staging, star schema and etl_* tables
│   └── analytics/                # 01_monthly_revenue.sql ... 05_payment_mix.sql
├── warehouse/
│   ├── cli.py                    # python -m warehouse run|checks|report|history|diagram
│   ├── pipeline.py               # one run = extract -> transform -> load -> tests, in one transaction
│   ├── extract.py                # CSV -> staging, watermark filter
│   ├── clean.py                  # pure cleaning functions
│   ├── transform.py              # dedupe, validate, quarantine
│   ├── load.py                   # dim_date, Type 1 dims, SCD2 customer, fact upsert
│   ├── checks.py / checks.json   # declarative data tests
│   ├── report.py                 # analytics runner, Markdown + CSV + chart
│   └── diagram.py                # star schema drawn from the DDL
├── tests/                        # pytest suite
├── docs/screenshots/
├── requirements.txt
└── .github/workflows/ci.yml
```

`warehouse.db` and `reports/` are build outputs and are git-ignored.

## Getting started

```bash
git clone https://github.com/<your-username>/mini-data-warehouse.git
cd mini-data-warehouse
python -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python data/generate_data.py           # optional: the raw exports are already in data/raw
python -m warehouse run --full --as-of 2026-08-31   # build the warehouse as it was on 31 Aug
python -m warehouse run --incremental              # load everything that arrived after that
python -m warehouse checks
python -m warehouse report
```

### Data

**All data is simulated** by `data/generate_data.py` (seed 42): 1,200 customers in 12 Indian cities, 120 products in 5 categories, 10 stores (9 physical + online) and 14,703 exported order lines for January to November 2026, with a festive-season peak in October. The generator injects problems on purpose and writes how many of each to `data/raw/_injected_issues.json`, so the tests can check that the ETL catches exactly those rows.

To load your own exports, keep the same file names and columns (all read as text, `updated_at` as `YYYY-MM-DD HH:MM:SS`):

| File | Columns |
|---|---|
| `stores.csv` | store_id, store_name, city, region, format, opened_date, updated_at |
| `products.csv` | product_id, product_name, category, brand, list_price, updated_at |
| `customers.csv` | customer_id, full_name, email, city, segment, signup_date, updated_at (a city change is a new row with a later `updated_at`) |
| `orders/orders_YYYY_MM.csv` | order_id, line_no, order_date, customer_id, product_id, store_id, quantity, unit_price, discount_pct, payment_method, updated_at |

then run `python -m warehouse run --full --raw path/to/exports`.

## Usage

```bash
python -m warehouse run --full [--as-of YYYY-MM-DD]          # drop and rebuild from the exports
python -m warehouse run --incremental [--as-of YYYY-MM-DD]   # only rows newer than the watermarks
python -m warehouse checks                                   # run the data tests (exit code 1 on failure)
python -m warehouse report                                   # sql/analytics -> reports/*.csv, report.md, chart
python -m warehouse history                                  # etl_run_log
python -m warehouse diagram                                  # redraw docs/screenshots/star_schema.png
python -m warehouse --db other.db run --full                 # any command against another database file
```

A full load up to 31 August followed by an incremental load (real output):

![ETL runs](docs/screenshots/etl_runs.png)

The data tests after the incremental load:

![Data tests](docs/screenshots/data_checks.png)

Part of `python -m warehouse report` (real output):

```
Revenue by customer city: city at the time of the order (SCD2) vs today's city (what a Type 1 dimension would show)
┃ city       ┃ revenue_city_at_order_inr ┃ revenue_current_city_inr ┃ misattributed_by_type1_inr ┃
│ Kolkata    │                 3,820,646 │                3,952,524 │                    131,878 │
│ Jaipur     │                 3,559,527 │                3,465,292 │                    -94,236 │
│ Chandigarh │                 2,711,193 │                2,863,258 │                    152,065 │
...
```

## How it works

**One run, one transaction.** `run_pipeline` writes a `running` row to `etl_run_log`, then opens a transaction and does everything inside it: (for `--full`) drop and recreate the warehouse tables, truncate staging, extract, transform, load, advance the watermarks, update the run log and run the data tests. Only if every `error`-level test passes does it `COMMIT`. Otherwise it rolls back and records the failed run with the failing tests. SQLite supports transactional DDL, so even a failed full rebuild leaves the previous warehouse untouched. DDL is executed statement by statement because `executescript` would commit an open transaction.

**Extract and watermark.** Each source keeps `last_updated_at`. A run reads rows with `watermark < updated_at <= cutoff` (`--as-of` sets the cutoff to 23:59:59 that day) and the watermark moves to the newest `updated_at` it read.

**Transform.** Per source: drop exact duplicates, then (orders) keep the latest version of each `(order_id, line_no)`, then apply validation rules in order. A row that fails gets the first reason it fails and goes to quarantine. Amounts are derived: `gross = quantity x unit_price`, `discount = gross x discount_pct / 100`, `net = gross - discount`.

**Load.**
- `dim_date` is generated for every day of the years seen in the data, with the Indian fiscal year (`FY2026-27`, quarters from April).
- `dim_product` and `dim_store` are SCD Type 1: a newer row overwrites the attributes.
- `dim_customer` is **SCD Type 2 on city**: when a newer row has a different city, the current version is closed on the day before the change (`valid_to`), and a new version opens from the change date with `is_current = 1` and `version + 1`. Name, email and segment are Type 1 corrections applied to all versions. The first version is valid from `1900-01-01`, so every order of a customer finds a version.
- `fact_sales` looks up surrogate keys; the customer key is the version whose `[valid_from, valid_to]` contains the **order date**, which is what makes late-arriving rows land in the right city. Lines are upserted on `(order_id, line_no)`: new lines insert, newer corrections update, older ones are counted as stale. Lines whose product, store or customer is unknown are quarantined.

**Data tests.** Each entry in `checks.json` is compiled to one SQL query that counts failing rows (for example `relationships` becomes a `LEFT JOIN ... WHERE parent IS NULL`). Two reconciliation tests make the pipeline prove its own bookkeeping: every extracted order line must be accounted for as duplicate, superseded, rejected, inserted, updated or stale; and the number of fact rows must equal the lines inserted since the last full load. Foreign keys are declared in the DDL but not enforced by SQLite, as in most cloud warehouses, so referential integrity is a test rather than a constraint.

**Design decision and trade-off.** The watermark is the highest `updated_at` already loaded. That is simple and cheap, but it assumes the source never writes a row with an older `updated_at` after a load has passed that time (clock skew, a backfill with original timestamps). Production pipelines usually re-read a small look-back window and rely on idempotent upserts; here the fact upsert is already idempotent, so adding a look-back is a one-line change, but I kept the strict watermark so the "nothing new" incremental run is visibly a no-op.

## Results

All numbers below come from running the commands above on the included simulated data.

- **Every injected problem was caught, and only those.** A full load of the 14,703 exported order lines dropped 276 exact duplicates, collapsed 140 corrected re-sends to their latest version, quarantined 195 lines (66 missing customer id, 58 non-positive quantity, 37 missing product id, 34 unknown product `P999`) and loaded 14,092 fact rows. These counts match `_injected_issues.json` one for one, which the tests assert.
- **Incremental equals full.** Building the warehouse to 31 August (7,885 lines) and then running one incremental load (6,207 new lines, 3 corrected lines that had already been loaded, 82 quarantined) gives exactly the same `fact_sales` as one full load, row for row; a second incremental run reads 0 rows. A three-step replay is also covered by the tests.
- **SCD2 matters.** 108 customers changed city, so `dim_customer` holds 1,308 versions for 1,200 customers. 573 order lines worth ₹15.75 lakh (4.3% of ₹3.66 crore net revenue) were placed by customers who have since moved; a Type 1 dimension would report them under the new city. Chandigarh, for example, would be overstated by ₹1.52 lakh.
- **Business view** (from `sql/analytics`): 8,458 orders, net revenue ₹3.66 crore; October's festive peak (₹66.5 lakh) is 3.3x January (₹19.9 lakh) while the average order value stays around ₹4,300; UPI is the payment method for about 47% of orders in every fiscal quarter.
- **Safety net.** All 26 data tests pass on the loaded warehouse. A deliberately failing test rolls back an incremental run completely: fact rows, quarantine and watermarks are unchanged and the run log shows `failed`.

![Monthly revenue from the star schema](docs/screenshots/monthly_revenue.png)

## Tests

```bash
pytest -q
```

19 tests (about 10 seconds). They cover the cleaning functions (date formats, money, payment and city mapping, name casing), quarantine counts against the generator's injected-issue counts, run-log reconciliation, SCD2 history and point-in-time lookups, full vs incremental equivalence and the no-op rerun, rollback of a run whose data test fails, detection of a broken foreign key and accepted value, a missing source column failing the run cleanly, and the analytics queries agreeing with the fact table.

## Limitations and next steps

- Single machine and SQLite: fine for millions of rows, not for billions. The same layering maps to dbt + Postgres/BigQuery; porting `sql/` and `checks.json` to dbt models and tests is the natural next step.
- Unknown products are quarantined rather than loaded against an "inferred member" placeholder that is fixed when the product arrives; for a business that must not lose revenue from reports, inferred members are better.
- SCD2 assumes changes arrive in time order. A change that arrives after a later change (out-of-order history) is treated as stale.
- Dates written as `dd/mm/yyyy` are assumed day-first (Indian convention); a US-format source would need its own parser setting.
- No scheduler; a cron job or an Airflow/Prefect task calling `python -m warehouse run --incremental` would be the production wrapper.

## What I learned

- Why staging tables keep everything as text: you can only quarantine a row faithfully if you still have it exactly as it arrived.
- How SCD Type 2 changes reporting: the fact must point at the dimension version valid on the event date, not the current one, or late-arriving rows end up in the wrong city.
- Making a load atomic and idempotent (one transaction, upserts on a natural key, watermarks advanced only on commit) is what makes reruns and incremental loads safe.
- Data tests as code: declarative checks compiled to SQL are easy to review, and reconciliation checks catch the bugs that row-level checks cannot (rows that silently disappear).
- Trade-offs in incremental loading: strict watermark vs look-back window, and why idempotent upserts make the look-back cheap.

## License

MIT, see [LICENSE](LICENSE).

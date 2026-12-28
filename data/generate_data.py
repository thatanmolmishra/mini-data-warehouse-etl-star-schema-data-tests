"""Generate messy raw CSV exports for the mini data warehouse (simulated data, fixed seed).

Writes to data/raw/:
    customers.csv            customer records; a city change is exported as a new row
    products.csv             product catalogue; price changes are exported as new rows
    stores.csv               store list
    orders/orders_2026_MM.csv  order lines, one file per export month

Every file carries an ``updated_at`` timestamp (when the source system last changed the
row). The ETL uses it as the incremental watermark. Real-world problems are injected on
purpose and counted in data/raw/_injected_issues.json so tests can check the ETL:
exact duplicates, re-sent corrected rows, mixed date formats, stray whitespace and case,
null keys, negative quantities, unknown product ids, prices written as "₹1,299.00", and
late-arriving rows (exported weeks after the order date).

Run:  python data/generate_data.py
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

SEED = 42
START = date(2026, 1, 1)
END = date(2026, 11, 30)

CITIES = ["Delhi", "Mumbai", "Bengaluru", "Hyderabad", "Chennai", "Kolkata", "Pune", "Jaipur", "Lucknow", "Chandigarh", "Ahmedabad", "Indore"]
FIRST = ["Aarav", "Diya", "Kabir", "Ananya", "Rohan", "Isha", "Vihaan", "Meera", "Arjun", "Sara", "Aditya", "Riya", "Kunal", "Neha", "Siddharth", "Tanvi", "Yash", "Pooja", "Harsh", "Nisha"]
LAST = ["Sharma", "Verma", "Iyer", "Reddy", "Khan", "Gupta", "Nair", "Singh", "Patel", "Das", "Mehta", "Bose", "Joshi", "Kapoor", "Rao"]
CATEGORIES = {
    "Electronics": (["Wireless Earbuds", "Power Bank 20000mAh", "Smart Watch", "Bluetooth Speaker", "USB-C Charger", "Keyboard"], (499, 6999)),
    "Home & Kitchen": (["Steel Bottle", "Non-stick Pan", "Pressure Cooker 5L", "Dinner Set", "Storage Jar Set", "Mixer Jar"], (249, 3499)),
    "Fashion": (["Cotton Kurta", "Denim Jacket", "Running Shoes", "Saree", "Formal Shirt", "Sneakers"], (399, 4999)),
    "Beauty": (["Sunscreen SPF50", "Face Serum", "Hair Oil", "Lipstick", "Body Lotion", "Shampoo"], (149, 1499)),
    "Books & Stationery": (["Notebook Pack", "Fountain Pen", "Exam Guide", "Novel", "Sketch Book", "Planner 2027"], (99, 899)),
}
BRANDS = ["Nexa", "UrbanLeaf", "Kriti", "BlueOak", "Sahyog", "Zestro", "Monsoon", "Tarang"]
STORES = [
    ("S01", "Connaught Place", "Delhi", "North", "High Street"),
    ("S02", "Phoenix Mall", "Mumbai", "West", "Mall"),
    ("S03", "Indiranagar", "Bengaluru", "South", "High Street"),
    ("S04", "Banjara Hills", "Hyderabad", "South", "High Street"),
    ("S05", "Express Avenue", "Chennai", "South", "Mall"),
    ("S06", "Park Street", "Kolkata", "East", "High Street"),
    ("S07", "Elante Mall", "Chandigarh", "North", "Mall"),
    ("S08", "FC Road", "Pune", "West", "High Street"),
    ("S09", "World Trade Park", "Jaipur", "North", "Mall"),
    ("S10", "Online Store", "Online", "Online", "Online"),
]
PAYMENTS = ["UPI", "Card", "Cash on Delivery", "Wallet", "Net Banking"]
PAYMENT_NOISE = {"UPI": ["UPI", "upi", " UPI ", "Upi"], "Card": ["Card", "CARD", "card "], "Cash on Delivery": ["Cash on Delivery", "COD", "cod"],
                 "Wallet": ["Wallet", "wallet"], "Net Banking": ["Net Banking", "netbanking", "NET BANKING"]}


def fmt_date(d: date, rng: np.random.Generator) -> str:
    """Write a date in one of the formats seen in real exports."""
    r = rng.random()
    if r < 0.70:
        return d.isoformat()                      # 2026-03-05
    if r < 0.85:
        return d.strftime("%d/%m/%Y")             # 05/03/2026
    if r < 0.95:
        return d.strftime("%d-%b-%Y")             # 05-Mar-2026
    return d.strftime("%Y/%m/%d")                 # 2026/03/05


def messy(text: str, rng: np.random.Generator) -> str:
    r = rng.random()
    if r < 0.06:
        return f"  {text} "
    if r < 0.10:
        return text.upper()
    if r < 0.13:
        return text.lower() + " "
    return text


def ts(d: date, rng: np.random.Generator) -> str:
    return (datetime(d.year, d.month, d.day) + timedelta(seconds=int(rng.integers(6 * 3600, 23 * 3600)))).isoformat(sep=" ")


def generate(out_dir: Path, seed: int = SEED, n_customers: int = 1200, n_products: int = 120) -> dict:
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "orders").mkdir(exist_ok=True)
    for old in (out_dir / "orders").glob("*.csv"):
        old.unlink()
    issues: dict[str, int] = {}

    def bump(k: str, n: int = 1) -> None:
        issues[k] = issues.get(k, 0) + n

    # ---------------- stores ----------------
    with open(out_dir / "stores.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["store_id", "store_name", "city", "region", "format", "opened_date", "updated_at"])
        for sid, name, city, region, fmt in STORES:
            opened = date(2018 + int(rng.integers(0, 6)), int(rng.integers(1, 13)), int(rng.integers(1, 28)))
            w.writerow([sid, messy(name, rng), city, region, fmt, fmt_date(opened, rng), "2025-12-01 09:00:00"])

    # ---------------- products (type 1: latest row wins) ----------------
    products = []
    prod_rows = []
    for i in range(n_products):
        cat = list(CATEGORIES)[int(rng.integers(0, len(CATEGORIES)))]
        names, (pmin, pmax) = CATEGORIES[cat]
        pid = f"P{i + 1:03d}"
        price = float(np.round(np.exp(rng.uniform(np.log(pmin), np.log(pmax))) / 10) * 10 - 1)
        brand = BRANDS[int(rng.integers(0, len(BRANDS)))]
        name = f"{brand} {names[int(rng.integers(0, len(names)))]}"
        products.append((pid, price, cat))
        prod_rows.append([pid, messy(name, rng), cat, brand, f"₹{price:,.2f}" if rng.random() < 0.2 else f"{price:.2f}", "2025-12-01 09:00:00"])
        if rng.random() < 0.15:  # price revision later in the year
            d = START + timedelta(days=int(rng.integers(30, 320)))
            new_price = float(np.round(price * rng.uniform(0.9, 1.15)))
            prod_rows.append([pid, name, cat, brand, f"{new_price:.2f}", ts(d, rng)])
            bump("product_price_changes")
    with open(out_dir / "products.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["product_id", "product_name", "category", "brand", "list_price", "updated_at"])
        w.writerows(prod_rows)

    # ---------------- customers (city changes -> SCD2) ----------------
    cust_rows = []
    customers = []  # (id, signup, [(change_date, city)])
    for i in range(n_customers):
        cid = f"C{i + 1:05d}"
        signup = date(2025, 6, 1) + timedelta(days=int(rng.integers(0, 520)))
        signup = min(signup, END - timedelta(days=5))
        city = CITIES[int(rng.integers(0, len(CITIES)))]
        name = f"{FIRST[int(rng.integers(0, len(FIRST)))]} {LAST[int(rng.integers(0, len(LAST)))]}"
        seg = "Premium" if rng.random() < 0.18 else "Regular"
        email = f"{name.lower().replace(' ', '.')}{int(rng.integers(1, 999))}@example.com"
        history = [(signup, city)]
        cust_rows.append([cid, messy(name, rng), email, messy(city, rng), seg, fmt_date(signup, rng), ts(signup, rng)])
        if rng.random() < 0.10 and signup < END - timedelta(days=40):
            change = signup + timedelta(days=int(rng.integers(20, (END - signup).days)))
            new_city = CITIES[int(rng.integers(0, len(CITIES)))]
            if new_city != city:
                history.append((change, new_city))
                cust_rows.append([cid, name, email, messy(new_city, rng), seg, fmt_date(signup, rng), ts(change, rng)])
                bump("customer_city_changes")
        customers.append((cid, signup, history))
    for _ in range(int(len(cust_rows) * 0.015)):  # exact duplicate exports
        cust_rows.append(list(cust_rows[int(rng.integers(0, len(cust_rows)))]))
        bump("customer_exact_duplicates")
    for k in range(4):  # rows with no customer id (walk-in placeholders from the POS)
        cust_rows.append(["", "Unknown Walk-in", "", "Delhi", "Regular", f"2026-02-0{k + 1}", f"2026-02-0{k + 1} 10:00:00"])
        bump("customer_null_keys")
    order_idx = rng.permutation(len(cust_rows))
    with open(out_dir / "customers.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["customer_id", "full_name", "email", "city", "segment", "signup_date", "updated_at"])
        w.writerows([cust_rows[k] for k in order_idx])

    # ---------------- orders ----------------
    lines_by_month: dict[str, list[list[str]]] = {}
    n_days = (END - START).days + 1
    order_no = 0
    for day in range(n_days):
        d = START + timedelta(days=day)
        festive = 1.0 + 1.2 * np.exp(-0.5 * ((d.timetuple().tm_yday - 300) / 12) ** 2)
        weekend = 1.25 if d.weekday() >= 5 else 1.0
        n_orders = rng.poisson(28 * festive * weekend)
        for _ in range(n_orders):
            cid, signup, history = customers[int(rng.integers(0, len(customers)))]
            if signup > d:
                continue
            order_no += 1
            oid = f"O{order_no:06d}"
            store = STORES[int(rng.choice(len(STORES), p=[0.1, 0.1, 0.1, 0.08, 0.08, 0.07, 0.07, 0.08, 0.07, 0.25]))][0]
            pay = PAYMENTS[int(rng.choice(5, p=[0.48, 0.22, 0.12, 0.10, 0.08]))]
            n_lines = int(rng.choice([1, 2, 3, 4], p=[0.55, 0.28, 0.12, 0.05]))
            # most rows are exported the same day; ~4% arrive 20-60 days late
            late = rng.random() < 0.04
            export_day = d + timedelta(days=int(rng.integers(20, 61))) if late else d
            if export_day > END:
                export_day = END
            if late:
                bump("late_arriving_rows", n_lines)
            for ln in range(1, n_lines + 1):
                pid, price, _ = products[int(rng.integers(0, len(products)))]
                qty = int(rng.choice([1, 1, 1, 2, 2, 3, 5]))
                disc = float(rng.choice([0, 0, 0, 5, 10, 15, 20]))
                row = [oid, str(ln), fmt_date(d, rng), cid, pid, store, str(qty), f"{price:.2f}", f"{disc:.0f}",
                       rng.choice(PAYMENT_NOISE[pay]), ts(export_day, rng)]
                r = rng.random()
                if r < 0.005:
                    row[3] = ""; bump("order_null_customer")
                elif r < 0.008:
                    row[4] = ""; bump("order_null_product")
                elif r < 0.012:
                    row[6] = str(-qty); bump("order_negative_quantity")
                elif r < 0.014:
                    row[4] = "P999"; bump("order_unknown_product")
                elif r < 0.019:
                    row[6] = f" {qty} "; bump("order_whitespace_quantity")
                key = export_day.strftime("%Y_%m")
                lines_by_month.setdefault(key, []).append(row)
                if rng.random() < 0.02:  # exact duplicate in the same export
                    lines_by_month[key].append(list(row)); bump("order_exact_duplicates")
                elif rng.random() < 0.01 and row[3] and row[4] and not row[6].startswith("-"):
                    # corrected re-send a few days later with a different quantity
                    fix_day = min(export_day + timedelta(days=int(rng.integers(1, 8))), END)
                    fixed = list(row)
                    fixed[6] = str(qty + 1)
                    fixed[10] = ts(fix_day, rng)
                    lines_by_month.setdefault(fix_day.strftime("%Y_%m"), []).append(fixed)
                    bump("order_corrected_resends")
    header = ["order_id", "line_no", "order_date", "customer_id", "product_id", "store_id", "quantity", "unit_price",
              "discount_pct", "payment_method", "updated_at"]
    total = 0
    for key, rows in sorted(lines_by_month.items()):
        with open(out_dir / "orders" / f"orders_{key}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        total += len(rows)
    issues["order_rows_total"] = total
    issues["customer_rows_total"] = len(cust_rows)
    (out_dir / "_injected_issues.json").write_text(json.dumps(issues, indent=2, sort_keys=True))
    return issues


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate messy raw exports for the mini warehouse.")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "raw")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    issues = generate(args.out, args.seed)
    print(f"Wrote raw exports to {args.out}")
    for k, v in sorted(issues.items()):
        print(f"  {k:28s} {v:>7,}")


if __name__ == "__main__":
    main()

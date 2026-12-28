"""Draw the star schema with matplotlib, reading the columns from sql/ddl.sql itself."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

from warehouse.db import create_schema  # noqa: E402

LAYOUT = {  # table: (x centre, y top, header colour)
    "fact_sales": (0.50, 0.80, "#2a6fdb"),
    "dim_date": (0.14, 0.97, "#3d8b6d"),
    "dim_customer": (0.86, 0.97, "#b5651d"),
    "dim_product": (0.14, 0.43, "#7a4fb5"),
    "dim_store": (0.86, 0.43, "#a33b5b"),
}
NOTES = {
    "dim_customer": "SCD Type 2 on city",
    "dim_product": "SCD Type 1",
    "dim_store": "SCD Type 1",
    "dim_date": "Indian fiscal year",
    "fact_sales": "grain: one order line",
}
ROW_H = 0.026
BOX_W = 0.25


def table_columns(table: str) -> list[tuple[str, str, str]]:
    """(column, type, tag) using the real DDL. Tag is PK, FK or BK (business key)."""
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    fks = {r[3] for r in conn.execute(f"PRAGMA foreign_key_list({table})")}
    out = []
    for _, name, ctype, _, _, pk in conn.execute(f"PRAGMA table_info({table})"):
        tag = "PK" if pk else "FK" if name in fks else "BK" if name in ("customer_id", "product_id", "store_id", "order_id") else ""
        out.append((name, ctype, tag))
    conn.close()
    return out


def draw_star_schema(path: Path) -> Path:
    fig = plt.figure(figsize=(13, 8.2), dpi=120)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0.13, 1)
    ax.axis("off")
    anchors = {}
    row_y: dict[tuple[str, str], float] = {}
    for table, (cx, top, colour) in LAYOUT.items():
        cols = table_columns(table)
        height = ROW_H * (len(cols) + 1) + 0.012
        x0, y0 = cx - BOX_W / 2, top - height
        ax.add_patch(FancyBboxPatch((x0, y0), BOX_W, height, boxstyle="round,pad=0.004,rounding_size=0.008",
                                    fc="white", ec=colour, lw=1.6, zorder=2))
        ax.add_patch(FancyBboxPatch((x0, top - ROW_H - 0.004), BOX_W, ROW_H + 0.004,
                                    boxstyle="round,pad=0.004,rounding_size=0.008", fc=colour, ec=colour, zorder=3))
        ax.text(x0 + 0.01, top - ROW_H / 2 - 0.002, table, color="white", fontsize=11, weight="bold", va="center", zorder=4)
        ax.text(x0 + BOX_W - 0.008, top - ROW_H / 2 - 0.002, NOTES[table], color="white", fontsize=7.5,
                va="center", ha="right", zorder=4)
        for i, (name, ctype, tag) in enumerate(cols):
            y = top - ROW_H * (i + 1.5) - 0.006
            row_y[(table, name)] = y
            weight = "bold" if tag == "PK" else "normal"
            ax.text(x0 + 0.01, y, tag, fontsize=7, color=colour, weight="bold", va="center", zorder=4)
            ax.text(x0 + 0.035, y, name, fontsize=8.5, weight=weight, va="center", zorder=4, color="#1f2937")
            ax.text(x0 + BOX_W - 0.01, y, ctype.lower(), fontsize=7.5, color="#6b7280", ha="right", va="center", zorder=4)
        anchors[table] = (cx, y0 + height / 2, x0, y0, height)
    _, _, fx0, _, _ = anchors["fact_sales"]
    for table, fk in (("dim_date", "date_key"), ("dim_customer", "customer_key"),
                      ("dim_product", "product_key"), ("dim_store", "store_key")):
        dx, _, dx0, _, _ = anchors[table]
        left = dx < 0.5
        start = (fx0 if left else fx0 + BOX_W, row_y[("fact_sales", fk)])
        end = (dx0 + BOX_W if left else dx0, row_y[(table, fk)])
        ax.annotate("", xy=end, xytext=start, zorder=1,
                    arrowprops=dict(arrowstyle="-|>", color="#64748b", lw=1.4, shrinkA=0, shrinkB=0, mutation_scale=16))
    ax.text(0.5, 0.15, "Mini data warehouse - star schema (SQLite). Columns read from sql/ddl.sql. "
            "PK = surrogate key, FK = foreign key to a dimension, BK = business key from the source system.",
            ha="center", fontsize=9, color="#4b5563")
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor="white", bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)
    return path

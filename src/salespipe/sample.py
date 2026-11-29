"""Deterministic synthetic POS exports for demos and tests (no real customer data)."""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

CATALOG = [
    ("SKU-1001", "Ceramic Coffee Mug", "Kitchen"),
    ("SKU-1002", "Bamboo Cutting Board", "Kitchen"),
    ("SKU-2001", "Cotton Throw Blanket", "Home"),
    ("SKU-2002", "Scented Soy Candle", "Home"),
    ("SKU-3001", "A5 Dot Grid Notebook", "Stationery"),
    ("SKU-3002", "Gel Pen Set (12)", "Stationery"),
]
PRICES = {"SKU-1001": 14.95, "SKU-1002": 29.50, "SKU-2001": 59.00, "SKU-2002": 18.75,
          "SKU-3001": 9.99, "SKU-3002": 12.40}
STORES = ["Melbourne CBD", "Craigieburn", "Online"]


def write_catalog(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(CATALOG, columns=["sku", "product_name", "category"]).to_csv(path, index=False)


def make_week(week_start: date, seed: int, orders: int = 60, messy: bool = True) -> pd.DataFrame:
    """One week of order lines. With messy=True a few realistic data problems are injected."""
    rng = random.Random(f"{seed}-{week_start.isoformat()}")
    rows = []
    for number in range(1, orders + 1):
        order_id = f"{week_start:%Y%m%d}-{number:04d}"
        day = week_start + timedelta(days=rng.randrange(7))
        store = rng.choice(STORES)
        for sku in rng.sample(list(PRICES), k=rng.randint(1, 3)):
            name = next(n for s, n, _ in CATALOG if s == sku)
            rows.append([order_id, day.isoformat(), store, sku, name, str(rng.randint(1, 4)), f"{PRICES[sku]:.2f}"])
    frame = pd.DataFrame(rows, columns=["order_id", "order_date", "store", "sku", "product_name",
                                        "quantity", "unit_price"])
    if messy and len(frame) > 10:
        frame.loc[1, "product_name"] = "  ceramic   COFFEE mug "   # inconsistent free text, same SKU
        frame.loc[3, "quantity"] = "0"                               # invalid quantity
        frame.loc[5, "order_date"] = "31/12/2026"                    # wrong date format
        frame.loc[7, "sku"] = "SKU-9999"                             # not in catalogue
        frame = pd.concat([frame, frame.iloc[[9]], pd.DataFrame([[""] * 7], columns=frame.columns)],
                          ignore_index=True)                        # duplicate line + blank row
    return frame


def generate(out_dir: Path, weeks: int, seed: int, first_week: date) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(weeks):
        week_start = first_week + timedelta(weeks=index)
        path = out_dir / f"sales_{week_start.isoformat()}.csv"
        make_week(week_start, seed).to_csv(path, index=False)
        paths.append(path)
    return paths

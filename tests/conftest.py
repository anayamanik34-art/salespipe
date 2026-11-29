from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from salespipe import sample
from salespipe.validate import load_catalog

COLUMNS = ["order_id", "order_date", "store", "sku", "product_name", "quantity", "unit_price"]


@pytest.fixture()
def catalog() -> pd.DataFrame:
    return load_catalog(pd.DataFrame(sample.CATALOG, columns=["sku", "product_name", "category"]))


def frame(*rows: list[str]) -> pd.DataFrame:
    return pd.DataFrame([list(r) for r in rows], columns=COLUMNS, dtype=str)


@pytest.fixture()
def workspace(tmp_path: Path) -> dict[str, Path]:
    paths = {
        "raw": tmp_path / "raw",
        "catalog": tmp_path / "catalog.csv",
        "db": tmp_path / "sales.duckdb",
        "reports": tmp_path / "reports",
    }
    paths["raw"].mkdir()
    sample.write_catalog(paths["catalog"])
    return paths


def write_week(raw_dir: Path, week: str, df: pd.DataFrame) -> Path:
    path = raw_dir / f"sales_{week}.csv"
    df.to_csv(path, index=False)
    return path

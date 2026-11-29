"""DuckDB storage with idempotent, file-level loads and SQL-defined KPIs."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sales (
    batch_id     VARCHAR NOT NULL,
    order_id     VARCHAR NOT NULL,
    order_date   DATE NOT NULL,
    store        VARCHAR NOT NULL,
    sku          VARCHAR NOT NULL,
    product_name VARCHAR NOT NULL,
    category     VARCHAR NOT NULL,
    quantity     BIGINT NOT NULL CHECK (quantity > 0),
    unit_price   DECIMAL(12, 2) NOT NULL CHECK (unit_price >= 0),
    line_revenue DECIMAL(14, 2) NOT NULL,
    PRIMARY KEY (order_id, sku)
);
CREATE TABLE IF NOT EXISTS ingest_log (
    batch_id    VARCHAR PRIMARY KEY,
    file_name   VARCHAR NOT NULL,
    file_sha256 VARCHAR NOT NULL UNIQUE,
    rows_in     BIGINT NOT NULL,
    rows_loaded BIGINT NOT NULL,
    rows_rejected BIGINT NOT NULL,
    loaded_at   TIMESTAMP NOT NULL DEFAULT current_timestamp
);
"""

LOAD_COLUMNS = ["order_id", "order_date", "store", "sku", "product_name", "category",
                "quantity", "unit_price", "line_revenue"]


def first_row(connection: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> tuple | None:
    """Run a query and fully consume its result (DuckDB 2 requires this before the next statement)."""
    rows = connection.execute(sql, params or []).fetchall()
    return rows[0] if rows else None


def scalar(connection: duckdb.DuckDBPyConnection, sql: str, params: list | None = None):
    row = first_row(connection, sql, params)
    return row[0] if row else None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def connect(db_path: Path) -> duckdb.DuckDBPyConnection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(db_path))
    connection.execute(SCHEMA_SQL)
    return connection


def already_loaded(connection: duckdb.DuckDBPyConnection, sha256: str) -> bool:
    return first_row(connection, "SELECT 1 FROM ingest_log WHERE file_sha256 = ?", [sha256]) is not None


def load_batch(
    connection: duckdb.DuckDBPyConnection,
    clean: pd.DataFrame,
    *,
    batch_id: str,
    file_name: str,
    sha256: str,
    rows_in: int,
    rows_rejected: int,
) -> int:
    """Insert one validated file atomically. Lines already present (same order_id + sku) are skipped."""
    staged = clean.loc[:, LOAD_COLUMNS].copy()
    staged.insert(0, "batch_id", batch_id)
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.register("staged", staged)
        before = scalar(connection, "SELECT count(*) FROM sales")
        connection.execute(
            """INSERT INTO sales
               SELECT batch_id, order_id, CAST(order_date AS DATE), store, sku, product_name, category,
                      quantity, unit_price, line_revenue
               FROM staged
               WHERE NOT EXISTS (SELECT 1 FROM sales s WHERE s.order_id = staged.order_id AND s.sku = staged.sku)"""
        )
        loaded = scalar(connection, "SELECT count(*) FROM sales") - before
        connection.execute(
            "INSERT INTO ingest_log (batch_id, file_name, file_sha256, rows_in, rows_loaded, rows_rejected) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [batch_id, file_name, sha256, rows_in, loaded, rows_rejected],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.unregister("staged")
    return int(loaded)


@dataclass(frozen=True)
class Kpis:
    total_revenue: float
    orders: int
    units: int
    average_order_value: float
    by_category: pd.DataFrame
    by_week: pd.DataFrame


def compute_kpis(connection: duckdb.DuckDBPyConnection, start: date | None = None, end: date | None = None) -> Kpis:
    """KPIs over an inclusive date window (all data when no window is given)."""
    where = "WHERE order_date BETWEEN ? AND ?" if start and end else ""
    params = [start, end] if start and end else []
    revenue, orders, units = first_row(
        connection,
        "SELECT coalesce(sum(line_revenue), 0), count(DISTINCT order_id), coalesce(sum(quantity), 0) "
        f"FROM sales {where}",
        params,
    )
    by_category = connection.execute(
        f"""SELECT category, sum(quantity) AS units, sum(line_revenue) AS revenue
            FROM sales {where} GROUP BY category ORDER BY revenue DESC, category""",
        params,
    ).df()
    by_week = connection.execute(
        f"""SELECT date_trunc('week', order_date)::DATE AS week_start,
                   count(DISTINCT order_id) AS orders, sum(line_revenue) AS revenue
            FROM sales {where} GROUP BY 1 ORDER BY 1""",
        params,
    ).df()
    revenue = float(revenue)
    aov = round(revenue / orders, 2) if orders else 0.0
    return Kpis(round(revenue, 2), int(orders), int(units), aov, by_category, by_week)

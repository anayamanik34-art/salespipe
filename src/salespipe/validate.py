"""Schema checks, row-level validation and catalogue-based product normalisation.

Bad rows are never silently dropped: each one is returned with a reason so it can be
quarantined and reviewed.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

REQUIRED_COLUMNS = ("order_id", "order_date", "store", "sku", "product_name", "quantity", "unit_price")
CATALOG_COLUMNS = ("sku", "product_name", "category")


class SchemaError(ValueError):
    """The input file cannot be processed at all (wrong or missing columns)."""


@dataclass(frozen=True)
class ValidationResult:
    clean: pd.DataFrame
    rejects: pd.DataFrame
    rows_in: int

    @property
    def balanced(self) -> bool:
        """Every input row is accounted for exactly once."""
        return self.rows_in == len(self.clean) + len(self.rejects)


def normalise_text(value: object) -> str:
    """Case-fold and collapse whitespace so 'Blue  Mug ' and 'blue mug' compare equal."""
    return " ".join(str(value).split()).casefold()


def check_columns(frame: pd.DataFrame, required: tuple[str, ...], source: str) -> None:
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise SchemaError(f"{source} is missing required column(s): {', '.join(missing)}")


def load_catalog(frame: pd.DataFrame) -> pd.DataFrame:
    check_columns(frame, CATALOG_COLUMNS, "catalog")
    catalog = frame.loc[:, list(CATALOG_COLUMNS)].copy()
    catalog["sku"] = catalog["sku"].astype(str).str.strip().str.upper()
    duplicated = catalog["sku"][catalog["sku"].duplicated()].unique()
    if len(duplicated):
        raise SchemaError(f"catalog has duplicate SKU(s): {', '.join(sorted(duplicated))}")
    return catalog.rename(columns={"product_name": "catalog_name"})


def _reject(frame: pd.DataFrame, mask: pd.Series, reason: str, rejects: list[tuple[int, str]]) -> pd.DataFrame:
    """Record (source_row, reason) for failing rows and return the rows that pass."""
    rejects.extend((int(row), reason) for row in frame.loc[mask, "source_row"])
    return frame.loc[~mask]


def validate_sales(raw: pd.DataFrame, catalog: pd.DataFrame, source: str = "input") -> ValidationResult:
    """Validate one raw sales extract against the schema and product catalogue."""
    check_columns(raw, REQUIRED_COLUMNS, source)
    rows_in = len(raw)
    frame = raw.loc[:, list(REQUIRED_COLUMNS)].copy()
    frame["source_row"] = range(2, rows_in + 2)  # spreadsheet-style row number (header is row 1)
    original = frame.copy()  # untouched values, so quarantined rows show exactly what was received
    rejects: list[tuple[int, str]] = []

    blank = frame[list(REQUIRED_COLUMNS)].isna().all(axis=1) | frame[list(REQUIRED_COLUMNS)].astype(str).apply(
        lambda col: col.str.strip().isin(["", "nan", "None"])
    ).all(axis=1)
    frame = _reject(frame, blank, "blank row", rejects)

    for column in ("order_id", "store", "sku"):
        frame[column] = frame[column].astype(str).str.strip()
    frame["sku"] = frame["sku"].str.upper()
    missing_id = frame[["order_id", "store", "sku"]].isin(["", "nan", "None"]).any(axis=1)
    frame = _reject(frame, missing_id, "missing order_id, store or sku", rejects)

    frame["order_date"] = pd.to_datetime(frame["order_date"], errors="coerce", format="%Y-%m-%d")
    frame = _reject(frame, frame["order_date"].isna(), "invalid order_date (expected YYYY-MM-DD)", rejects)

    quantity = pd.to_numeric(frame["quantity"], errors="coerce")
    bad_quantity = quantity.isna() | (quantity <= 0) | (quantity % 1 != 0)
    frame = _reject(frame, bad_quantity, "quantity must be a positive whole number", rejects)
    frame["quantity"] = pd.to_numeric(frame["quantity"]).astype("int64")

    price = pd.to_numeric(frame["unit_price"], errors="coerce")
    frame = _reject(frame, price.isna() | (price < 0), "unit_price must be a number >= 0", rejects)
    frame["unit_price"] = pd.to_numeric(frame["unit_price"]).round(2)

    duplicate = frame.duplicated(subset=["order_id", "sku"], keep="first")
    frame = _reject(frame, duplicate, "duplicate order_id + sku line", rejects)

    merged = frame.merge(catalog, on="sku", how="left")
    unknown = merged["catalog_name"].isna()
    merged = _reject(merged, unknown, "sku not in product catalogue", rejects)

    # The SKU is the source of truth. The free-text name is only checked, never "corrected" by guesswork.
    merged = merged.copy()
    merged["name_mismatch"] = merged["product_name"].map(normalise_text) != merged["catalog_name"].map(normalise_text)
    merged["product_name"] = merged["catalog_name"]
    merged = merged.drop(columns=["catalog_name"])
    merged["line_revenue"] = (merged["quantity"] * merged["unit_price"]).round(2)

    reasons = pd.DataFrame(rejects, columns=["source_row", "reject_reason"])
    reject_frame = (
        original.merge(reasons, on="source_row", how="inner")
        .sort_values("source_row")
        .loc[:, ["source_row", *REQUIRED_COLUMNS, "reject_reason"]]
        .reset_index(drop=True)
    )
    return ValidationResult(clean=merged.reset_index(drop=True), rejects=reject_frame, rows_in=rows_in)

"""Row-level validation, quarantine and catalogue normalisation."""

from __future__ import annotations

import pandas as pd
import pytest
from conftest import frame

from salespipe.validate import SchemaError, load_catalog, normalise_text, validate_sales

GOOD = ["A-1", "2026-11-02", "Online", "SKU-1001", "Ceramic Coffee Mug", "2", "14.95"]


def test_clean_row_passes_and_revenue_is_computed(catalog) -> None:
    result = validate_sales(frame(GOOD), catalog)
    assert len(result.clean) == 1 and result.rejects.empty
    row = result.clean.iloc[0]
    assert row["line_revenue"] == pytest.approx(29.90)
    assert row["category"] == "Kitchen"
    assert result.balanced


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("quantity", "0", "positive whole number"),
        ("quantity", "-3", "positive whole number"),
        ("quantity", "1.5", "positive whole number"),
        ("quantity", "two", "positive whole number"),
        ("unit_price", "-1", "unit_price"),
        ("unit_price", "free", "unit_price"),
        ("order_date", "02/11/2026", "invalid order_date"),
        ("order_date", "2026-13-40", "invalid order_date"),
        ("sku", "SKU-0000", "not in product catalogue"),
        ("order_id", "", "missing order_id"),
    ],
)
def test_each_rule_quarantines_with_a_reason(catalog, field: str, value: str, reason: str) -> None:
    row = dict(zip(["order_id", "order_date", "store", "sku", "product_name", "quantity", "unit_price"], GOOD,
                   strict=True))
    row[field] = value
    result = validate_sales(frame(list(row.values())), catalog)
    assert result.clean.empty
    assert reason in result.rejects.iloc[0]["reject_reason"]
    assert result.rejects.iloc[0][field] == value  # quarantine keeps the value as received
    assert result.balanced


def test_blank_rows_and_duplicates_are_quarantined(catalog) -> None:
    result = validate_sales(frame(GOOD, GOOD, [""] * 7), catalog)
    assert len(result.clean) == 1
    assert sorted(result.rejects["reject_reason"]) == ["blank row", "duplicate order_id + sku line"]
    assert list(result.rejects["source_row"]) == [3, 4]


def test_sku_is_source_of_truth_for_product_name(catalog) -> None:
    messy = GOOD.copy()
    messy[3] = " sku-1001 "
    messy[4] = "  ceramic   COFFEE mug "
    result = validate_sales(frame(messy), catalog)
    row = result.clean.iloc[0]
    assert row["sku"] == "SKU-1001"
    assert row["product_name"] == "Ceramic Coffee Mug"
    assert not row["name_mismatch"]  # only formatting differed


def test_real_name_mismatch_is_flagged_not_silently_fixed(catalog) -> None:
    wrong = GOOD.copy()
    wrong[4] = "Bamboo Cutting Board"
    row = validate_sales(frame(wrong), catalog).clean.iloc[0]
    assert row["name_mismatch"]
    assert row["product_name"] == "Ceramic Coffee Mug"


def test_missing_columns_raise_schema_error(catalog) -> None:
    with pytest.raises(SchemaError, match="quantity, unit_price"):
        validate_sales(pd.DataFrame({"order_id": ["1"], "order_date": ["2026-11-02"], "store": ["x"],
                                     "sku": ["SKU-1001"], "product_name": ["y"]}), catalog, source="week.csv")


def test_catalog_rejects_duplicate_skus() -> None:
    with pytest.raises(SchemaError, match="duplicate SKU"):
        load_catalog(pd.DataFrame({"sku": ["A", "a"], "product_name": ["x", "y"], "category": ["c", "c"]}))


def test_empty_input_is_balanced(catalog) -> None:
    result = validate_sales(frame(), catalog)
    assert result.clean.empty and result.rejects.empty and result.balanced


@pytest.mark.parametrize(("raw", "expected"), [("  Blue   Mug ", "blue mug"), ("BLUE MUG", "blue mug")])
def test_normalise_text(raw: str, expected: str) -> None:
    assert normalise_text(raw) == expected

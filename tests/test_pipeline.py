"""End-to-end pipeline behaviour: idempotency, late files, reconciliation and KPIs."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import frame, write_week

from salespipe import pipeline, warehouse
from salespipe.pipeline import MissingInputError, ReconciliationError, run
from salespipe.validate import ValidationResult


def lines(order: str, *items: tuple[str, int, float], day: str = "2026-11-02") -> list[list[str]]:
    return [[order, day, "Online", sku, "x", str(qty), f"{price:.2f}"] for sku, qty, price in items]


def test_kpis_are_correct_on_known_data(workspace) -> None:
    rows = (lines("O1", ("SKU-1001", 2, 10.00), ("SKU-2001", 1, 50.00))
            + lines("O2", ("SKU-3001", 3, 5.00), day="2026-11-10"))
    write_week(workspace["raw"], "2026-11-02", frame(*rows))
    run(workspace["raw"], workspace["catalog"], workspace["db"])
    with warehouse.connect(workspace["db"]) as connection:
        kpis = warehouse.compute_kpis(connection)
        window = warehouse.compute_kpis(connection, date(2026, 11, 9), date(2026, 11, 15))
    assert kpis.total_revenue == pytest.approx(85.00)
    assert kpis.orders == 2 and kpis.units == 6
    assert kpis.average_order_value == pytest.approx(42.50)
    assert dict(zip(kpis.by_category["category"], kpis.by_category["units"], strict=True)) == {
        "Home": 1, "Kitchen": 2, "Stationery": 3}
    assert list(kpis.by_week["orders"]) == [1, 1]
    assert window.total_revenue == pytest.approx(15.00) and window.orders == 1


def test_rerunning_the_same_file_does_not_double_count(workspace) -> None:
    write_week(workspace["raw"], "2026-11-02", frame(*lines("O1", ("SKU-1001", 2, 10.00))))
    first = run(workspace["raw"], workspace["catalog"], workspace["db"])
    second = run(workspace["raw"], workspace["catalog"], workspace["db"])
    assert [f.status for f in first.files] == ["loaded"]
    assert [f.status for f in second.files] == ["skipped (already loaded)"]
    with warehouse.connect(workspace["db"]) as connection:
        assert warehouse.compute_kpis(connection).total_revenue == pytest.approx(20.00)


def test_overlapping_lines_in_a_resent_file_are_not_loaded_twice(workspace) -> None:
    write_week(workspace["raw"], "2026-11-02", frame(*lines("O1", ("SKU-1001", 1, 10.00))))
    run(workspace["raw"], workspace["catalog"], workspace["db"])
    # A corrected re-export with a new name repeats O1 and adds O2.
    write_week(workspace["raw"], "2026-11-03", frame(*lines("O1", ("SKU-1001", 1, 10.00)),
                                                     *lines("O2", ("SKU-1002", 1, 30.00))))
    summary = run(workspace["raw"], workspace["catalog"], workspace["db"])
    outcome = summary.files[-1]
    assert outcome.rows_loaded == 1
    assert any("1 already present" in check for check in summary.reconciliation_checks)
    with warehouse.connect(workspace["db"]) as connection:
        assert warehouse.compute_kpis(connection).total_revenue == pytest.approx(40.00)


def test_missing_folder_or_files_fail_loudly(workspace, tmp_path) -> None:
    with pytest.raises(MissingInputError, match="does not exist"):
        run(tmp_path / "nope", workspace["catalog"], workspace["db"])
    with pytest.raises(MissingInputError, match="no files named"):
        run(workspace["raw"], workspace["catalog"], workspace["db"])


def test_late_weekly_file_is_detected(workspace) -> None:
    write_week(workspace["raw"], "2026-11-02", frame(*lines("O1", ("SKU-1001", 1, 1.0))))
    with pytest.raises(MissingInputError, match="sales_2026-11-09.csv has not arrived"):
        run(workspace["raw"], workspace["catalog"], workspace["db"], expect_week=date(2026, 11, 9))


def test_unrelated_files_are_ignored(workspace) -> None:
    (workspace["raw"] / "notes.txt").write_text("hello")
    (workspace["raw"] / "sales_final_v2.csv").write_text("junk")
    write_week(workspace["raw"], "2026-11-02", frame(*lines("O1", ("SKU-1001", 1, 1.0))))
    assert [f.file_name for f in run(workspace["raw"], workspace["catalog"], workspace["db"]).files] == [
        "sales_2026-11-02.csv"]


def test_reconcile_detects_unbalanced_rows(catalog) -> None:
    broken = ValidationResult(clean=frame(), rejects=frame(), rows_in=3)
    with pytest.raises(ReconciliationError, match="row count mismatch"):
        pipeline.reconcile(broken, 0, 0.0, 0)


def test_reconcile_detects_wrong_load_count(catalog) -> None:
    from salespipe.validate import validate_sales

    result = validate_sales(frame(*lines("O1", ("SKU-1001", 1, 1.0))), catalog)
    with pytest.raises(ReconciliationError, match="expected 1"):
        pipeline.reconcile(result, 0, 0.0, 0)


def test_failed_load_rolls_back(workspace, monkeypatch) -> None:
    write_week(workspace["raw"], "2026-11-02", frame(*lines("O1", ("SKU-1001", 1, 1.0))))
    original = warehouse.load_batch

    def explode(connection, clean, **kwargs):
        kwargs["sha256"] = None  # violates NOT NULL on ingest_log, after the sales insert
        return original(connection, clean, **kwargs)

    monkeypatch.setattr(warehouse, "load_batch", explode)
    with pytest.raises(Exception):  # noqa: B017 - any database error
        run(workspace["raw"], workspace["catalog"], workspace["db"])
    with warehouse.connect(workspace["db"]) as connection:
        assert warehouse.scalar(connection, "SELECT count(*) FROM sales") == 0
        assert warehouse.scalar(connection, "SELECT count(*) FROM ingest_log") == 0

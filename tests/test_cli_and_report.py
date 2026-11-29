"""CLI exit codes, report formatting and the synthetic data generator."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from salespipe import sample
from salespipe.cli import main
from salespipe.report import money, whole


@pytest.mark.parametrize(("value", "text"), [(1234.5, "$1,234.50"), (0, "$0.00"), (-12.345, "-$12.35")])
def test_money_keeps_cents(value: float, text: str) -> None:
    assert money(value) == text


@pytest.mark.parametrize(("value", "text"), [(1107, "1,107"), (3.0, "3"), (2.6, "3")])
def test_counts_have_no_decimals(value: float, text: str) -> None:
    assert whole(value) == text


def test_generator_is_deterministic_and_injects_known_problems() -> None:
    first = sample.make_week(date(2026, 11, 2), seed=7)
    again = sample.make_week(date(2026, 11, 2), seed=7)
    other = sample.make_week(date(2026, 11, 2), seed=8)
    pd.testing.assert_frame_equal(first, again)
    assert not first.equals(other)
    assert (first["sku"] == "SKU-9999").sum() == 1
    assert sample.make_week(date(2026, 11, 2), seed=7, messy=False)["sku"].isin(sample.PRICES).all()


def run_cli(ws, *extra: str) -> int:
    return main(["run", "--input", str(ws["raw"]), "--catalog", str(ws["catalog"]), "--db", str(ws["db"]),
                 "--reports", str(ws["reports"]), *extra])


def test_full_cli_flow_writes_report_and_quarantine(workspace, capsys) -> None:
    assert main(["generate-sample", "--out", str(workspace["raw"]), "--catalog", str(workspace["catalog"]),
                 "--weeks", "2"]) == 0
    assert run_cli(workspace) == 0
    report = (workspace["reports"] / "weekly_report.md").read_text(encoding="utf-8")
    assert "## Reconciliation" in report and "PASS:" in report
    assert "| Units sold |" in report and ".00 |" not in report.split("| Units sold |")[1].split("\n")[0]
    quarantine = pd.read_csv(workspace["reports"] / "quarantine.csv")
    assert set(quarantine["reject_reason"]) >= {"blank row", "sku not in product catalogue"}
    assert "Processed 2 new file(s), skipped 0" in capsys.readouterr().out
    assert run_cli(workspace) == 0
    assert "Processed 0 new file(s), skipped 2" in capsys.readouterr().out


def test_cli_missing_expected_week_exits_3(workspace, capsys) -> None:
    main(["generate-sample", "--out", str(workspace["raw"]), "--catalog", str(workspace["catalog"]), "--weeks", "1"])
    assert run_cli(workspace, "--expect-week", "2026-11-30") == 3
    assert "MISSING INPUT" in capsys.readouterr().err
    assert not (workspace["reports"] / "weekly_report.md").exists()


def test_cli_schema_problem_exits_2(workspace, capsys) -> None:
    (workspace["raw"] / "sales_2026-11-02.csv").write_text("order_id,amount\n1,5\n", encoding="utf-8")
    assert run_cli(workspace) == 2
    assert "missing required column" in capsys.readouterr().err


def test_cli_reconciliation_failure_exits_4_without_report(workspace, monkeypatch) -> None:
    from salespipe import pipeline

    main(["generate-sample", "--out", str(workspace["raw"]), "--catalog", str(workspace["catalog"]), "--weeks", "1"])

    def broken(*args, **kwargs):
        raise pipeline.ReconciliationError("forced for test")

    monkeypatch.setattr("salespipe.cli.run", broken)
    assert run_cli(workspace) == 4
    assert not (workspace["reports"] / "weekly_report.md").exists()


def test_generate_rejects_zero_weeks(workspace) -> None:
    assert main(["generate-sample", "--out", str(workspace["raw"]), "--weeks", "0"]) == 2


def test_bad_date_argument_is_usage_error(workspace) -> None:
    with pytest.raises(SystemExit) as exc:
        run_cli(workspace, "--expect-week", "30/11/2026")
    assert exc.value.code == 2

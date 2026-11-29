"""Command-line entry point.

Exit codes: 0 success, 2 bad input/schema, 3 expected file missing, 4 reconciliation failure.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from salespipe import sample, warehouse
from salespipe.pipeline import MissingInputError, ReconciliationError, run
from salespipe.report import render
from salespipe.validate import SchemaError


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="salespipe", description="Validate, load and report weekly sales data.")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate-sample", help="write synthetic weekly CSVs and a product catalogue")
    gen.add_argument("--out", type=Path, default=Path("data/raw"))
    gen.add_argument("--catalog", type=Path, default=Path("config/catalog.csv"))
    gen.add_argument("--weeks", type=int, default=4)
    gen.add_argument("--seed", type=int, default=7)
    gen.add_argument("--first-week", type=_date, default=date(2026, 11, 2))

    go = commands.add_parser("run", help="process new weekly files and write the report")
    go.add_argument("--input", type=Path, default=Path("data/raw"))
    go.add_argument("--catalog", type=Path, default=Path("config/catalog.csv"))
    go.add_argument("--db", type=Path, default=Path("data/sales.duckdb"))
    go.add_argument("--reports", type=Path, default=Path("reports"))
    go.add_argument("--expect-week", type=_date, help="fail (exit 3) if sales_<date>.csv has not arrived")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate-sample":
        if args.weeks < 1:
            print("salespipe: --weeks must be at least 1", file=sys.stderr)
            return 2
        sample.write_catalog(args.catalog)
        paths = sample.generate(args.out, args.weeks, args.seed, args.first_week)
        print(f"Wrote {len(paths)} synthetic weekly file(s) to {args.out} and catalogue {args.catalog}")
        return 0

    try:
        summary = run(args.input, args.catalog, args.db, args.expect_week)
    except MissingInputError as exc:
        print(f"salespipe: MISSING INPUT: {exc}", file=sys.stderr)
        return 3
    except (SchemaError, FileNotFoundError) as exc:
        print(f"salespipe: {exc}", file=sys.stderr)
        return 2
    except ReconciliationError as exc:
        print(f"salespipe: RECONCILIATION FAILED, report not written: {exc}", file=sys.stderr)
        return 4

    connection = warehouse.connect(args.db)
    try:
        kpis = warehouse.compute_kpis(connection)
        first, last = warehouse.first_row(connection, "SELECT min(order_date), max(order_date) FROM sales")
    finally:
        connection.close()
    period = f"{first:%Y-%m-%d} to {last:%Y-%m-%d}" if first else "no data"
    args.reports.mkdir(parents=True, exist_ok=True)
    (args.reports / "weekly_report.md").write_text(render(kpis, summary, period), encoding="utf-8")
    if summary.rejects is not None and len(summary.rejects):
        summary.rejects.to_csv(args.reports / "quarantine.csv", index=False)
    loaded = sum(1 for item in summary.files if item.status == "loaded")
    print(f"Processed {loaded} new file(s), skipped {len(summary.files) - loaded}. "
          f"Report: {args.reports / 'weekly_report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

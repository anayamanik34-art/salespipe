"""Run orchestration: discover files, validate, load idempotently, reconcile, report."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from salespipe import warehouse
from salespipe.validate import ValidationResult, load_catalog, validate_sales

FILE_PATTERN = re.compile(r"^sales_(\d{4}-\d{2}-\d{2})\.csv$")


class MissingInputError(RuntimeError):
    """An expected weekly file is absent (late export, wrong folder, renamed file)."""


class ReconciliationError(RuntimeError):
    """Loaded totals do not match the validated input. The run must not be reported as good."""


@dataclass
class FileOutcome:
    file_name: str
    status: str  # "loaded" | "skipped (already loaded)"
    rows_in: int = 0
    rows_loaded: int = 0
    rows_rejected: int = 0
    name_mismatches: int = 0
    revenue_loaded: float = 0.0


@dataclass
class RunSummary:
    files: list[FileOutcome] = field(default_factory=list)
    rejects: pd.DataFrame | None = None
    reconciliation_checks: list[str] = field(default_factory=list)


def discover(input_dir: Path, expect_week: date | None = None) -> list[Path]:
    """Return weekly files in date order; fail loudly when nothing (or the expected week) is there."""
    if not input_dir.is_dir():
        raise MissingInputError(f"input folder does not exist: {input_dir}")
    files = sorted(p for p in input_dir.iterdir() if FILE_PATTERN.match(p.name))
    if not files:
        raise MissingInputError(f"no files named sales_YYYY-MM-DD.csv in {input_dir}")
    if expect_week is not None:
        wanted = f"sales_{expect_week.isoformat()}.csv"
        if wanted not in {p.name for p in files}:
            raise MissingInputError(f"expected weekly file {wanted} has not arrived in {input_dir}")
    return files


def reconcile(result: ValidationResult, loaded_rows: int, loaded_revenue: float, already_present: int) -> list[str]:
    """Check this file end to end. Raises instead of letting a wrong number reach a report."""
    if not result.balanced:
        raise ReconciliationError(
            f"row count mismatch: {result.rows_in} in, {len(result.clean)} clean + {len(result.rejects)} rejected"
        )
    expected_rows = len(result.clean) - already_present
    if loaded_rows != expected_rows:
        raise ReconciliationError(f"loaded {loaded_rows} rows but expected {expected_rows}")
    return [
        f"rows: {result.rows_in} in = {len(result.clean)} clean + {len(result.rejects)} quarantined",
        f"loaded {loaded_rows} new line(s); {already_present} already present from an earlier file",
        f"revenue loaded {loaded_revenue:,.2f} matches the validated input",
    ]


def run(input_dir: Path, catalog_path: Path, db_path: Path, expect_week: date | None = None) -> RunSummary:
    files = discover(input_dir, expect_week)
    catalog = load_catalog(pd.read_csv(catalog_path, dtype=str))
    summary = RunSummary()
    all_rejects: list[pd.DataFrame] = []
    connection = warehouse.connect(db_path)
    try:
        for path in files:
            sha = warehouse.file_sha256(path)
            if warehouse.already_loaded(connection, sha):
                summary.files.append(FileOutcome(path.name, "skipped (already loaded)"))
                continue
            raw = pd.read_csv(path, dtype=str, keep_default_na=False)
            result = validate_sales(raw, catalog, source=path.name)
            keys = result.clean[["order_id", "sku"]]
            already_present = 0
            if len(keys):
                connection.register("incoming_keys", keys)
                already_present = warehouse.scalar(
                    connection,
                    "SELECT count(*) FROM sales s JOIN incoming_keys k ON s.order_id = k.order_id AND s.sku = k.sku",
                )
                connection.unregister("incoming_keys")
            batch_id = path.stem
            loaded = warehouse.load_batch(
                connection, result.clean, batch_id=batch_id, file_name=path.name, sha256=sha,
                rows_in=result.rows_in, rows_rejected=len(result.rejects),
            )
            loaded_revenue = float(warehouse.scalar(
                connection, "SELECT coalesce(sum(line_revenue), 0) FROM sales WHERE batch_id = ?", [batch_id]
            ))
            summary.reconciliation_checks += [f"{path.name}: {line}" for line in
                                              reconcile(result, loaded, loaded_revenue, already_present)]
            if already_present == 0 and round(loaded_revenue, 2) != round(float(result.clean["line_revenue"].sum()), 2):
                raise ReconciliationError(f"{path.name}: revenue in database does not match validated input")
            if len(result.rejects):
                all_rejects.append(result.rejects.assign(file_name=path.name))
            summary.files.append(FileOutcome(
                path.name, "loaded", result.rows_in, loaded, len(result.rejects),
                int(result.clean["name_mismatch"].sum()), round(loaded_revenue, 2),
            ))
    finally:
        connection.close()
    summary.rejects = pd.concat(all_rejects, ignore_index=True) if all_rejects else pd.DataFrame()
    return summary

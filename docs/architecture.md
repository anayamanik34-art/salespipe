# SalesPipe Architecture

## Data flow

```mermaid
flowchart LR
    A[Weekly CSV exports] --> B[Discover expected weeks]
    C[Product catalogue] --> D[Validate each source row]
    B --> D
    D -->|valid| E[Transactional DuckDB load]
    D -->|invalid| F[Quarantine with source row and reason]
    E --> G[SQL KPI calculations]
    F --> H[Row and value reconciliation]
    G --> H
    H -->|all checks pass| I[Markdown report]
    H -->|missing input or mismatch| J[Fail run; no report]
```

## Data flow

    weekly POS CSVs + product catalogue
                  |
                  v
       discover expected input files
                  |
                  v
       validate each source row
          |                 |
          | clean           | rejected
          v                 v
    DuckDB transaction   quarantine.csv
          |
          v
    SQL KPI queries -> reconcile -> weekly Markdown report

## Processing stages

1. **Discover:** locate weekly CSV exports and check required week expectations.
2. **Validate:** check schema, dates, quantities, prices, duplicates, and SKU catalogue consistency. Preserve rejected input rows with source location and a reason.
3. **Load:** fingerprint each file and load valid data into DuckDB transactionally. Re-runs skip already loaded files; order lines have a stable uniqueness key.
4. **Calculate:** define weekly sales metrics in SQL, including revenue, orders, units, average order value, category summaries, and trends.
5. **Reconcile:** account for every input row as accepted or quarantined and compare loaded revenue with validated revenue.
6. **Report:** write the weekly Markdown report only when required inputs exist and reconciliation passes.

## Failure behavior

- Exit code 2: invalid input or schema.
- Exit code 3: the requested weekly file has not arrived.
- Exit code 4: reconciliation failed.

The pipeline fails closed for missing expected weeks or inconsistent totals rather than publishing a plausible-looking partial report.

## Design choices

- Product identifiers come from the catalogue; name mismatches are reported instead of silently corrected.
- SHA-256 file fingerprints make ingestion repeatable.
- DuckDB provides an embedded analytical store for a single-machine workflow.
- Synthetic data keeps the repository reproducible without exposing business or customer information.

## Verification

The GitHub Actions workflow runs Ruff, the test suite with a coverage gate, and an end-to-end demo covering first run, idempotent re-run, and missing-week behavior. See [quality.yml](../.github/workflows/quality.yml).

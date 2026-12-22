#!/usr/bin/env python3
"""Validate the sample star-schema CSVs before loading them into Power BI.

Checks performed:
  1. Required columns are present in each file.
  2. Dimension keys are unique and not blank (one side of each relationship).
  3. DimDate is contiguous: one row per day, no gaps or duplicates.
  4. Fact grain: SalesLineKey and (OrderNumber, LineNumber) are unique.
  5. Fact keys are not blank.
  6. Referential integrity: every fact DateKey / CustomerKey exists in its dimension.
  7. Amounts are consistent: NetAmount = Quantity * UnitPrice * (1 - DiscountPct).
  8. Numeric columns contain valid, non-negative values.

Usage:
    python scripts/validate_model_csvs.py
    python scripts/validate_model_csvs.py --data-dir data

Exit code 0 if all checks pass, 1 otherwise.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_COLUMNS = {
    "DimDate": ["DateKey", "Date", "Year", "Quarter", "MonthNumber", "MonthName"],
    "DimCustomer": ["CustomerKey", "CustomerName", "Segment", "Region"],
    "FactSales": [
        "SalesLineKey", "OrderNumber", "LineNumber", "DateKey", "CustomerKey",
        "Quantity", "UnitPrice", "DiscountPct", "NetAmount", "CostAmount",
    ],
}
AMOUNT_TOLERANCE = 0.01


@dataclass
class Result:
    name: str
    passed: bool
    detail: str
    examples: list[str] = field(default_factory=list)


def read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def is_blank(value: str | None) -> bool:
    return value is None or value.strip() == ""


def duplicates(values: list) -> list:
    return [v for v, n in Counter(values).items() if n > 1]


def check_columns(tables: dict) -> Result:
    missing = []
    for table, cols in REQUIRED_COLUMNS.items():
        header = tables[table][0]
        missing += [f"{table}.{c}" for c in cols if c not in header]
    if missing:
        return Result("Required columns", False, f"{len(missing)} missing column(s)", missing)
    return Result("Required columns", True, "All required columns present")


def check_dimension_keys(tables: dict) -> Result:
    problems = []
    for table, key in (("DimDate", "DateKey"), ("DimCustomer", "CustomerKey")):
        rows = tables[table][1]
        blanks = sum(1 for r in rows if is_blank(r.get(key)))
        dups = duplicates([r[key] for r in rows if not is_blank(r.get(key))])
        if blanks:
            problems.append(f"{table}.{key}: {blanks} blank")
        if dups:
            problems.append(f"{table}.{key}: {len(dups)} duplicated")
    if problems:
        return Result("Dimension keys unique", False, "; ".join(problems))
    counts = ", ".join(f"{t}: {len(tables[t][1]):,} rows" for t in ("DimDate", "DimCustomer"))
    return Result("Dimension keys unique", True, f"No blank or duplicate dimension keys ({counts})")


def check_date_continuity(tables: dict) -> Result:
    rows = tables["DimDate"][1]
    try:
        dates = sorted(date.fromisoformat(r["Date"]) for r in rows)
        mismatched = [
            r["DateKey"] for r in rows
            if r["DateKey"] != date.fromisoformat(r["Date"]).strftime("%Y%m%d")
        ]
    except (ValueError, KeyError) as exc:
        return Result("DimDate contiguous", False, f"Unparseable date: {exc}")
    gaps = []
    for prev, cur in zip(dates, dates[1:]):
        if cur != prev + timedelta(days=1):
            gaps.append(f"{prev} -> {cur}")
    if gaps or mismatched:
        detail = f"{len(gaps)} gap(s)/duplicate date(s), {len(mismatched)} DateKey mismatch(es)"
        return Result("DimDate contiguous", False, detail, gaps[:5])
    return Result(
        "DimDate contiguous", True,
        f"{len(dates):,} consecutive days from {dates[0]} to {dates[-1]}, DateKey matches Date",
    )


def check_fact_grain(tables: dict) -> Result:
    rows = tables["FactSales"][1]
    dup_keys = duplicates([r["SalesLineKey"] for r in rows])
    dup_grain = duplicates([(r["OrderNumber"], r["LineNumber"]) for r in rows])
    if dup_keys or dup_grain:
        return Result(
            "Fact grain unique", False,
            f"{len(dup_keys)} duplicated SalesLineKey, {len(dup_grain)} duplicated (OrderNumber, LineNumber)",
            [str(v) for v in (dup_keys + dup_grain)[:5]],
        )
    orders = len({r["OrderNumber"] for r in rows})
    return Result(
        "Fact grain unique", True,
        f"{len(rows):,} lines, one row per SalesLineKey and per (OrderNumber, LineNumber), {orders:,} orders",
    )


def check_blank_fact_keys(tables: dict) -> Result:
    rows = tables["FactSales"][1]
    blanks = {
        col: sum(1 for r in rows if is_blank(r.get(col)))
        for col in ("SalesLineKey", "OrderNumber", "LineNumber", "DateKey", "CustomerKey")
    }
    bad = {k: v for k, v in blanks.items() if v}
    if bad:
        return Result("Fact keys not blank", False, ", ".join(f"{k}: {v}" for k, v in bad.items()))
    return Result("Fact keys not blank", True, "No blank keys in FactSales")


def check_referential_integrity(tables: dict) -> Result:
    fact = tables["FactSales"][1]
    problems = []
    for fact_col, dim, dim_col in (
        ("DateKey", "DimDate", "DateKey"),
        ("CustomerKey", "DimCustomer", "CustomerKey"),
    ):
        dim_keys = {r[dim_col] for r in tables[dim][1]}
        orphans = sorted({r[fact_col] for r in fact if not is_blank(r.get(fact_col)) and r[fact_col] not in dim_keys})
        if orphans:
            problems.append(f"{fact_col}: {len(orphans)} key(s) missing from {dim}")
    if problems:
        return Result("Referential integrity", False, "; ".join(problems))
    return Result("Referential integrity", True, "Every FactSales DateKey and CustomerKey resolves to its dimension")


def check_amounts(tables: dict) -> Result:
    rows = tables["FactSales"][1]
    bad_numbers, negative, mismatched = [], [], []
    for r in rows:
        try:
            qty = int(r["Quantity"])
            price = float(r["UnitPrice"])
            disc = float(r["DiscountPct"])
            net = float(r["NetAmount"])
            cost = float(r["CostAmount"])
        except (TypeError, ValueError):
            bad_numbers.append(r["SalesLineKey"])
            continue
        if qty <= 0 or price < 0 or cost < 0 or not 0 <= disc < 1:
            negative.append(r["SalesLineKey"])
        expected = round(qty * price * (1 - disc), 2)
        if abs(expected - net) > AMOUNT_TOLERANCE:
            mismatched.append(r["SalesLineKey"])
    if bad_numbers or negative or mismatched:
        return Result(
            "Amounts consistent", False,
            f"{len(bad_numbers)} non-numeric, {len(negative)} out-of-range, {len(mismatched)} mismatched NetAmount",
            (bad_numbers + negative + mismatched)[:5],
        )
    total = sum(float(r["NetAmount"]) for r in rows)
    return Result(
        "Amounts consistent", True,
        f"NetAmount = Quantity x UnitPrice x (1 - DiscountPct) on every line; total NetAmount {total:,.2f}",
    )


def validate(data_dir: Path) -> list[Result]:
    tables = {}
    for table in REQUIRED_COLUMNS:
        path = data_dir / f"{table}.csv"
        if not path.exists():
            return [Result("Input files", False, f"Missing file: {path}")]
        tables[table] = read_csv(path)

    results = [check_columns(tables)]
    if not results[0].passed:
        return results
    results += [
        check_dimension_keys(tables),
        check_date_continuity(tables),
        check_fact_grain(tables),
        check_blank_fact_keys(tables),
        check_referential_integrity(tables),
        check_amounts(tables),
    ]
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate star-schema CSV files.")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args(argv)

    results = validate(args.data_dir)
    width = max(len(r.name) for r in results)
    for r in results:
        print(f"[{'PASS' if r.passed else 'FAIL'}] {r.name:<{width}}  {r.detail}")
        for ex in r.examples:
            print(f"         e.g. {ex}")
    failed = sum(1 for r in results if not r.passed)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

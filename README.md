# Power BI DAX Data Quality

A star-schema semantic model definition (TMDL), a documented DAX measure
library, and a Python script that validates the sample data before it is
loaded into Power BI. The focus is on the modelling choices that keep
measures correct and reports fast: a clear grain, single-direction filters,
and safe aggregation patterns.

All data is synthetic. The CSVs describe a fictional sales operation with
250 customers and about 13,850 order lines between January 2024 and
November 2026.

## Contents

```
.
├── data/
│   ├── DimDate.csv                  calendar, 2024-01-01 to 2026-12-31
│   ├── DimCustomer.csv              250 customers
│   └── FactSales.csv                order lines
├── model/
│   ├── tables/DimDate.tmdl          calendar dimension (date table)
│   ├── tables/DimCustomer.tmdl      customer dimension
│   ├── tables/FactSales.tmdl        sales fact, grain = one order line
│   └── relationships.tmdl           single-direction star relationships
├── dax/
│   ├── business_metrics.dax         base measures, ratios, % of total
│   ├── time_intelligence.dax        MTD, QTD, YTD, PY, YoY, MoM, rolling
│   └── data_quality_checks.dax      freshness, blank keys, orphans, duplicates
└── scripts/validate_model_csvs.py   referential integrity and grain checks
```

## Star-schema design principles

- **Declare the grain first.** `FactSales` has one row per order line,
  identified by `SalesLineKey` and by the business key
  (`OrderNumber`, `LineNumber`). Every measure is written with that grain in
  mind: `Order Count` uses `DISTINCTCOUNT ( FactSales[OrderNumber] )`
  because one order can have several lines.
- **Dimensions hold descriptive attributes, facts hold numbers and keys.**
  Customer and calendar attributes live in `DimCustomer` and `DimDate`, so
  they are stored once and reused by every fact.
- **Use a dedicated date table** and mark it as the model's date table.
  `DimDate` is contiguous, with no gaps, and covers every date in the fact
  table. Time-intelligence functions depend on this.
- **Hide technical columns.** Surrogate keys and foreign keys
  (`SalesLineKey`, `DateKey`, `CustomerKey`, `LineNumber`) are hidden and
  set to `summarizeBy: none`, so report authors use dimension attributes
  and explicit measures instead.
- **Sort text columns by their numeric counterpart.** `MonthName` is sorted
  by `MonthNumber`, `DayName` by `DayOfWeekNumber`.

## Single-direction filter propagation

Both relationships are many-to-one, from the fact table to a dimension, and
use the default single-direction cross-filter:

```
DimDate  1 ───> * FactSales * <─── 1  DimCustomer
```

Filters applied on `DimDate` or `DimCustomer` flow into `FactSales`.
Filters never flow back from the fact table into a dimension, and never
from one dimension into the other through the fact table. This keeps filter
behaviour predictable, avoids ambiguous paths, and performs better than
bidirectional relationships. When a measure genuinely needs the reverse
direction, it is enabled only inside that measure with `CROSSFILTER()`
rather than on the relationship.

## Safe aggregation patterns

- **Explicit measures over implicit aggregation.** Numeric fact columns
  that should not be summed by accident (`UnitPrice`, `DiscountPct`) have
  `summarizeBy: none`.
- **`DIVIDE` for every ratio.** `DIVIDE ( [Gross Margin], [Net Sales] )`
  returns BLANK instead of an error when the denominator is zero or blank.
- **`REMOVEFILTERS` for `% of Total`.** `Net Sales % of Grand Total`
  divides by `CALCULATE ( [Net Sales], REMOVEFILTERS () )`.
  `Net Sales % of Region` removes only the customer-level columns, so the
  region and date filters stay in place.
- **Guard year-over-year comparisons.** `Net Sales YoY` returns BLANK when
  there is no prior-year value, instead of reporting the full current
  amount as growth.
- **Use variables.** Measures such as `Net Sales YoY %` and
  `Net Sales Rolling 3M` compute intermediate results once with `VAR`,
  which is easier to read and avoids repeating the same calculation.

## Data-quality measures

`dax/data_quality_checks.dax` contains measures for a model-health page:

| Measure | Purpose |
|---------|---------|
| `Last Sales Date`, `Data Age (Days)` | Latest order date in the fact table and how old it is |
| `Stale Data Flag` | 1 when the latest sale is older than the tolerated lag |
| `Blank Date Key Rows`, `Blank Customer Key Rows` | Fact rows with missing foreign keys |
| `Orphan Customer Keys`, `Orphan Date Keys` | Fact keys with no matching dimension row |
| `Duplicate Sales Line Keys`, `Duplicate Order Lines` | Rows that break the declared grain |
| `Duplicate Customer Keys` | Duplicate keys on the one side of the customer relationship |
| `Data Quality Status` | `PASS`, `STALE` or `FAIL` summary |

The sample CSVs are clean, so on this data every issue count is 0.
`Stale Data Flag` compares the latest sale (2026-11-30) with `TODAY()`,
so it reports staleness unless the model is evaluated close to that date.

## Validating the sample data

The Python script uses only the standard library (Python 3.9+):

```bash
python scripts/validate_model_csvs.py
```

Output on the committed sample data:

```
[PASS] Required columns       All required columns present
[PASS] Dimension keys unique  No blank or duplicate dimension keys (DimDate: 1,096 rows, DimCustomer: 250 rows)
[PASS] DimDate contiguous     1,096 consecutive days from 2024-01-01 to 2026-12-31, DateKey matches Date
[PASS] Fact grain unique      13,850 lines, one row per SalesLineKey and per (OrderNumber, LineNumber), 7,967 orders
[PASS] Fact keys not blank    No blank keys in FactSales
[PASS] Referential integrity  Every FactSales DateKey and CustomerKey resolves to its dimension
[PASS] Amounts consistent     NetAmount = Quantity x UnitPrice x (1 - DiscountPct) on every line; total NetAmount 15,536,320.27

7/7 checks passed
```

The script exits with `1` if any check fails.

## Using the model in Power BI

1. Create a `DataFolder` text parameter that points to the local `data`
   folder (the partitions read `DataFolder & "/FactSales.csv"` and so on).
2. Copy the table definitions from `model/tables/` and the relationships
   from `model/relationships.tmdl` into a TMDL view or a PBIP project's
   `definition` folder.
3. Mark `DimDate` as a date table on `DimDate[Date]`.
4. Add the measures from `dax/` to `FactSales`, or to a dedicated measure
   table.

## Performance Analyzer checklist

Use **View > Performance Analyzer** in Power BI Desktop, start recording and
refresh the visuals on a page. For each slow visual, review:

- [ ] **Model size.** Remove unused columns, especially high-cardinality
      text columns, and keep keys as integers.
- [ ] **Star schema.** Avoid snowflake chains and bidirectional
      relationships unless a measure requires them.
- [ ] **DAX time vs. source time.** If DAX time dominates, look for
      iterators over large tables, nested `FILTER` on whole tables, and
      measures that repeat the same expression instead of using `VAR`.
- [ ] **Filter arguments.** Prefer filtering columns
      (`DimCustomer[Region] = "West"`) over filtering whole tables.
- [ ] **Visual count.** Reduce the number of visuals per page; each visual
      sends its own queries.
- [ ] **Card and table visuals.** Replace row-level detail that is not
      needed with aggregated measures.
- [ ] **Custom visuals.** Test whether a slow visual is a custom visual by
      swapping it for a built-in one.
- [ ] **DirectQuery sources.** If query time dominates, check folding in
      Power Query and review the source query plan.
- [ ] **Re-measure.** Clear the cache (Performance Analyzer > Clear cache,
      or restart Desktop) before comparing before/after timings.

## License

[MIT](LICENSE)

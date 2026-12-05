# 02 — Economic Cost, Material Valuation & Savings Methodology

> **No Fabricated Prices or Margins:** Zero factory prices, scrap resale rates, or margins are invented. All financial inputs are versioned parameters governed by [FIN_TPL_01](templates/FIN_TPL_01_Material_and_Recovery_Valuation.csv), [FIN_TPL_02](templates/FIN_TPL_02_Rework_Disposal_and_Downgrade_Rates.csv), and [FIN_TPL_04](templates/FIN_TPL_04_Financial_Scenario_Assumptions.csv).

## 1. Material Valuation & Physical Disposition Lifecycle

- Separates **material acquisition cost**, **material issued cost**, **actual consumed material** (`issued - returned + delta_WIP`), **inventory valuation**, **WIP**, **returned material**, and **recoverable scrap** (`INVENTORY_NRV` strictly separated from `REALIZED_SALE_PROCEEDS`).
- Inventory valuation methods (`FIFO`, `WEIGHTED_AVG`, `STANDARD`) are operation-dependent requirements for inventory/WIP valuation — **not** universal prerequisites for direct cash expenses (disposal hauling, invoiced utilities).
- `rework_routing` is an **intermediate disposition** tracked by `disposition_id` lifecycle so incremental rework cost is never double-counted alongside full raw-material scrap loss.

## 2. Preserved Synthetic Economic Benchmarks (Qualified Interpretation)

- **Net Accounting/Cash Waste & Rework Cost (`KPI-W11`):** **`1,840.00 CUR`** ($1,800 - 250 + 20 + 270\text{ CUR}$).
- **Downgrade Revenue Loss vs Contribution-Margin Impact:** **`350.00 CUR`** revenue loss vs **`330.00 CUR`** contribution-margin loss (accounting for variable selling-cost differences).
- **Combined Management Figure (`2,190.00 CUR`):** Mixing `1,840.00 CUR` (accounting/cash) + `350.00 CUR` (opportunity loss) is strictly a **management decision-support figure**, NOT a universally valid accounting cost measure.

## 3. Six Savings Classifications & Nine Comparison Controls

Distinguishes **(1)** Observed cost reduction, **(2)** Normalized cost improvement, **(3)** Hypothetical scenario savings (`SCENARIO_CALCULATION`, never realized savings), **(4)** Avoidable cost reduction, **(5)** Attributable realized savings (requiring volume, mix, quality, price, tariff, operating-condition, period, coverage, and accounting-basis controls), and **(6)** Opportunity value.

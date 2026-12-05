# 03 — Configurable Electricity Tariff & Shared Utility Allocation Specification

> **No Invented Egyptian Tariffs:** Zero current Egyptian electricity tariffs or demand charges are invented. All tariff and shared-utility allocation parameters are captured via [FIN_TPL_03](templates/FIN_TPL_03_Electricity_Tariff_and_Shared_Utility_Allocation.csv) with conditional requiredness documented in [TX_BA_DEF_Financial_Parameter_Template_Dictionary.csv](tables/TX_BA_DEF_Financial_Parameter_Template_Dictionary.csv).

## 1. Electricity Tariff Billing Model (`KPI-E02`)

$$C_{\text{elec}}(B) = \sum_t (E_t \times r_t) + C_{\text{demand}}(B) + C_{\text{fixed}}(B) + C_{\text{other}}(B) + C_{\text{tax}}(B)$$

- Supports **flat**, **TOU** (with explicit `billing_period_timezone` and `tou_window_schedule`), and **tiered** (`tiered_threshold_kwh`) consumption rates, **demand charges** (`demand_integration_window_min`, `kW` vs `kVA`, `contractual_demand_min_rule`), **fixed charges**, **other documented charges**, and **taxes** (`taxable_base_definition`), with effective periods and `supersedes_id` lineage.
- **Avoidability & Contractual Minimums (`TX-BA-C-R04`):** Marginal avoidable savings come from variable energy charges only; fixed and demand charges are NOT automatically avoidable, and even a reduction in metered peak demand does **not** necessarily lower the demand charge when contractual demand minimums or ratchet clauses apply.

## 2. Shared Utility Allocation & Conservation (`KPI-E08`, `D-TX-03`, `TX-BA-F-R03`)

- Separates `MEASURED_QUALIFIED` (direct machine drive & shared compressor header), `ALLOCATED_FROM_MEASURED` ($E_{\text{shared}} \times s_i$, never labeled direct measured), `ALLOCATED_LOSS_RESIDUAL` ($E_{\text{shared}} \times (1 - \sum s_i)$), and `THEORETICAL_ESTIMATE` (diagnostic only — NOT universally an upper bound without engineering evidence).
- **Explicit Conservation Tolerance & Duplicate-Consumer Guard (`TX-BA-F-R03`):**
  - Enforces $0 \le s_i \le 1$ and $\sum s_i \le 1.0 + 10^{-9}$ (`ALLOCATION_CONSERVATION_TOLERANCE = 1e-9`). Any material excess ($\sum s_i > 1.0 + 10^{-9}$) is rejected (`ALLOCATION_SHARES_EXCEED_ONE`). Within the floating-point rounding band ($1.0 < \sum s_i \le 1.0 + 10^{-9}$), `residual_share` and `residual_kwh` are clamped cleanly to `+0.0` (never `-0.0`).
  - Duplicate consumer identifiers are explicitly rejected with `DUPLICATE_CONSUMER_IDENTIFIER`, distinct from general reporting-population overlap (`OVERLAPPING_CONSUMER_POPULATION`).
- **Residual Interpretation (`TX-BA-C-R04`):** An arithmetic unallocated utility residual does **NOT** by itself establish confirmed physical leakage or loss; physical cause requires dedicated instrumentation/audit.

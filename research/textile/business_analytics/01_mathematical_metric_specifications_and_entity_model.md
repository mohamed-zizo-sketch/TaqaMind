# 01 — Formal Mathematical Metric Specifications & Conceptual Entity Model

## 1. Complete 28-Metric Catalog & Formula vs Executable Coverage Separation

- **Formula Specification Coverage (`28 / 28`):** [TX_BA_DEF_Final_Metric_Catalog.csv](tables/TX_BA_DEF_Final_Metric_Catalog.csv) defines `23` industrial KPIs (`KPI-W01`, `KPI-W02A` planned-denom vs `KPI-W02B` actual-denom, `KPI-W03`..`KPI-W12`, `KPI-E01`..`KPI-E10`) plus `5` explicit descriptive-proxy identities (`PROXY-W01`..`PROXY-W03`, `PROXY-K01`..`PROXY-K02`).
- **Complete Symbol & Field Traceability:** All `61` mathematical input symbols across all `28` metrics are bound in [TX_BA_DEF_Complete_Metric_Symbol_Binding_Register.csv](tables/TX_BA_DEF_Complete_Metric_Symbol_Binding_Register.csv) and defined at field level in [TX_BA_DEF_Field_Level_Semantics_and_Entity_Register.csv](tables/TX_BA_DEF_Field_Level_Semantics_and_Entity_Register.csv) (`42` field definitions, reconciling `PublicProxyRecord` and `N:1` `ProductionObservation`).
- **Reconciled Expressions (`TX-BA-C-R03`):**
  - `KPI-E02` explicitly includes `other_charges`: `SUM(kwh_t * rate_t) + demand_charge + fixed_charge + other_charges + taxes`.
  - `PROXY-K02` is `100 * valid_target_row_count / total_raw_row_count` (`8120 / 12569 * 100 = 64.60%` numerical recorded-target coverage — NOT scientific observation qualification).
  - Non-percentage intensity metrics (`KPI-W08`, `KPI-E03`, `KPI-E04`, `KPI-E09`) use `DIV(SUM(num), SUM(den))` without `* 100`.
- **Executable Verification Coverage & Metric-Level Traceability (`TX-BA-F-R04`):** [TX_BA_DEF_Mathematical_Specification_Assurance_Register.csv](tables/TX_BA_DEF_Mathematical_Specification_Assurance_Register.csv) separates `SPECIFIED` (`28/28`) from `EXECUTED_SYNTHETIC_OR_PROXY_REFERENCE` (`14/28` representative metrics across all distinct operation families) vs `SPECIFIED_ONLY_NOT_INDIVIDUALLY_EXECUTED` (`14/28` requiring factory acquisition). [TX_BA_DEF_Executable_Metric_Coverage_Traceability.csv](tables/TX_BA_DEF_Executable_Metric_Coverage_Traceability.csv) explicitly maps every one of the `14` executed metrics to its exact harness function, executed scenario or walkthrough ID, and provenance-consistent compatibility/presentation gate check. Formula coverage is never conflated with executable or industrial verification.

## 2. Numerical, Aggregation & Coverage Semantics

- Individual observation-level denominator validation (`d > 0` for positive-denominator ratios), overflow-safe physical quantity coverage (`(sum_d / total_valid_positive_d) * 100.0`), `NOT_APPLICABLE_SIGNED_DENOMINATOR` when `require_positive_denominator=False`, controlled `REPRESENTATIONAL_OVERFLOW` for extreme integers (`10**400`), and strict JSON finite-number compliance (`allow_nan=False`).

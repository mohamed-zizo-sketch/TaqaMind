# TaqaMind — Iron Manufacturing Scientific Decisions & Unresolved Assumptions Register

**Document ID:** `IRON_Scientific_Decisions`
**Sector / Domain:** `iron_manufacturing`
**Branch:** `feature/iron_manufacturing/sector-readiness-wp10` (parent `origin/develop` @ `5455cc8fd8114aaea7057f63ea1bfc708d91667a`)
**Compatibility Baseline Audited:** `origin/feature/core/wp05-model-specific-preprocessing` @ `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
**Date:** 2026-11-30

> **Integrity Notice:** This document preserves all approved V1 target definitions and `ConfirmationStatus.UNCONFIRMED` defaults. No target semantics, waste classifications, or Energy V2 utilization fallbacks have been unilaterally altered during Checkpoint B technical migration. Synthetic fixtures verify mathematical formulas and software contracts ONLY and never establish real Egyptian factory predictive validity.

---

## 1. Decision Request SDR-IRON-01: Energy V2 Missing-Utilization Behavior (`IR-R04`)

### 1.1 Current State & Why Migration Was Deferred
- **Feature:** `theoretical_nameplate_energy_kwh` (`src/taqamind/domains/iron_manufacturing/energy_contracts.py:137-153`, `common/energy_formulas.py:9-28`)
- **Current Formula:** `rated_kw * planned_duration_hr * (planned_utilization_pct.fillna(100.0) / 100.0)`
- **Observed Limitation on WP05 (`27cce63`):** The approved Core `RowLocalExpr` language (`core/feature_engineering/row_local.py`) does **not** include a `CoalesceExpr` or `IsNullExpr` node (`WhereExpr` unconditionally masks `cond_bool.isna()` to `pd.NA` at `row_local.py:212`). Consequently, **no exact declarative `RowLocalExpr` exists** that preserves the current `100%` utilization fallback when `planned_utilization_pct` is missing.
- **Checkpoint B Compliance Action:** Per Checkpoint B mandatory condition `IR-R04`, the existing `100%` utilization fallback in `common/energy_formulas.py` and `energy_contracts.py` has been **strictly preserved untouched**. Changing fallback behavior is a scientific and contract-semantics decision, not a technical refactor.

### 1.2 Assessment of Alternatives (None Enabled by Default)

| Criterion | Alternative A: Preserve Explicit 100% Utilization Fallback | Alternative B: Propagate Missing Utilization (`pd.NA`) | Alternative C: Require Explicit Planned Utilization (`required=True, nullable=False`) | Alternative D: Process-Specific Configured Default Utilization (Factory Config Parameter, e.g., EAF/Rolling/Scrap) |
|---|---|---|---|---|
| **Feature Meaning** | Full rated nameplate ceiling (`rated_kw * planned_duration_hr`) when planned utilization is omitted; actual planned load envelope when supplied. **Not a universal physical upper bound** (transformer short-term overload / tap-changer boost can exceed continuous nameplate rating). | Defined strictly when all three inputs (`rated_kw`, `planned_duration_hr`, `planned_utilization_pct`) are explicitly provided; `pd.NA` otherwise. | Always represents an explicitly scheduled power utilization envelope prior to execution (`t <= t0`). | Factory-approved nominal load factor per process/vessel (e.g., documented EAF transformer utilization profile from plant electrical engineering). |
| **Prediction-Time Availability (`t <= t0`)** | Available whenever `rated_kw` and `planned_duration_hr` are present; hides missingness of `planned_utilization_pct`. | Available at `t <= t0`; preserves explicit missingness indicator for downstream model-specific preprocessing. | Available only for factories whose MES/ERP explicitly schedules power utilization before execution; blocks factories lacking this field. | Available at `t <= t0` once factory engineering signs off asset-level nominal utilization during onboarding. |
| **Bias & Statistical Impact** | **High upward denominator bias** for EAF (typical power-on duty across tap-to-tap is substantially below 100% due to charging, refining, and tapping intervals). Mixes two physically distinct scales (partial-load envelope vs 100% continuous rating) inside one predictor column. | Eliminates artificial 100% spikes; linear/tree models use post-split training-median imputation + explicit missing indicator (WP05 `CandidatePreprocessor`). | Zero imputation bias, highest physical fidelity, but risks onboarding friction when planned utilization is unrecorded. | Low bias if calibrated from historical plant metering, but risks data leakage if computed from post-split data unless strictly configured externally. |
| **Missing-Value Handling** | Silent constant substitution (`100.0`) inside feature engineering before splitting. | Native `pd.NA` propagation through declarative `RowLocalExpr`; handled strictly post-split by `CandidatePreprocessor`. | Rejected at semantic validation (`MissingValuePolicy.REJECT`). | Explicit documented factory constant (still requires declarative `CoalesceExpr` or pre-ingestion config resolution). |
| **Historical Artifact Compatibility** | Preserves V2 `2.0.0` numeric outputs bit-for-bit on existing synthetic fixtures. | **Breaking change** for rows where `planned_utilization_pct` is null (`NaN` vs `rated_kw * duration`). | **Breaking change** for datasets omitting `planned_utilization_pct` or containing nulls. | **Breaking change** relative to hardcoded `100.0`. |
| **Historical Rate Denominator Compatibility (`MeasuredHistoricalRateEstimator`)** | Always produces a positive finite denominator (even when utilization is unmeasured — **must NOT be treated as a measured physical quantity!**). | **Critical WP05 Interaction:** `MeasuredHistoricalRateEstimator.predict()` (`core/automl/trainer.py:261`) **rejects non-finite / missing denominators** (`PreprocessingError`). If `theoretical_nameplate_energy_kwh` is `pd.NA` at prediction time, Historical Rate baseline fails unless either utilization is required (Alt C) or the rate denominator is changed to an always-present planned quantity (`rated_kw * planned_duration_hr` or `planned_total_metallic_charge_t`). | Fully compatible with `MeasuredHistoricalRateEstimator` because denominator is always finite and strictly positive. | Compatible with `MeasuredHistoricalRateEstimator`, provided the configured constant is strictly positive and explicitly flagged as a nameplate-envelope proxy rather than a measured meter reading. |
| **Required Contract Version Change** | None (`2.0.0`), but requires Shared Core `CoalesceExpr` (`CIR-IRON-004`) to become WP05-declarative. | Minor/Major contract bump (`2.1.0` or `3.0.0`) + Historical Rate denominator alignment. | Major contract bump (`3.0.0`) (`required=True`, `nullable=False`). | Major contract bump (`3.0.0`) + factory asset metadata schema. |

### 1.3 Scientific Recommendation (Awaiting Sector-Owner & Core Approval)
Before WP12 Energy V2 runtime work begins:
1. Decouple the **Historical Rate denominator** from nullable `planned_utilization_pct` (e.g., evaluate `planned_nameplate_capacity_kwh = rated_kw * planned_duration_hr` or throughput mass `planned_total_metallic_charge_t` as an always-present pre-production denominator — never treating an imputed utilization denominator as a measured physical quantity).
2. Decide formally between **Alternative B** (declarative `pd.NA` propagation + decoupled rate denominator) and **Alternative A** (requesting `CoalesceExpr` under `CIR-IRON-004`).

---

## 2. Historical Rate Denominator Semantics

| Process & Module | Target & Unit | Declared Rate Denominator | Denominator Availability (`t <= t0`) | Physical Meaning of Rate | WP05 `MeasuredHistoricalRateEstimator` Compatibility |
|---|---|---|---|---|---|
| EAF Meltshop (V1 Waste) | `metallic_waste_loss_t` (`metric_ton`) | `planned_total_metallic_charge_t` (`metric_ton`, derived `required=True, nullable=False`) | Strictly pre-production (`planned_scrap_mass_t + planned_dri_mass_t`) | Metallic waste mass per ton of planned metallic charge (`%`) | **Fully Compatible** — always finite and strictly positive (enforced by contract `min > 0` and `EAF_ZERO_TOTAL_CHARGE`). |
| Rebar Hot Rolling (V1 Waste) | `total_rolling_waste_kg` (`kg`) | `planned_input_billet_mass_kg` (`kg`, derived `required=True, nullable=False`) | Strictly pre-production (`planned_input_billet_mass_t * 1000`) | Rolling waste mass per kg of planned input billets (`%`) | **Fully Compatible** — unit-aligned (`kg/kg`), always finite and strictly positive. |
| Scrap Yard Reception (V1 Waste) | `total_contaminant_kg` (`kg`) | `gross_delivery_mass_kg` (`kg`, recorded `required=True, nullable=False`) | Pre-inspection entry weighbridge (subject to Section 4.3 tare confirmation) | Non-metallic contaminant share of delivery mass (`%`) | **Fully Compatible** — unit-aligned (`kg/kg`), always finite and strictly positive. |
| Energy V2 (All 3) | `total_electrical_energy_kwh` (`kWh`) | `theoretical_nameplate_energy_kwh` (`kWh`, derived `required=False, nullable=True`) | Pre-production nameplate envelope (NOT a measured physical energy input) | Ratio of metered active energy to theoretical nameplate envelope (`ratio`) | **Conditional (See SDR-IRON-01):** Compatible only while non-null; if null utilization propagates `pd.NA`, `MeasuredHistoricalRateEstimator` will reject prediction rows. |

---

## 3. Decision Request SDR-IRON-02: UTC vs Local Shift Hour (`IR-R05`)

- **Current Contract (`scrap_yard_reception.py:228-240`):** `entry_hour_of_day` extracts the **UTC hour (`0-23`, nullable `Int64`)** from `entry_ts`.
- **Checkpoint B Action:** Preserved UTC extraction across both `develop` and WP05 (`DatetimePartExpr(column="entry_ts", part=DatetimePart.HOUR)`), aligned dtype strictly to nullable `Int64`, and added tests covering UTC (`Z`), positive offsets (`+02:00`), negative offsets (`-05:00`), naive timestamps, and strict invalid-timestamp rejection.
- **Proposed Future Versioned Feature (NOT enabled in V1):**
  - Egyptian steel plants operate shift rotations in local time (`Africa/Cairo`: `UTC+2` standard time, `UTC+3` during reinstated Egyptian Daylight Saving Time, late April through late October).
  - If plant operations confirm arrival-shift effects (e.g., night-shift visual inspection bias or morning truck queues), introduce a **separate versioned feature** `entry_local_hour_cairo` (contract `1.1.0`+) using explicit `ZoneInfo("Africa/Cairo")` conversion with documented DST spring-forward/fall-back handling rather than silently mutating `entry_hour_of_day`.
  - `CIR-IRON-004` (timezone parameter in Core `DatetimePartExpr`) remains **advisory** until factory data justifies local-hour modeling.

---

## 4. Mass-Balance Boundaries & Target Confirmation Requirements (`IR-R03`)

All 6 task targets (3 V1 Waste + 3 V2 Energy) remain **`ConfirmationStatus.UNCONFIRMED`** by default. Production training is blocked until actual factory sign-off is supplied.

### 4.1 EAF Primary Meltshop (`eaf_meltshop`)
- **Open Mass Balance:** EAF melting is an **open metallurgical system** involving Fe oxidation to FeO in slag, volatile Zn/Fe capture in baghouse dust, lime/dolomite/carbon/refractory additions, and liquid steel **hot heel** retained in the EBT vessel between consecutive heats.
- **Unresolved Accounting Items Requiring Factory Sign-Off:**
  1. **Hot-Heel Inventory Carryover:** Whether heat-level mass balance subtracts estimated hot-heel delta or leaves inter-heat variance inside `metallic_waste_loss_t`.
  2. **Slag & Baghouse Dust Accounting:** Whether slag iron oxide loss and baghouse dust are weighed directly, reconciled per campaign, or inferred as mass-balance residual (`charge - tapped`).
  3. **Ladle Skull & Recoverable Metallic Material:** Whether recovered ladle skulls, pit scrap, and returned unused scrap baskets are credited back (excluded from waste) or booked as gross loss.
  4. **Wet vs Dry Contamination Basis:** Whether `expected_scrap_contaminant_pct` is measured on wet gross scrap weight (as assumed by `planned_scrap_mass_t * pct / 100`) or dry basis.
  5. **Existing 115% Sanity Threshold (`eaf_meltshop.py:625`):** Retained untouched as a coarse unit-mixup guard (`kg` vs `metric_ton`). It is **not** a metallurgical yield limit and does not establish physical validity below 115%.

### 4.2 Rebar Hot Rolling Mill (`rebar_hot_rolling`)
- **Loss Stream Heterogeneity:** `total_rolling_waste_kg` combines physically distinct streams: **crop ends** (recoverable revert scrap remelted in integrated EAF mills), **cobble scrap** (episodic stand jams, recoverable as revert scrap), **mill scale** (irreversible FeO/Fe3O4 oxidation loss), and **quality rejects** (dimensional/mechanical non-conformance).
- **Unresolved Accounting Items Requiring Factory Sign-Off:**
  1. **Recoverable Revert vs Irreversible Loss:** Confirm whether plant KPIs track total conversion scrap (including remelted crop ends/cobbles) or only non-recoverable scale + external scrap.
  2. **Estimated vs Directly Weighed Mill Scale:** Confirm whether `mill_scale_kg` is weighed from scale pits or estimated as a fixed percentage of input billet mass (if formulaically imputed, ML targets would contain artificial deterministic leakage).
  3. **Planned vs Actual Input Mass Threshold (`rebar_hot_rolling.py:456`):** The existing rule (`total_rolling_waste_kg > planned_input_billet_mass_t * 1000.0`) is retained as a coarse sanity check. Because `planned_input_billet_mass_t` is a *planned* schedule input while `total_rolling_waste_kg` is a *realized* post-roll output, this check does **not** universally prove physical impossibility when actual charged billets exceed the initial schedule (e.g., mid-campaign lot additions) without validating lot-accounting boundaries.

### 4.3 Scrap Yard Reception (`scrap_yard_reception`)
- **Prediction Decision Point:** Strictly pre-inspection at entry weighbridge (`t <= t0`), prior to unloading inspection and exit weighing.
- **Unresolved Accounting Items Requiring Factory Sign-Off:**
  1. **Gross Loaded Vehicle Weight vs Known Tare vs Net Scrap Mass:** In real weighbridge operations (including the public EU Horizon ALCHIMIA reference schema), gross vehicle weight is measured at entry (`EntryDate`) while net scrap weight (`Gross - Tare`) is often finalized only after unloading (`ExitDate`). **Post-unloading net scrap mass MUST NEVER enter the pre-inspection prediction task** unless vehicle tare is authoritatively known prior to unloading (e.g., pre-registered fleet tare).
  2. **Contaminant Measurement Method:** Confirm whether `soil_kg`, `water_kg`, and `other_kg` are physically weighed or inspector-estimated percentage deductions.
  3. **Exact Zero-Contaminant Observations:** Clean scrap loads legitimately record `0.0 kg` contaminant deduction; exact zeros are preserved untouched in validation, cleaning, and hurdle modeling.

---

## 5. Formal Unresolved Industrial Assumptions Register (Section 19)

| ID | Assumption / Data Gap | Affected Process(es) | Risk if Unresolved | Verification Owner |
|---|---|---|---|---|
| `ASM-IRON-01` | No real Egyptian steel mill historical CSVs onboarded yet; all current validation uses synthetic fixtures (and EU ALCHIMIA public reference schema for Scrap Yard). | All 3 processes (V1 & V2) | Synthetic tests cannot establish real industrial accuracy, noise floor, or missingness patterns. | Partner Egyptian Mill + Sector Lead |
| `ASM-IRON-02` | EAF hot-heel inventory carryover accounting across consecutive heats. | `eaf_meltshop` | Autocorrelated target noise or systematic mass-balance offset. | Meltshop Metallurgy Owner |
| `ASM-IRON-03` | EAF ladle-skull and returned-scrap crediting policy. | `eaf_meltshop` | Misclassified recoverable steel inflated as waste. | Meltshop QA / Finance |
| `ASM-IRON-04` | Rebar mill-scale direct weighing vs fixed-percentage estimation. | `rebar_hot_rolling` | Formulaic proxy leakage in `total_rolling_waste_kg`. | Rolling Mill QA |
| `ASM-IRON-05` | Rebar recoverable crop-ends/cobbles vs irreversible loss boundary. | `rebar_hot_rolling` | Ambiguous financial/sustainability interpretation of predictions. | Rolling Mill Operations |
| `ASM-IRON-06` | Scrap-yard weighbridge gross vs known-tare vs post-exit net mass timing. | `scrap_yard_reception` | Subtle temporal leakage if ERP exports post-exit net weight as `gross_delivery_mass_kg`. | Scrap Yard Logistics |
| `ASM-IRON-07` | Cairo local shift time (`Africa/Cairo`, UTC+2 / UTC+3 DST) vs UTC `entry_hour_of_day`. | `scrap_yard_reception` | Seasonal 1-hour DST shift or offset relative to plant shift schedules. | Scrap Yard Ops + Core Team |
| `ASM-IRON-08` | Multi-furnace (`EAF_1`/`EAF_2`) & multi-mill (`MILL_A`/`MILL_B`) interleaved production order timestamps under strict REM-04 `GROUP_TEMPORAL` boundaries (`train.max() < validation.min()`). | `eaf_meltshop`, `rebar_hot_rolling` | Legitimate concurrent factory orders may fail strict temporal boundary checks. | Industrial ML Lead + Core Team |
| `ASM-IRON-09` | V2 Energy `planned_utilization_pct` availability and missing-value fallback (`SDR-IRON-01`). | All 3 Energy V2 tasks | Upward nameplate bias vs `MeasuredHistoricalRateEstimator` missing-denominator failures. | Plant Electrical Engineering |
| `ASM-IRON-10` | Factory-specific waste sanity bounds (current 115% EAF / 100% Rebar are unit-mixup guards, not plant yield limits). | `eaf_meltshop`, `rebar_hot_rolling` | Real plant outliers may require calibrated, factory-confirmed operational limits. | Factory Process Engineers |

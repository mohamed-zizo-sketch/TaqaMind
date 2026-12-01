# Food & Beverage Business Analytics — Shared Architecture, Core Boundary, Roadmap & OR Handoff

## 1. Proposed Shared Analytics Architecture (15 Candidate Components)

All components below are architectural proposals for future centralized implementation (no production classes, packages, or APIs are implemented here):

| Component | Responsibility | Trusted Inputs → Outputs | Validation Boundary & Failure Semantics | Required Regression Categories |
|---|---|---|---|---|
| 1. Analytical Result Contracts | Canonical `ResultStatus`, `ValueOrigin`, `definition_version`, lineage & limitations envelope | Qualified metric result → immutable contract | Reject unknown status/origin; withhold `VALID` on missing boundary | Status transitions, origin conflict, non-`VALID` zero suppression |
| 2. Unit & Quantity-Kind Validation | Enforce compatible `unit` and `quantity_kind` (never sum `kg` + `L` without approved density) | Observation unit/kind + metric spec → validated pair | `INVALID` (`INCOMPATIBLE_UNIT`, `INCOMPATIBLE_QUANTITY_KIND`) | Mass vs volume isolation, thermal MJ vs electrical kWh |
| 3. Canonical Scope | Isolate `tenant_id`, `factory_id`, `subsector`, `task_key`, `line_id`, `batch_id` | Authenticated actor + request scope → scoped filter | Reject cross-tenant/cross-task collisions | Cross-tenant isolation, multi-line filter parity |
| 4. Population Qualification | Verify eligibility rules (`first_pass_qty` vs authorized rework, excluded `is_what_if`) | Raw events + eligibility policy → qualified roster | `INVALID`/`PARTIAL` on unapproved rework inclusion | Rework eligibility toggle, `is_what_if` exclusion |
| 5. Expected Population Management | Compare `observed_support` vs independent `expected_support` (`ENT-EPOP`) | Expected roster + observed IDs → coverage ratio & status | `PARTIAL` or `UNAVAILABLE` if expected roster missing | Missing batches, extra cohorts, zero expected |
| 6. Aggregation Primitives | Scoped sum, ratio-of-sums, equal-event & weighted mean/SD, overflow-safe `_scaled_sum` | Validated finite quantities → finite scalar | `UNDEFINED` on zero denominator; `INVALID` on non-finite/overflow | Zero denom, empty roster, `1e308` overflow boundary |
| 7. Temporal Arithmetic | Timezone-qualified ISO datetimes, interval alignment, coincident peak demand | Interval timestamps + meter readings → aligned totals | Reject naive timestamps (`NAIVE_TIMESTAMP`) and overlapping intervals | DST/offset handling, late-arriving intervals |
| 8. Revision Handling | `record_revision` & `as_of_ts` historical reconstruction (`ENT-AREV`) | Revisioned records + `as_of_ts` → point-in-time snapshot | Flag historical invalidation if later correction superseded record | Late revision, superseded reading, as-of replay |
| 9. Financial Arithmetic | Exact `Decimal` (`ROUND_HALF_UP`), currency isolation, approved ledger/policy gate | `recognized_amount` + currency + `policy_approved` → financial scalar | `INVALID` on mixed currencies or unapproved policy (`UNRES-OWN-DEC-05`) | Mixed currency, unapproved tariff, exact half-up |
| 10. Comparison & Normalization | `product_mix_normalization` (`complete_population` vs `matched_cohort`) | Current groups + ref intensities/weights → mix & within-group delta | `INVALID` on extra groups in `complete_population` or negative weights | Extra group disclosure, zero weight, `1e308` overflow |
| 11. Prediction Monitoring | Core prediction provenance (`request_id`) vs matched actuals (`y_pred`, `y_act`) | Logged predictions + post-run actuals → error/drift metrics | Exclude `is_what_if` and failed scoring; disclose pending batches | Pending ground truth, missing-rate drift, lineage mismatch |
| 12. Scenario & Sensitivity | Isolated `WHAT_IF` evaluation without polluting `MEASURED_ACTUAL` or `RECOGNIZED_FINANCIAL` | Frozen baseline + hypothetical inputs → scenario delta | Strict `is_what_if` tagging and origin isolation | Zero denom in scenario, baseline immutability |
| 13. Provenance & Lineage | Bind source authority, meter topology (`ENT-MTOP`), and dataset/model version | Upstream lineage metadata → provenance envelope | Withhold `VALID` if required authority missing | Missing authority, broken parent-meter link |
| 14. Coverage & Readiness | Surface `readiness_classification` and `UNRES-*` prerequisites per metric | Metric readiness state → readiness badge & limitations | Never promote formula-verified metric to production-ready | `COLLECTION_MODE_ONLY` disclosure, unresolved prereqs |
| 15. Presentation Contracts | `render_metric_card` strict numeric validation (`int`/`float`/`Decimal` only, no `bool`/`str`), nonzero-safe formatting | Qualified result + `PresentationDefinition` → `RenderedCard` | Reject `bool`/`str` and `< 1e-12` underflow (`INVALID`) | `True`/`"12"`/`Decimal("1e-400")` regression, RTL Arabic parity |

## 2. Existing Shared Core Integration Boundary (WP09 `30fe6aa64c1cbf48342ebdcac25fc64b427e4a6f`)

- **Preserved Core Authorities:** Shared Core (`30fe6aa64c1cbf48342ebdcac25fc64b427e4a6f`) owns canonical identity, contract identity, dataset provenance, prediction provenance (`request_id`), model lifecycle, protected evaluation, active model authority, training authorization, and pipeline orchestration.
- **Pending Integration:** `WP10` (Food & Beverage sector readiness integration) remains **on hold** pending Textile Engineering acceptance and publication. Business Analytics research creates **no** alternative training, evaluation, or model promotion authority, and does not claim modern Shared Core integration into Food has occurred.

## 3. Proposed Future Implementation Roadmap (Pending Central Approval)

1. **WP10 Sector Integration:** Wire Food & Beverage adapters to Shared Core contracts (`d912bfd` -> `30fe6aa`).
2. **WP11 Waste V1 Freeze & WP12 Energy V2 Requirements:** Lock factory-signed sub-stream metering and energy boundaries.
3. **Shared Business Analytics Foundations:** Implement the 15 candidate shared primitives with cross-sector replay suites (Food + Iron + Textile).
4. **Food-Specific Adapters & Financial/MLOps Policies:** Implement Bakery/Dairy/Beverage rules once owner decisions (`UNRES-OWN-DEC-01..06`) are signed.
5. **Persistence Migration, App Integration & Industrial Verification:** PostgreSQL schema migration, UI integration, and paired factory validation.

## 4. Operations Research (OR) Handoff

Future prescriptive OR models (not implemented here) must strictly separate **decision variables** (production sequencing, batch sizing, line allocation, CIP scheduling within mandatory food-safety constraints) from **observed/exogenous parameters** (demand, installed capacity, material availability, changeover durations, waste exposure, energy intensity, financial coefficients). Predictive ML models (`COLLECTION_MODE_ONLY`) must never be assumed to establish causal intervention responses, and mandatory sanitation/food-safety limits are hard non-negotiable constraints.

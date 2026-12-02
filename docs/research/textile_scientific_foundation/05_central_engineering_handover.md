# 05 — Central Engineering Handover & DB/Backend Coordination

Shared Core architecture is preserved: **no separate Textile-specific ML, analytics, or optimization engines** are authorized. Every item below explicitly separates **Confirmed Scientific Requirements** from **Provisional Architectural Recommendations** (subject to `DB-R` and `BE-R` coordination).

## 1. Confirmed Scientific Requirements

- **`WP10-C4` & `WP12` (Energy):** Keep `weaving_energy_batches` and `knitting_energy_runs` in `COLLECTION_MODE_ONLY` until real sub-metered `kWh` observations + signed [FORM_02_MeasurementBoundary.md](forms/FORM_02_MeasurementBoundary.md) + closure of `D-TX-01`..`D-TX-03`. Enforce timezone-aware start/end timestamps (`end > start`), cumulative register reconciliation, rollover quarantine, supported `metering_boundary` values, and nullable `planned_utilization_pct` without a `100%` default.
- **`WP11` (Waste):** Keep `weaving_beam_batches` and `knitting_shift_runs` in `SCIENTIFIC_MODELABILITY_DEFERRED` until prospective factory collection + signed [FORM_01_TargetConfirmation.md](forms/FORM_01_TargetConfirmation.md) + closure of `D-TX-04`/`D-TX-05`. Preserve verbatim `yarn_count_raw_text` alongside structured yarn fields, enforce TaqaMind's `cm` tightness factor convention, and never substitute actual output for planned quantities.
- **Data Integrity & Audit Semantics:** Retain immutable raw records alongside an append-only correction provenance trail (`TPL_06`); quarantine all members of suspected `(factory_id, machine_id, observation_id)` duplicate groups without auto-deletion or promoting row 0; preserve `NULL` outcomes distinctly from confirmed `0.0` (`MEASURED_ZERO`); separate structural validation from independently approved scientific qualification.
- **Future Textile BA & OR *(Not Yet Authorized)*:** Reuse confirmed denominators, units, `NULL != 0` semantics, and Shared Core uncertainty-aware predictions.

## 2. Provisional PostgreSQL (`DB-R`) & Backend/API (`BE-R`) Recommendations

> The following implementation details are **provisional architectural recommendations** only — **not** finalized production database or API decisions. Final schema, constraint, indexing, and route designs remain subject to `DB-R` and `BE-R` workstream coordination.

- **Provisional `DB-R` Coordination Topics:** Potential use of `TIMESTAMPTZ` UTC columns, database `CHECK` constraints for temporal ordering, table partitioning by `(factory_id, production_date)`, composite indexes on `(factory_id, machine_id, batch_record_id/run_id)`, and proposed raw/curated/audit persistence schemas.
- **Provisional `BE-R` Coordination Topics:** Potential API route paths (e.g. readiness and validation dry-run endpoints), structured 4xx validation error payloads, two-stage prospective-vs-completed submission lifecycle, and machine-readable readiness flags blocking unauthorized training triggers.

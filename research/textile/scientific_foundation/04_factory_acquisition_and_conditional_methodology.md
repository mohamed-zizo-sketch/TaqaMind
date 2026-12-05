# 04 — Factory Acquisition Specification & Conditional Modeling Methodology

## Research-Stage Factory Acquisition Specification

This package is a **research-stage factory acquisition specification**, not a production-certified ingestion product or authentication/authorization framework. No factory contact or field metering deployment is authorized.

- **Six Collection Templates (`templates/`):** [TPL_01](templates/TPL_01_Shared_Factory_and_Machine_Reference.csv) through [TPL_06](templates/TPL_06_Data_Correction_and_Provenance_Log.csv), documented across all `110` fields in [TX_R_F_Semantically_Qualified_Field_Dictionary.csv](tables/TX_R_F_Semantically_Qualified_Field_Dictionary.csv).
- **22-Field Contract Gap Disclosure:** The six collection templates do **not** cover every accepted canonical contract field. Exactly `22` accepted contract fields not collected directly by current templates (e.g. derived indices, ambient conditions, speed/width fields) are preserved explicitly in [TX_R_F_Contract_Fields_Not_In_Templates.csv](tables/TX_R_F_Contract_Fields_Not_In_Templates.csv).
- **Owner Sign-Off Forms (`forms/`):** [FORM_01_TargetConfirmation.md](forms/FORM_01_TargetConfirmation.md) and [FORM_02_MeasurementBoundary.md](forms/FORM_02_MeasurementBoundary.md).
- **Research-Only Validator Boundary ([research_template_validator.py](reproducibility/research_template_validator.py)):**
  - Enforces required identifiers, supported `template_type`, supported `metering_boundary`, `planned_utilization_pct` in `(0, 100]` (nullable without `100%` default), non-negative cumulative registers for unidirectional meters, bidirectional `zero_vs_missing_flag` reconciliation, and rollover reconciliation (a rollover reference string never bypasses reconciliation).
  - Explicitly separates `STRUCTURALLY_VALID_CLAIMED_CONFIRMATION_UNVERIFIED` (when an input record merely claims `confirmation_status="APPROVED"`) from an explicitly synthetic research fixture (`SYNTHETIC_FIXTURE_QUALIFIED_OBSERVATION`), and never equates observation-level structural validation with dataset-level training qualification.
  - Quarantines all members of suspected `(factory_id, machine_id, observation_id)` duplicate groups while preserving all raw observations.

## Conditional Modeling & Evaluation Methodology (Existing Shared Core Families)

Once future factory data satisfy `QR-01`..`QR-11` and independent owner sign-off, empirical comparison across existing Shared Core model families (`Dummy`, `Historical Rate`, `Ridge`/`ElasticNet`, `RandomForest`, `HGB`/`XGBoost`, `Hurdle`) shall enforce:
- Qualified baselines, strictly training-only preprocessing and candidate eligibility, group-aware splitting, chronological evaluation where justified, protected test membership, original-unit physical errors (`MAE`, `RMSE`, `Bias`; no uncritical `MAPE`), zero-vs-positive stratification, group-aware uncertainty, and external factory generalization.
- **Hurdle Applicability Clarification:** A Hurdle model does **not** necessarily require proof of statistical zero inflation relative to a particular reference distribution. Its conditional applicability depends on genuine confirmed zero outcomes (`MEASURED_ZERO`), scientifically appropriate two-stage modeling, and adequate independent positive-event support. No empirical model superiority is claimed, and no universal minimum row or Lot count is mandated.

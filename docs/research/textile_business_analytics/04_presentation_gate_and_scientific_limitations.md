# 04 — Presentation Gate & Preserved Scientific Limitations

## 1. Bounded Compatibility Guard & Positive-Allowlist Presentation Gate (`TX-BA-C-R01`, `TX-BA-F-R01`, `TX-BA-F-R02`)

Implemented in [tx_ba_reference_harness.py](reproducibility/tx_ba_reference_harness.py) (`validate_homogeneous_compatibility` and `evaluate_presentation_gate`):
- **Strict Identifier Type Validation (`TX-BA-F-R01`):** `validate_homogeneous_compatibility` validates actual Python string types (`isinstance(v, str)`) **before** textual normalization for `units`, `currencies`, and `boundaries`, rejecting `None`, non-string values (e.g., ints/objects), empty strings, and whitespace-only identifiers without inferring valid metadata from object string representations. Legitimate synthetic currency labels (e.g., `CUR_SYNTH`) remain permitted inside explicitly synthetic contexts without claiming a production ISO currency or unit registry. Reconciles `allow_financial_only_metric=True` across compatibility and presentation evaluation.
- **No Unrestricted Fall-Through (`TX-BA-C-R01`):** Unknown `result_status`, unknown value origins (e.g. `"BOGUS"`), `INVALID_INPUT`, `THEORETICAL_ESTIMATE`, and `VERSIONED_FINANCIAL_PARAM` without physical provenance or explicit financial-only metric authority can **NEVER** default to `QUALIFIED_ACTUAL`.
- **Partial Financial Coverage Preservation (`TX-BA-F-R02`):** `PARTIAL_QUALIFIED_POPULATION` combined with qualified financial-only (`allow_financial_only_metric=True`) or mixed measured+financial inputs (`VERIFIED_AUTHORITY`) is explicitly classified as `QUALIFIED_ACTUAL_FINANCIAL_PARTIAL_COVERAGE` (never over-promoted to `QUALIFIED_ACTUAL_FINANCIAL`), and `PARTIAL_QUALIFIED_POPULATION` with physical-only measured inputs remains `PARTIAL_QUALIFIED_POPULATION`.
- **Genuine Zero vs Zero Substitution:** Explicitly separates `genuine_zero_display_permitted` (`True` for valid/qualified/diagnostic/scenario outcomes so genuine `0.0` waste is never suppressed) from `substitute_zero_for_invalid_or_missing_permitted` (always `False`).
- **Deferred ML vs Measured BA Separation:** `task_deferred=True` blocks `PREDICTED` outputs (`BLOCKED_DEFERRED_ML_TASK`, checked before scenario/mixed-origin precedence so deferred ML cannot bypass) while **never** blocking legitimate `MEASURED_QUALIFIED` descriptive analytics.
- **Provenance-Consistent Walkthroughs (`TX-BA-F-R04`):** All four synthetic task walkthroughs execute every listed metric directly through `validate_homogeneous_compatibility` (no hardcoded `compatibility_valid=True`) and pass the exact same `input_origin_map` into `evaluate_presentation_gate`.

## 2. Preserved Scientific Readiness, Contracts & Open Owner Decisions

- **Four-Task Scientific Dispositions (All `NOT_QUALIFIED` for Production ML Training):**
  - Weaving Waste V1 (`weaving_beam_batches`, `74970fe126ec5f1c89db13aa3120a915bbe9a220125ff0857ec8640222ed935f`): `SCIENTIFIC_MODELABILITY_DEFERRED`
  - Knitting Waste V1 (`knitting_shift_runs`, `ddcc82b1d5cf59728759b0d1b607bd9ddd17e14ea6ee9012df25d08aa1f2eb84`): `SCIENTIFIC_MODELABILITY_DEFERRED`
  - Weaving Energy V2 (`weaving_energy_batches`, `4f62714cdd98f8109eca6833df28b11a5c48895ea1fe6cb033155c2133f4c139`): `COLLECTION_MODE_ONLY`
  - Knitting Energy V2 (`knitting_energy_runs`, `3eb03196f8176199d7cc41efd59e3c2a5771a0ae97867d6d75c5f825d432d115`): `COLLECTION_MODE_ONLY`
- **All 10 Owner Decisions Preserved Unresolved:** `D-TX-01`..`D-TX-05` & `D-TX-BA-01`..`D-TX-BA-05` ([TX_BA_DEF_Scientific_and_Economic_Limitations_Register.csv](tables/TX_BA_DEF_Scientific_and_Economic_Limitations_Register.csv)). Synthetic tests never resolve owner decisions, recover the `5,150` corrupted yarn counts, pool Weaving datasets, or substitute nameplate energy / `100%` utilization.

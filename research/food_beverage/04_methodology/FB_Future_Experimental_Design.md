# Future Experimental Design & Shared Core Responsibilities (FB-R-C)

## 1. Evaluation Design (Aligned with WP04, WP06, WP07, WP08)
- **Splits & Grouping:** Strict temporal ordering (`production_timestamp`) combined with batch/line grouping (`batch_id`, `production_line_id`) and `factory_id` isolation. Never leak future batches into training or reuse protected `TEST` observations for model selection.
- **Metrics:** `MAE` (primary, physical units `kg`/`L`/`kWh`), `RMSE` (tail sensitivity), `Bias` (systematic over/under-prediction), and `WAPE` where denominator sum > 0. Never inject arbitrary epsilon adjustments to mask undefined metrics.
- **Protected Promotion:** Replacement promotion requires WP07/WP08 authoritative `ACTIVE` vs challenger comparison on the protected test cohort (`CIR-FB-002`).

## 2. Shared Core vs Sector Responsibilities
- **Shared Core (`WP04`–`WP09`):** Generic `DatasetContract` validation, `SafeCsvReader`, `RowLocalExpr`, `CandidatePreprocessor`, `ControlledAutoMLTrainer`, `ProtectedFinalEvaluator`, and `ModelRegistry` lifecycle.
- **Food & Beverage Sector (`WP10`–`WP12`):** Subsector scientific contracts (`bakery`, `dairy`, `beverage`), unit mappings, physical derived specs (`theoretical_nameplate_energy_kwh`), target confirmation governance, and factory-specific collection schemas (`FB-R-D`).

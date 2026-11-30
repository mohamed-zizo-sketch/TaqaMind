# Food & Beverage — Historical Rate Baseline Scientific Assessment (FB-R04)

**Date:** 2026-11-30
**Scope:** Food & Beverage V1 Waste Processes (`bakery`, `dairy`, `beverage`)
**Status:** **Conditional Scientific Investigation Only — NOT enabled in `default_training_configuration()` pending separate scientific approval**

---

## 1. Executive Summary

- `ModelFamily.HISTORICAL_RATE` is **not** currently included in V1 `default_training_configuration()` (`src/taqamind/domains/food_beverage/pipeline.py`). Per Checkpoint B direction, it remains **disabled** in production defaults.
- Under the published WP05 baseline (`27cce63`), `MeasuredHistoricalRateEstimator` computes the measured-only ratio of eligible training target sums to positive, finite, measured denominator sums:
  $$\hat{r} = \frac{\sum_{i \in \mathcal{E}} y_i}{\sum_{i \in \mathcal{E}} d_i}, \qquad \hat{y}_{\text{pred}} = \hat{r} \cdot d_{\text{pred}}$$
  where $\mathcal{E}$ contains training rows with finite targets and strictly positive, finite, non-imputed denominators ($d_i > 0$).
- All three Food & Beverage V1 Waste processes (`bakery`, `dairy`, `beverage`) predict **absolute avoidable waste** (`kg` or `L`), **not** percentages, and already define a `RateDefinition` whose denominator is a required, non-nullable, strictly positive (`minimum=1.0`, `MissingValuePolicy.REJECT`) pre-production planned batch size. Thus, all three processes are dimensionally and contractually **scientifically eligible** for `HISTORICAL_RATE` as an interpretable baseline — subject to process-owner sign-off on planned-denominator fidelity.

---

## 2. Process-by-Process Contract & Denominator Audit

| Process | Task ID | Target (Unit, Kind) | Proposed Physical Denominator (Unit) | Source & Availability | Missing Policy & Constraints | Scientific Interpretation of $\hat{r}$ |
|---|---|---|---|---|---|---|
| `bakery` | `pre_production_waste_kg` | `waste_quantity_kg` (`kg`, absolute mass) | `planned_batch_quantity_kg` (`kg`) | ERP / Production Schedule (`PRE_PRODUCTION`) | `required=True`, `nullable=False`, `REJECT`, `minimum=1.0` | Expected avoidable bakery waste mass per kg of planned batch output ($\text{kg waste} / \text{kg planned}$) |
| `dairy` | `pre_production_waste_kg` | `waste_quantity_kg` (`kg`, absolute mass) | `planned_batch_quantity_kg` (`kg`) | ERP / Production Schedule (`PRE_PRODUCTION`) | `required=True`, `nullable=False`, `REJECT`, `minimum=1.0` | Expected avoidable dairy waste mass per kg of planned batch output ($\text{kg waste} / \text{kg planned}$) |
| `beverage` | `pre_production_waste_l` | `waste_quantity_l` (`L`, absolute volume) | `planned_batch_volume_l` (`L`) | ERP / Bottling Schedule (`PRE_PRODUCTION`) | `required=True`, `nullable=False`, `REJECT`, `minimum=1.0` | Expected avoidable beverage liquid loss per liter of planned batch volume ($\text{L waste} / \text{L planned}$) |

### Key Scientific Guarantees Verified
1. **No Percentage-vs-Absolute Mismatch:** Targets are absolute quantities (`kg`, `L`), so $\hat{r} \cdot d_{\text{pred}}$ yields `kg` or `L` directly without accidental $\times 100$ or $/ 100$ scaling.
2. **No Denominator Fabrication:** All three denominators enforce `MissingValuePolicy.REJECT` and `minimum=1.0`, preventing WP05 from encountering missing, zero, or negative denominators or fabricating denominators via median imputation.
3. **No Scaling Distortion:** Under WP05 `CandidatePreprocessor` (`ModelFamily.HISTORICAL_RATE`), the single denominator column is kept in original contract units (`kg` or `L`) without centering or unit-variance scaling.
4. **No Post-Production Leakage:** All three denominators are `FeatureAvailability.PRE_PRODUCTION` scheduled quantities, and fitting uses training partition rows only (`PROTECTED_TEST` is never accessed).

---

## 3. Independent Hand-Calculated Numerical Example

Consider 3 eligible Bakery training batches:
- Batch 1: `planned_batch_quantity_kg = 1000.0 kg`, `waste_quantity_kg = 20.0 kg`
- Batch 2: `planned_batch_quantity_kg = 2000.0 kg`, `waste_quantity_kg = 40.0 kg`
- Batch 3: `planned_batch_quantity_kg = 1000.0 kg`, `waste_quantity_kg = 20.0 kg`

$$\hat{r} = \frac{20.0 + 40.0 + 20.0}{1000.0 + 2000.0 + 1000.0} = \frac{80.0}{4000.0} = 0.02\text{ kg waste / kg planned (2.0\%)}$$

For a new prediction batch with `planned_batch_quantity_kg = 1500.0 kg`:
$$\hat{y}_{\text{pred}} = 0.02 \times 1500.0 = 30.0\text{ kg}$$

*(Note: If `planned_batch_quantity_kg` were `0.0`, `-5.0`, or `NaN`, WP05 rejects the row upstream via `FeatureConstraints(minimum=1.0)` and `MissingValuePolicy.REJECT`, and `MeasuredHistoricalRateEstimator` independently rejects non-positive/non-finite denominators.)*

---

## 4. Recommendation & Conditions for Future Enablement

- **Current Action:** Keep `default_training_configuration()` in `pipeline.py` unchanged (`DUMMY_REGRESSOR` baseline + `RIDGE`, `RANDOM_FOREST`, `HIST_GRADIENT_BOOSTING` challengers).
- **Recommended Future Change (Separate Approval Required):** Once process owners confirm that `planned_batch_quantity_kg` / `planned_batch_volume_l` are never back-filled from actual finished output, `CandidateConfiguration(family=ModelFamily.HISTORICAL_RATE, role=CandidateRole.BASELINE)` may be added to `default_training_configuration()` as a second physics-grounded baseline alongside `DUMMY_REGRESSOR`.

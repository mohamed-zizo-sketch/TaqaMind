# Waste V1 — Historical-Rate Statistical Baseline Methodology (FB-R-C)

## 1. Ratio-of-Sums vs Arithmetic Mean of Batch Rates
The accepted TaqaMind `MeasuredHistoricalRateEstimator` computes:
$$\hat{r} = \frac{\sum_{i=1}^{n} w_i}{\sum_{i=1}^{n} q_i}, \qquad \hat{w}_{\text{new}} = \hat{r} \cdot q_{\text{new}}$$
where $w_i \ge 0$ is valid measured waste (`kg` or `L`) and $q_i > 0$ is the valid planned production denominator (`planned_batch_quantity_kg` or `planned_batch_volume_l`).

### Why Ratio-of-Sums Differs from Arithmetic Mean of Individual Rates
Consider two homogeneous batches:
- Batch 1: $q_1 = 100\text{ kg}$, $w_1 = 10\text{ kg}$ ($r_1 = 0.10$)
- Batch 2: $q_2 = 1000\text{ kg}$, $w_2 = 20\text{ kg}$ ($r_2 = 0.02$)
- **Ratio-of-sums:** $\hat{r} = (10 + 20) / (100 + 1000) = 30 / 1100 = 0.02727$ (mass-weighted, unbiased for total plant waste).
- **Arithmetic mean of rates:** $(0.10 + 0.02) / 2 = 0.06000$ (+120% upward distortion caused by small-batch noise!).

## 2. Scientific Guardrails
1. **Strict Positive Denominator:** $q_i \le 0$ or `NaN`/`inf` must raise `PreprocessingError` (verified in WP05 `MeasuredHistoricalRateEstimator`).
2. **Unit & Scope Homogeneity:** Never pool `kg` and `L`, and stratify by `(factory_id, product_category, production_line_id)` when product mix or equipment lines differ.
3. **Zero-Waste & Abnormal Events:** Genuine zeros remain in the numerator (`0.0`); missing targets must be excluded (not imputed as `0`); abnormal equipment-failure spikes should be flagged in collection metadata so they do not silently inflate steady-state rates.

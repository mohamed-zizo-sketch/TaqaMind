# Small-Data Modeling Methodology Under Scarcity (FB-R-C)

## 1. Eight Distinct Prediction Strategies (`A`–`H`)
These strategies are **not interchangeable**:
- **A. Measured historical descriptive statistics:** Mean/median/IQR of past factory batches (no predictive generalization claim).
- **B. Historical-rate statistical baseline:** Ratio-of-sums `sum(waste) / sum(planned_qty) * new_planned_qty` (interpretable Waste V1 baseline).
- **C. Engineering reference calculation:** Deterministic `E_reference = P_rated * t_planned * util/100` (not an ML model; requires no target training).
- **D. Physics-based process estimate:** Thermodynamic `Q = m * c_p * dT` or `E_cool = Q_cool / COP` (requires verified coefficients).
- **E. Calibrated empirical regression:** Regularized linear (`Ridge`, `ElasticNet`) fit on qualified factory batches.
- **F. Hybrid physics-informed empirical modeling:** Physics-derived features (`theoretical_nameplate_energy_kwh`) or residual calibration (`y_measured = E_ref + residual`), which **still requires measured targets**.
- **G. Transfer learning / domain adaptation:** Reusing feature schemas and physical constants across plants (NOT transferring pretrained weights across incompatible factories).
- **H. Full factory-specific supervised learning:** Tree ensembles (`RandomForest`, `HistGradientBoosting`, `XGBoost`) or `HurdleRegression`, justified **only** when effective sample size, positive-event support, and grouped/temporal validation pass exit criteria.

## 2. Accepted Shared Core Model Family Suitability Under Limited Data
- **`DummyRegressor`:** Mandatory lower-bound reference only.
- **`HistoricalRate`:** Primary interpretable baseline for homogeneous Waste V1 (requires positive denominator).
- **`Ridge` / `ElasticNet`:** Preferred initial parametric models for small-data Energy V2 (`n` planning scenario e.g. `30–100` independent batches) due to low variance and collinearity handling.
- **`RandomForest` / `HistGradientBoosting` / `XGBoost`:** High overfitting risk on small `n` or high-cardinality categoricals (`production_line_id`, `product_category`); defer until sufficient multi-period factory batches exist.
- **`Hurdle`:** Suitable for Waste V1 **only** when positive-waste events are sufficiently frequent to train both the classifier and positive regressor without collapse.

# Hybrid Physics-Informed Modeling & Transfer Learning Assessment (FB-R-C)

## 1. Hybrid Physics-Informed Approaches
- **Physics-Derived Input Features (Active in V2):** `theoretical_nameplate_energy_kwh` enters `Ridge` / `HistGradientBoosting` as a deterministic scaling feature.
- **Residual Learning (`y_measured = E_reference + f_residual(X)`):** Mathematically appealing, but **strictly requires measured factory energy `y_measured`** to compute residuals. It cannot bypass `COLLECTION_MODE_ONLY` when no measured targets exist.
- **Product/Line Calibration Factors:** Multiplicative or additive calibration (`y = alpha_line * E_ref + beta_line`) is interpretable and data-efficient once factory batches are collected.

## 2. Transfer Learning & Domain Adaptation Limits
- **Permitted Reuse:** Feature definitions, unit-safety rules, thermodynamic constants (`c_p`, `h_fg`), and preprocessing pipelines.
- **Prohibited Transfer:** Do NOT transfer pretrained parameters from restaurant kitchens (`DS-07`), pilot vegetable trials (`DS-02`), Norwegian facility boilers (`DS-06`), or one factory's lines directly to another factory's batch model. TaqaMind builds **factory-specific** models, not a universal pretrained model.

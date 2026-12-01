# Food & Beverage Business Analytics — Initial Scientific Foundation (Handoff Only)

*(Requires separate authorization after `FB-R-F` closure; no KPI engines or dashboards implemented here.)*

- **Analytical Domains:** Batch Waste Intensity (`kg/kg` or `L/L`), Specific Electrical Energy (`kWh/kg` or `kWh/L`), Material Yield & Evaporation Reconciliation, CIP & Changeover Overhead (`cip_product_loss`), Rejection/Giveaway Cost, Actual-vs-Predicted Monitoring, and Measurement Completeness (`record_revision` audit).
- **Boundary Rule:** Distinguish shared Core analytical primitives (time-series aggregation, actual-vs-predicted drift) from food-specific scientific definitions (never mix `kWh` with thermal `MJ` or liquid `L` with packaging `kg`).

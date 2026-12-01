# TaqaMind Food & Beverage — Final Scientific Foundation Report (`FB-R-F`)

*(Consolidating Checkpoints A–D without duplicating raw EDA; all six batch tasks remain `COLLECTION_MODE_ONLY`)*

## 1. Subsector Final Scientific Specifications
- **Bakery (`bakery_waste_v1`, `bakery_energy_v2`):**
  - *Waste V1 (`waste_quantity_kg`):* Avoidable dough/defect/trimming/spillage mass (`kg`), strictly excluding normal oven moisture evaporation (`m_evap`) and recoverable rework. Primary baseline: unit- & SKU/line-scoped ratio-of-sums `HistoricalRate` (`planned_batch_quantity_kg` denominator). Priority proposed predictors: `is_changeover_batch`, `flour_moisture_pct`.
  - *Energy V2 (`total_electrical_energy_kwh`):* Sub-metered active electrical energy (`kWh`) for defined `measurement_boundary_id`, strictly separated from gas/fuel oven thermal `MJ`. Initial small-data models: `Ridge` / `ElasticNet` on `theoretical_nameplate_energy_kwh` (Grade C reference) + `planned_dough_mass_kg`.
- **Dairy (`dairy_waste_v1`, `dairy_energy_v2`):**
  - *Waste V1 (`waste_quantity_kg`):* Transfer, CIP gray-zone product loss, filling loss, and spoilage (`kg`), excluding intended water evaporation and whey/cream by-products. Priority proposed predictors: `cip_cycle_preceding`, `raw_milk_total_solids_pct` (wet basis). Do NOT generalize spray-drying (`DS-05`) yield to all dairy waste.
  - *Energy V2 (`total_electrical_energy_kwh`):* Sub-metered electrical `kWh` separating steam/hot-water thermal `MJ` and shared facility refrigeration baseload. `DS-06` (`zenodo.22877098`) remains a separate facility/hourly research track.
- **Beverage (`beverage_waste_v1`, `beverage_energy_v2`):**
  - *Waste V1 (`waste_quantity_l`):* Liquid spillage, startup purge, CIP product loss, underfill/overfill rejects (`L`), excluding solid `packaging_scrap_kg` and pilot `press_cake_kg` (`DS-02`). Priority proposed predictors: `container_size_ml`, `is_format_changeover`.
  - *Energy V2 (`total_electrical_energy_kwh`):* Bottling/filler/chiller/compressed-air electrical `kWh` (`packaging_line_type`, `planned_line_speed_bph`, `planned_batch_quantity_kg`); optional `carbonation_co2_volumes`.

## 2. Modeling Methodology & Data Readiness Summary
- Accepted Shared Core families: `DummyRegressor`, `HistoricalRate`, `Ridge`, `ElasticNet`, `RandomForest`, `HistGradientBoosting`, `XGBoost`, `Hurdle`.
- All six tasks require `TargetConfirmation == CONFIRMED`, qualified measurement boundaries, disjoint temporal/grouped splits, and positive-event support before exiting `COLLECTION_MODE_ONLY`.

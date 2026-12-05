# Final Industrial Measurement Protocols (FB-R-F)

## 1. Waste V1 Material Balance & Direct vs Component Reconciliation (`FB-RD-F06`)
- **Direct Qualified Target:** When a factory weighs/meters avoidable waste directly (`waste_quantity_kg` or `waste_quantity_l`), it must still confirm exclusion of normal baking evaporation, intended whey/cream by-products, and packaging scrap (`kg`), and record `target_status == CONFIRMED`.
- **Optional Component Reconciliation:** Factories reconstructing waste from components must record `actual_dough_mass_kg`, `actual_good_output_kg`, `intended_evaporation_kg`, `recoverable_rework_kg` (Bakery), `recovered_byproduct_kg`, `cip_product_loss_kg` (Dairy), or `saleable_filled_volume_l`, `overfill_giveaway_l`, `underfill_reject_l`, `cip_product_loss_l` (Beverage). An unaccounted balance discrepancy is **not** automatically avoidable waste; recoverable rework must never be double-counted as disposed waste.

## 2. Energy V2 Metering & Boundary Rules
- **Active Electrical Energy (`kWh`):** Distinguish active `kWh` from instantaneous `kW`, interval-average `kW`, thermal `actual_thermal_fuel_mj`, and shared facility refrigeration baseload.
- **Meter Rollover vs Reset vs Invalid Decrease:** A decrease `meter_end_kwh < meter_start_kwh` is rejected as invalid **unless** a documented register rollover (with meter max-register value) or documented reset reconciliation (`correction_reason` + `record_revision`) is recorded.
- **No Overlapping Meters:** Never sum parent line meters with child machine meters (`parent_meter_id` in `FB_Factory_Measurement_and_Equipment_Register.xlsx`).

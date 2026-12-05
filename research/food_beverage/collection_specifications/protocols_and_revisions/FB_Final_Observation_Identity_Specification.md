# Final Observation Identity & Linkage Specification (FB-R-F)

- **Waste V1 Collection & Production Linkage:** `(factory_id, batch_id)` (plus `record_revision` for corrections).
- **Energy V2 Collection Linkage (`FB-RD-F03`):** `(factory_id, batch_id, machine_id, measurement_boundary_id)` links `Energy_Inputs` to `Energy_Actual_Outcomes` (where `meter_id` and `measurement_id` reside in outcomes/provenance, and `FB_Factory_Measurement_and_Equipment_Register.xlsx` maps `measurement_boundary_id` -> `meter_id` and `parent_meter_id`). This prevents ambiguous joins, cross-factory joins, and parent-child meter double counting without adding `meter_id` to ML predictors.
- **Timestamp Standard (`FB-RD-F04`):** Use IANA timezone `Africa/Cairo` with **offset-aware ISO-8601 timestamps** (automatically handling Egypt DST `+02:00` / `+03:00` transitions; never hardcode `+02:00` year-round).
- **Seven Distinct Timestamps:** `prediction_cutoff_ts` <= `production_timestamp` <= `production_start_ts` <= `measurement_start_ts` < `measurement_end_ts` <= `actual_outcome_availability_ts` <= `revision_timestamp`.

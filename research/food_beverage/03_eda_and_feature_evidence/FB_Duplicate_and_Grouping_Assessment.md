# Duplicate, Join Cardinality & Grouping Assessment (FB-R-B)

1. **Dairy Spray Drying (`DS-05`):**
   - Exact row duplicates: `4` in `Yield_Model` (`114 -> 110`), `37` in `Residual_Thermal_Rate` (`199 -> 162`), `7` in `Final_Moisture_Content` (`185 -> 178`).
   - **Grouping Requirement:** Rows are grouped by `Source_ID` (`14` to `27` distinct literature studies); any cross-validation or correlation must account for `Source_ID` grouping rather than treating rows as i.i.d.
2. **Beverage Bottling (`DS-01`):**
   - `0` exact duplicates across all 4 tables, but `downtime_event_log` (`1,388` rows) has many-to-one cardinality to `date`/`hour`. Direct joins to `hourly_operation_breakdown` (`265` rows) or `daily_operation_summary` (`59` rows) without pre-aggregation duplicate production quantities.
3. **Bakery Scheduling (`DS-03` `BK20`):**
   - `1` exact duplicate row in raw `BK20` (`210` rows) before reconstruction; operation rows represent `(product_id, stage_name)` routing steps across `20` product groups, not independent batches.
4. **Vaculiq (`DS-02`) & Norwegian Dairy (`DS-06`):**
   - `0` duplicates and `0` duplicate `trial_id`s in `DS-02` (`n=34`); `0` duplicate timestamps in `DS-06` boiler (`8,784` hourly rows).

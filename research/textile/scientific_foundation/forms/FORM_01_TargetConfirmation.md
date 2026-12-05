# FORM-01: Factory TargetConfirmation Form (Weaving Waste V1 & Knitting Waste V1)

> **Governance:** Required prior to authorizing any factory dataset for scientific ML training (`TX-R-E`) or production model qualification. Do NOT leave fields blank.

| Section | Field | Factory Confirmation Entry (Required) |
| :--- | :--- | :--- |
| **1. Identity** | `target_confirmation_id` / `factory_id` / `site_name` | `_______________________` |
| **2. Task Scope** | `weaving_waste_regression` (`waste_length_yds`) OR `knitting_waste_regression` (`waste_qty_kg`) | `[ ] Weaving Waste V1   [ ] Knitting Waste V1` |
| **3. Physical Quantity** | Exact physical definition of recorded waste | `[ ] Irrecoverable physical scrap only` / `[ ] Rejected fabric (incl. rework)` / `[ ] Cut pieces` / `[ ] Other (specify): ___` |
| **4. Authoritative Unit** | Confirmed physical measurement unit (NEVER unlabeled `pieces`) | `[ ] yd` / `[ ] m` / `[ ] kg (net mass, tare excluded)` |
| **5. Denominator Authority** | Pre-production planned quantity column & matching unit | `planned_beam_length_yds (yd)` OR `planned_qty_kg (kg)` — confirm NEVER post-production `Shift Total` |
| **6. Weighing & Moisture (Knitting)** | Tare exclusion & moisture conditioning state | `[ ] Net mass (cone/tube/pallet tare excluded)` / Condition: `[ ] Unconditioned grey` / `[ ] Conditioned (65% RH, 20°C)` |
| **7. Zero vs Missing Policy** | How zero waste vs unrecorded/missing waste is entered | Confirm `0.0` = verified physical zero measurement; blank/`NULL` = not measured/not recorded |
| **8. Sign-Off** | QC Manager Name, Title, Date (UTC), Signature | `_______________________` |

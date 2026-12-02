# FORM-02: Factory Energy MeasurementBoundary Confirmation Form (Energy V2)

> **Governance:** Required prior to ingesting any factory electrical energy records for `weaving_energy_batches` or `knitting_energy_runs`. Both tasks remain `COLLECTION_MODE_ONLY` until signed and metered data is qualified.

| Section | Field | Factory Energy Manager Entry (Required) |
| :--- | :--- | :--- |
| **1. Identity** | `boundary_confirmation_id` / `factory_id` / `meter_id` / `machine_id` | `_______________________` |
| **2. Metering Boundary** | Exact electrical loads inside this meter's circuit | `[ ] machine_drive_only` / `[ ] machine_plus_compressed_air` / `[ ] line_submeter` / `[ ] shared_utility_allocated` |
| **3. Air-Jet Compressed Air (Weaving)** | Are central air compressors metered separately or excluded? | `[ ] Excluded (drive-only)` / `[ ] Dedicated compressor sub-meter + machine air-flow allocation` / `[ ] N/A (rapier/knitting)` |
| **4. Measured Quantity** | Confirm cumulative **energy (`kWh`)**, NOT instantaneous **power (`kW`)** | `[ ] Cumulative kWh register (end_register_kwh - start_register_kwh)` / `[ ] Interval integrated kWh` |
| **5. Synchronization & Rollover** | Clock sync method (NTP/UTC), rollover value, calibration certificate date | `_______________________` |
| **6. Idle / Standby / Setup** | Are setup, idle, and stoppage intervals included in run-level `kWh`? | `[ ] Included in batch/run window` / `[ ] Excluded via PLC run-state tag` |
| **7. Planned Utilization (`D-TX-01`)** | Does PPC log pre-production `planned_utilization_pct`? | `[ ] Yes (mandatory)` / `[ ] No (leave NULL — NEVER default to 100%)` |
| **8. Sign-Off** | Energy Manager / Chief Electrical Engineer, Date (UTC), Signature | `_______________________` |

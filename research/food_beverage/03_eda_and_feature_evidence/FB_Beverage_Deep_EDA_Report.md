# Beverage Manufacturing — Deep EDA Report (FB-R-B)

## 1. Beverage Bottling Line (`DS-01` — Zenodo `10.5281/zenodo.18146866`)
- **Four Tables Inspected (`2022-07-22` to `2023-02-10`):**
  - `daily_operation_summary` (`n=59`): `3 L` (`n=39`) and `5 L` (`n=20`) containers; `0` zero-liter days; operational `efficiency` mean `0.4652` (median `0.4534`, IQR `0.3589–0.5601`, min `0.1538`, max `0.9484`).
  - `hourly_operation_breakdown` (`n=265`): Exact balance `monitored_time_h == operation_time_h + downtime_h` (`max_err = 0.0 h`). Daily vs `sum(hourly)` differs by up to `4.3125 h` monitored / `2.6813 h` operation due to partial-day/shift boundaries.
  - `processed_hourly` (`n=272`) & `downtime_event_log` (`n=1,388`): Many-to-one event cardinality; joining events directly to production rows would duplicate production volumes.
- **Limitations:** Operational efficiency is time-utilization, **not** electrical `kWh` efficiency; lacks filling spillage/rejection `L` and `kWh`.

## 2. Vegetable Juice & Puree Trials (`DS-02` — Zenodo `10.5281/zenodo.18164174`, `FB-RA-F02`)
- **Reproducible Parsing:** Extracted `vaculiq_processing_trials_parsed.csv` (`34 x 17`, `0` duplicates, `0` duplicate `trial_id`s) from raw Excel (`SHA-256: 5c9ff9797370b5d4f45e36c49a319dcda6f4a1810ab9c166645b853f48224d49`).
- **Units & Yield Semantics:** `output_unit` is mixed (`28` trials in `L`, `6` in `kg`); `yield_percent` (mean `68.64%`, median `65.50%`, range `38–99%`) is defined in README as `mass_juice / (mass_juice + press_cake_kg)`. `press_cake_kg` (mean `122.93 kg`, median `140.98 kg`) is a valorizable solid by-product, **not** commercial bottling liquid waste.

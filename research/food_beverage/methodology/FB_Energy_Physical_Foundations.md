# Food & Beverage Energy V2 — Physical Foundations & Facility Track (FB-R-C)

## 1. Nameplate Engineering Reference (`E_reference`)
- **Contract Expression:** `E_reference = P_rated * t_planned * (utilization_pct / 100)` (`energy_contracts.py`).
- **Physical Distinctions:**
  - `P_rated` (`kW`, active power) != `kVA` (apparent power) and != mechanical shaft output (`P_elec = P_mech / eta_motor`). Do NOT apply power factor (`cos phi`) as an arbitrary multiplier to active `kWh`.
  - Excludes standby/idle power, startup surge, and auxiliary loads; **not** a guaranteed upper bound and **not** a measured target.
  - Missing `planned_utilization_pct` defaults to `100.0%` on `develop` (assumption, not measured load factor) and is blocked on `WP05` (`WP05_NULL_UTILIZATION_BLOCKED`).

## 2. Subsector Process Physics
- **Bakery Energy V2:** Mixing/conveying/proofing/fans are electrical (`kWh`); ovens may be electric or fuel-fired (`Q_sensible = m * c_p * delta_T`, `Q_latent = m_evap * h_fg`, `~4 MJ/kg` conventional baking, `REF-06`). **Never add fuel thermal MJ directly to electrical kWh.**
- **Dairy Energy V2:** Thermal steam/hot water (~80% of plant energy) vs electrical refrigeration (`E_cooling = Q_cooling / COP`, >50% of electricity, `REF-11`, `REF-12`). Shared facility refrigeration base-load must **not** be arbitrarily assigned to a single batch without an explicit allocation rule.
- **Beverage Energy V2:** Operational-state electrical demand (`E_state_ref = sum(P_state * t_planned_state)`, `REF-02`, `REF-03`) across filling, conveying, carbonation chilling, and compressed-air PET blow-molding. Never use realized `downtime_h` (`DS-01`) as a pre-production input.

## 3. Separate Alternative Facility-Level Track (`DS-06` Norwegian Dairy)
- `zenodo.22877098` (`8,784` hourly electric boiler `kW` observations in 2024 + `12` monthly subsystem `Wh/L` rows) is **auxiliary facility-level evidence** for the batch-level Dairy Energy V2 contract.
- Any future facility-level hourly boiler forecasting study must remain a **separately approved research track** using temporal splits (seasonal/monthly) and exogenous weather/production-volume drivers, without modifying batch-level Dairy Energy V2 contracts.

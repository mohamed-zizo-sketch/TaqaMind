# Dairy Processing — Deep EDA Report (FB-R-B)

## 1. Norwegian Dairy Energy (`DS-06` — Zenodo `10.5281/zenodo.22877098`, `FB-RA-F01`)
- **Boiler Time Series (`03_DATA_electric_boiler_consumption_in_kW.csv`):** `8,784` hourly observations (`2024-01-01 00:00:00` to `2024-12-31 23:00:00`, 2024 leap year), `0` missing values, `52` zero-kW hours. Mean `101.7014 kW`, median `58.5 kW` (IQR `30.5–162.5 kW`, max `484.0 kW`). Monthly mean peaks in October (`111.264 kW`) and April (`106.265 kW`).
- **Monthly Subsystem SEC (`01_DATA_Figure_2_specific_energy_consumption.csv`):** `12` monthly rows (`25` columns including `Glycol Process Cooling [Wh/l]`, `Cold Storage & AC Cooling [Wh/l]`, `Hot Water CIP [Wh/l]`, `Hot Water production [Wh/l]`, `El. Boiler demand [Wh/l]`, `Processed milk [m^3]`, `Water consumption [m^3]`).
- **Suitability (`FB-RA-F01`):** Reclassified as **`AUXILIARY_EVIDENCE`** for the batch-level Dairy Energy V2 contract due to facility/hourly/monthly grain and absence of `batch_id` and `product_category`.

## 2. Dairy Spray Drying (`DS-05` — Mendeley `10.17632/hjc3v9ytwj.3`)
- **Three Independent Tables:**
  - `Yield_Model.xlsx`: `114` raw rows (`4` exact duplicates, `110` dedup), `14` `Source_ID`s, `Product Yield (%)` mean `58.18%` (IQR `44.5–75.68%`).
  - `Residual_Thermal_Rate.xlsx`: `199` raw rows (`37` exact duplicates, `162` dedup), `27` `Source_ID`s, `Residual Thermal Ratio (%)` mean `39.47%` (`41.39%` dedup).
  - `Final_Moisture_Content.xlsx`: `185` raw rows (`7` exact duplicates, `178` dedup), `27` `Source_ID`s, `Final Moisture Content (%)` mean `4.64%` (`4.69%` dedup).
- **Confounding:** Pooled correlations across `14–27` literature `Source_ID`s reflect inter-study equipment and feed-basis differences; spray-drying yield is **not** a substitute for Dairy Waste V1 (`waste_quantity_kg`).

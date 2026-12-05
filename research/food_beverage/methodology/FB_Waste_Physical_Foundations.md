# Food & Beverage Waste V1 — Physical Foundations & Zero-Heavy Analysis (FB-R-C)

## 1. Bakery Waste V1 Material Balance (`kg`)
- **Conservation Boundary:** `m_ingredient_actual = m_dough = m_good_baked + m_evaporation_expected + m_waste_avoidable + m_rework_recoverable`
- **Critical Separation:** `m_evaporation_expected` (moisture loss during oven baking) is a **normal physical transformation**, NOT avoidable `waste_quantity_kg`. Avoidable waste comprises defective/deformed loaves, cutting/trimming scrap, changeover dough residue (`REF-07`, `REF-09`), spillage, and unrecoverable overproduction/packaging rejects.
- **Pre-Production Observables:** `planned_batch_quantity_kg`, `planned_raw_material_kg`, `product_category`, `production_line_id`, `planned_processing_temp_c`, `planned_processing_duration_min`, `planned_shift` (plus proposed `is_changeover_batch`, `flour_moisture_pct`).

## 2. Dairy Waste V1 Material Balance (`kg`)
- **Total-Mass vs Dry-Solids Balance:** In evaporation/drying/separation, intended water removal or valuable separated by-products (e.g., whey, skim cream) are **NOT** avoidable waste.
- **Avoidable Loss Streams:** Transfer losses, CIP interface ("gray zone") flush losses (`0.5–5%` of daily intake), filling losses, and microbiological/thermal spoilage (`REF-12`).
- **Scope Rule:** Never convert spray-drying powder yield (`DS-05`) directly into Dairy Waste V1 (`kg`).

## 3. Beverage Waste V1 Material Balance (`L`)
- **Liquid-Volume Balance:** `V_prepared = V_saleable_filled + V_spillage + V_equipment_retained + V_startup_purge + V_cip_flush + V_underfill_rejects + V_overfill_giveaway`
- **Unit & Material Separation:** Liquid waste (`L`) must NEVER be mixed with packaging scrap (`kg` of PET/cans/labels) or solid pilot press-cake (`DS-02` `press_cake_kg`). Density and temperature corrections apply only when converting `kg` <-> `L` with verified product density.

## 4. Zero-Heavy & Scarce Waste Distributions
- **Six Distinct Zero Causes:** (1) Genuine measured zero, (2) missing recorded as zero, (3) below detection limit, (4) unreported operational loss, (5) structural zero (steady-state run without changeover), (6) rare abnormal waste event.
- **Model Suitability:** `HistoricalRate` captures expected proportional loss across homogeneous `(product_category, production_line_id)` groups. `HurdleRegression` (event probability + conditional positive amount) is conceptually appropriate **only when sufficient positive-waste events exist**; with too few positive events, event models overfit and `HistoricalRate` or `DummyRegressor` is safer. Do NOT assume zero-inflation without factory-measured target evidence.

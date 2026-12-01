# Iron contract and feature inventory

Source commit `ed695e04336cbccdaef822e29a670ea9217214d1`. The [runtime snapshot](contract_snapshot.json) records complete contract definitions, all aliases, feature constraints, source-system metadata, declared versions and unit conversions. It was generated from the six in-memory contracts with default target confirmation.

Waste entry points are `pipeline.py`, `services/training_service.py` and `services/prediction_service.py`. The service prepares registered inputs, compares permitted candidates on validation, evaluates the selected candidate and predicts at the contract cutoff. Iron promotion remains gated by authorized Core comparison. Energy uses `IronEnergyPipelineService.ingest_and_prepare`, `train_and_evaluate` and `predict`. Shared Core owns data registry, split and model lifecycle services.

Declared business, grouping and time fields are preserved below. Both pipelines default to group-temporal when they have time and groups. Treat campaign/order or supplier grouping as deployment-specific. Interleaved groups can fail strict chronology even when valid industrial events exist. The Waste model catalog contains dummy median, Historical Rate, Ridge, Elastic Net, Random Forest, HistGradientBoosting and optional XGBoost, with a gated zero-heavy candidate when configured. Energy defaults to dummy, Historical Rate, Ridge and HistGradientBoosting. This checkpoint assessed evidence and ran no training.

The Historical Rate model uses the ratio of measured target sums to eligible positive denominator sums, then applies the rate to the prediction-time denominator. The contract's separately declared rate unit/multiplier is listed for each task. Verify denominator timing and positivity before comparing deployments. For Energy the common denominator is the nameplate envelope, not measured throughput or thermal energy. The current fallback uses 100% utilization when missing, with the WP05 unverified-callback blocker retained as an engineering limitation.

Per-process engineering constraints are collected below. Waste validators also check the positive planned EAF scrap plus DRI mass, rebar waste versus converted input mass and scrap contaminant mass versus delivery mass. Current EAF 115% and rebar 100% checks act as sanity guards under their implemented conditions. Field constraints and validators do not establish industrial safety or acceptance thresholds.

The scientific registers track heel/crediting, mill scale and recovered products, entry/tare, Cairo time, group-temporal concurrency, utilization and industrial sanity thresholds in ASM-IRON-01–10. SDR-IRON-01 covers the utilization fallback and SDR-IRON-02 covers UTC vs plant-local shift. CIR-IRON-001–005 document optional derived dependencies, industrial units, Windows paths, coalescing/timezone and promotion authority.

## EAF Waste

**Task** `eaf_metallic_waste_loss_prediction` and **dataset** `eaf_meltshop_heat_waste` v1.0.0. **Target** `metallic_waste_loss_t`, metric_ton, unconfirmed. **Observation grain** `one_eaf_heat`. **Cutoff** Prediction executed before scrap basket charging and DRI feeding (t <= t0). [Pinned source](https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/src/taqamind/domains/iron_manufacturing/processes/eaf_meltshop.py)

Net non-recovered metallic mass loss per EAF heat, reconciled from calibrated charge weighbridges and post-tap liquid steel ladle crane scale. Measurement method is Post-tap mass balance (actual_total_metallic_charge_t - actual_liquid_steel_tapped_t) after excluding credited recovered skulls. Included components are slag_iron_oxide_loss, eaf_baghouse_dust_loss, non_recoverable_splash_loss, scrap_non_metallic_contaminants. Excluded components are returned_scrap_inventory, credited_reusable_ladle_skull, hot_heel_retained_in_vessel. Target field validation is minimum=0.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True. Confirmation note is Awaiting Egyptian factory sign-off on hot-heel estimation, ladle-skull crediting, and weighbridge calibration semantics..

Business key `heat_id`, grouping `production_order_id`, timestamp `planned_start_ts`. Historical denominator `planned_total_metallic_charge_t`. Derived rate `metallic_waste_rate_pct` reports % with multiplier 100.

| Field | Description | Type / unit | Role / stage | Origin | Required / nullable | Missing policy | Dependencies | Field bounds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| heat_id | Unique business identifier for one EAF melting heat. | string / — | identifier / pre_production | recorded | True / False | reject | — | — |
| production_order_id | Campaign or customer production order grouping sequential heats; used for group-aware leakage-free splitting. | string / — | metadata / pre_production | recorded | True / False | reject | — | — |
| planned_start_ts | Scheduled heat start timestamp prior to scrap basket charging (t0). | datetime / — | timestamp / pre_production | recorded | True / False | reject | — | — |
| furnace_id | Physical electric arc furnace vessel asset identifier. | category / — | predictor / static | configured | True / False | reject | — | — |
| shift_code | Scheduled plant operating shift for the heat. | category / — | predictor / pre_production | configured | False / True | impute | — | allowed_values=['MORNING', 'EVENING', 'NIGHT'] |
| steel_grade_code | Ordered steel metallurgy specification (e.g., B500DWR, B500B). | category / — | predictor / pre_production | recorded | True / False | reject | — | — |
| planned_scrap_mass_t | Planned total ferrous scrap mass loaded into charging baskets. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.0, maximum=300.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_dri_mass_t | Planned Direct Reduced Iron or HBI mass scheduled for the heat. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.0, maximum=300.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_tap_mass_t | Target liquid steel tap weight ordered for the heat. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.0, maximum=350.0, minimum_inclusive=False, maximum_inclusive=True |
| planned_scrap_grade_mix_code | Primary scrap grade classification for the scheduled charge. | category / — | predictor / pre_production | recorded | False / True | impute | — | — |
| expected_scrap_contaminant_pct | Pre-charge expected non-metallic dirt, moisture, and debris percentage based on yard inspection or historical causal supplier prior (<= t0). | float / % | predictor / pre_production | recorded | False / True | impute | — | minimum=0.0, maximum=25.0, minimum_inclusive=True, maximum_inclusive=True |
| dri_metallization_pct | Pre-charge LIMS assay ratio of metallic Fe to total Fe in DRI lot. | float / % | predictor / pre_production | measured | False / True | impute | — | minimum=70.0, maximum=99.0, minimum_inclusive=True, maximum_inclusive=True |
| dri_gangue_pct | Pre-charge LIMS assay non-metallic oxide (SiO2 + Al2O3) share in DRI. | float / % | predictor / pre_production | measured | False / True | impute | — | minimum=0.0, maximum=15.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_hot_heel_mass_t | Estimated liquid steel hot heel retained from the previous heat. | float / metric_ton | predictor / pre_production | recorded | False / True | impute | — | minimum=0.0, maximum=40.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_lime_flux_kg | Planned CaO / dolomite flux mass in the Level-2 melting recipe. | float / kg | predictor / pre_production | configured | False / True | impute | — | minimum=0.0, maximum=20000.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_oxygen_nm3 | Planned oxygen lance and burner volume in the Level-2 melting recipe. | float / Nm3 | predictor / pre_production | configured | False / True | impute | — | minimum=0.0, maximum=15000.0, minimum_inclusive=True, maximum_inclusive=True |
| target_tap_temp_c | Ordered liquid steel tapping temperature specification. | float / degC | predictor / pre_production | configured | True / False | reject | — | minimum=1520.0, maximum=1720.0, minimum_inclusive=True, maximum_inclusive=True |
| refractory_lining_heat_age | Number of completed heats since the last EAF refractory relining. | integer / heats | predictor / pre_production | recorded | False / True | impute | — | minimum=0.0, maximum=5000.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_total_metallic_charge_t | Deterministic sum of planned_scrap_mass_t and planned_dri_mass_t. | float / metric_ton | predictor / pre_production | derived | True / False | reject | planned_scrap_mass_t, planned_dri_mass_t | minimum=0.0, maximum=500.0, minimum_inclusive=False, maximum_inclusive=True |
| planned_dri_share_pct | Percentage of planned metallic charge supplied by DRI/HBI. | float / % | predictor / pre_production | derived | False / True | impute | planned_dri_mass_t, planned_total_metallic_charge_t | minimum=0.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_charge_to_tap_ratio | Ratio of planned total metallic charge to planned liquid tap mass. | float / ratio | predictor / pre_production | derived | False / True | impute | planned_total_metallic_charge_t, planned_tap_mass_t | minimum=0.5, maximum=2.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_flux_kg_per_t_charge | Planned lime/dolomite flux per metric ton of planned metallic charge. | float / kg/t | predictor / pre_production | derived | False / True | impute | planned_lime_flux_kg, planned_total_metallic_charge_t | minimum=0.0, maximum=500.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_oxygen_nm3_per_t_charge | Planned oxygen volume per metric ton of planned metallic charge. | float / Nm3/t | predictor / pre_production | derived | False / True | impute | planned_oxygen_nm3, planned_total_metallic_charge_t | minimum=0.0, maximum=200.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_expected_dirt_mass_t | Expected non-metallic mass from scrap dirt/moisture before charging. | float / metric_ton | predictor / pre_production | derived | False / True | impute | planned_scrap_mass_t, expected_scrap_contaminant_pct | minimum=0.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True |

## EAF Energy

**Task** `eaf_electrical_energy_regression` and **dataset** `eaf_meltshop_heat_energy` v2.0.0. **Target** `total_electrical_energy_kwh`, kWh, unconfirmed. **Observation grain** `one_eaf_heat`. **Cutoff** Predict EAF electrical energy (kWh) prior to basket charging (t <= t0). [Pinned source](https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/src/taqamind/domains/iron_manufacturing/energy_contracts.py)

Total active electrical energy (kWh) metered at the EAF furnace transformer and dedicated fume-extraction feeder per tap-to-tap heat. Measurement method is Sub-metered HV/MV active energy integrator per heat boundary. Included components are eaf_main_transformer, eaf_dedusting_fan_feeder. Excluded components are natural_gas_oxy_fuel_burners, oxygen_plant_air_separation, office_hvac. Target field validation is minimum=0.0, minimum_inclusive=True. Confirmation note is factory evidence pending.

Business key `heat_id`, grouping `production_order_id`, timestamp `planned_start_ts`. Historical denominator `theoretical_nameplate_energy_kwh`. Derived rate `electrical_energy_to_nameplate_ratio` reports ratio with multiplier 1.

| Field | Description | Type / unit | Role / stage | Origin | Required / nullable | Missing policy | Dependencies | Field bounds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| heat_id | Unique business identifier for one EAF melting heat. | string / — | identifier / pre_production | recorded | True / False | reject | — | — |
| production_order_id | Campaign or customer production order grouping sequential heats. | string / — | metadata / pre_production | recorded | True / False | reject | — | — |
| planned_start_ts | Scheduled heat start timestamp prior to scrap basket charging (t0). | datetime / — | timestamp / pre_production | recorded | True / False | reject | — | — |
| furnace_id | Physical electric arc furnace vessel identifier. | category / — | predictor / static | configured | True / False | reject | — | — |
| steel_grade_code | Ordered steel metallurgy specification (e.g., B500DWR). | category / — | predictor / pre_production | recorded | True / False | reject | — | — |
| planned_scrap_mass_t | Planned total ferrous scrap mass loaded into charging baskets. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.0, maximum=300.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_dri_mass_t | Planned Direct Reduced Iron or HBI mass scheduled for the heat. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.0, maximum=300.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_tap_mass_t | Target liquid steel tap weight ordered for the heat. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.1, maximum=350.0, minimum_inclusive=True, maximum_inclusive=True |
| target_tap_temp_c | Ordered liquid steel tapping temperature specification. | float / degC | predictor / pre_production | configured | True / False | reject | — | minimum=1520.0, maximum=1720.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_total_metallic_charge_t | Deterministic sum of planned_scrap_mass_t and planned_dri_mass_t. | float / metric_ton | predictor / pre_production | derived | True / False | reject | planned_scrap_mass_t, planned_dri_mass_t | minimum=0.1, maximum=500.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_dri_share_pct | Percentage of planned metallic charge supplied by DRI/HBI. | float / % | predictor / pre_production | derived | False / True | impute | planned_dri_mass_t, planned_total_metallic_charge_t | minimum=0.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True |
| rated_kw | Nameplate active electrical power rating (kW) of the furnace or mill drive. | float / kW | predictor / pre_production | configured | True / False | reject | — | minimum=1.0, maximum=250000.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_duration_hr | Scheduled operating or tap-to-tap duration in hours prior to execution. | float / hr | predictor / pre_production | recorded | True / False | reject | — | minimum=0.05, maximum=48.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_utilization_pct | Expected pre-production power utilization percentage. | float / % | predictor / pre_production | configured | False / True | impute | — | minimum=5.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True |
| theoretical_nameplate_energy_kwh | Physics-informed baseline: rated_kw * planned_duration_hr * (utilization / 100). | float / kWh | predictor / pre_production | derived | False / True | impute | rated_kw, planned_duration_hr, planned_utilization_pct | minimum=0.0, minimum_inclusive=True |

## Rebar Waste

**Task** `rebar_rolling_waste_quantity_prediction` and **dataset** `rebar_rolling_lot_waste` v1.0.0. **Target** `total_rolling_waste_kg`, kg, unconfirmed. **Observation grain** `one_rolling_campaign_lot`. **Cutoff** Prediction executed before billet lot enters the reheating furnace (t <= t0). [Pinned source](https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/src/taqamind/domains/iron_manufacturing/processes/rebar_hot_rolling.py)

Total measured rolling material loss per campaign lot combining crop ends, cobble scrap, mill scale oxidation, and quality-rejected rebar. Measurement method is Sum of weighed post-rolling scrap bins (crop_ends_kg + cobble_scrap_kg + quality_reject_bars_kg) plus reconciled mill_scale_kg. Included components are crop_ends_scrap, cobble_jam_scrap, mill_scale_oxidation_loss, dimensional_quality_reject_bars. Excluded components are unrolled_billets_returned_to_yard, reclassified_prime_short_bars_sold. Target field validation is minimum=0.0, maximum=1000000.0, minimum_inclusive=True, maximum_inclusive=True. Confirmation note is Awaiting Egyptian rolling mill sign-off on mill-scale estimation vs direct weighing and recoverable crop-end classification..

Business key `rolling_lot_id`, grouping `production_order_id`, timestamp `planned_start_ts`. Historical denominator `planned_input_billet_mass_kg`. Derived rate `rolling_waste_rate_pct` reports % with multiplier 100.

| Field | Description | Type / unit | Role / stage | Origin | Required / nullable | Missing policy | Dependencies | Field bounds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rolling_lot_id | Unique business identifier for one billet-to-rebar rolling campaign lot. | string / — | identifier / pre_production | recorded | True / False | reject | — | — |
| production_order_id | Customer or campaign ERP order grouping multiple rolling lots. | string / — | metadata / pre_production | recorded | True / False | reject | — | — |
| planned_start_ts | Scheduled timestamp when billet lot enters the reheating furnace (t0). | datetime / — | timestamp / pre_production | recorded | True / False | reject | — | — |
| mill_line_id | Physical hot rolling mill line asset identifier. | category / — | predictor / static | configured | True / False | reject | — | — |
| steel_grade_code | Steel grade specification of the charged billets (e.g., B500DWR). | category / — | predictor / pre_production | recorded | True / False | reject | — | — |
| rebar_diameter_mm | Ordered finished rebar nominal diameter (mm). | float / mm | predictor / pre_production | configured | True / False | reject | — | minimum=6.0, maximum=50.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_input_billet_mass_t | Total planned billet steel mass charged to the rolling lot (metric tons). | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.0, maximum=5000.0, minimum_inclusive=False, maximum_inclusive=True |
| slitting_strands_count | Number of parallel slit rebar strands configured in the pass design. | integer / strands | predictor / pre_production | configured | False / True | impute | — | minimum=1.0, maximum=6.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_billet_count | Scheduled number of individual steel billets in the rolling lot. | integer / billets | predictor / pre_production | recorded | False / True | impute | — | minimum=1.0, maximum=10000.0, minimum_inclusive=True, maximum_inclusive=True |
| charging_mode_hot_or_cold | Whether billets enter directly hot from CCM or cold from yard. | category / — | predictor / pre_production | recorded | False / True | impute | — | allowed_values=['HOT_CHARGE', 'COLD_CHARGE'] |
| target_reheat_temp_c | Planned billet discharge temperature setpoint at the reheating furnace. | float / degC | predictor / pre_production | configured | False / True | impute | — | minimum=950.0, maximum=1300.0, minimum_inclusive=True, maximum_inclusive=True |
| finishing_roll_groove_tonnage_age_t | Cumulative metric tons rolled on the current finishing stand roll groove. | float / metric_ton | predictor / pre_production | recorded | False / True | impute | — | minimum=0.0, maximum=50000.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_mill_speed_mps | Scheduled finishing stand rolling velocity (m/s). | float / m/s | predictor / pre_production | configured | False / True | impute | — | minimum=1.0, maximum=60.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_input_billet_mass_kg | Exact SI conversion of planned_input_billet_mass_t (* 1000) into kg for unit-compatible waste rate calculations. | float / kg | predictor / pre_production | derived | True / False | reject | planned_input_billet_mass_t | minimum=0.0, maximum=5000000.0, minimum_inclusive=False, maximum_inclusive=True |
| planned_single_billet_mass_t | Average planned billet mass = planned_input_billet_mass_t / billet count. | float / metric_ton | predictor / pre_production | derived | False / True | impute | planned_input_billet_mass_t, planned_billet_count | minimum=0.05, maximum=20.0, minimum_inclusive=True, maximum_inclusive=True |
| is_multi_slit_flag | Binary indicator (1 if slitting_strands_count >= 2 else 0). | integer / — | predictor / pre_production | derived | False / True | impute | slitting_strands_count | minimum=0.0, maximum=1.0, minimum_inclusive=True, maximum_inclusive=True |

## Rebar Energy

**Task** `rebar_electrical_energy_regression` and **dataset** `rebar_rolling_lot_energy` v2.0.0. **Target** `total_electrical_energy_kwh`, kWh, unconfirmed. **Observation grain** `one_rolling_campaign_lot`. **Cutoff** Predict rolling lot electrical energy (kWh) prior to billet charging. [Pinned source](https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/src/taqamind/domains/iron_manufacturing/energy_contracts.py)

Total active electrical energy (kWh) consumed by main rolling mill stand drives and reheating furnace electrical auxiliaries per rolling campaign lot. Measurement method is Sub-metered mill drive transformers + furnace auxiliary MCC feeders. Included components are mill_stand_main_drives, reheating_furnace_electrical_auxiliaries, water_cooling_pumps. Excluded components are reheating_furnace_natural_gas_thermal, meltshop_eaf_feeders. Target field validation is minimum=0.0, minimum_inclusive=True. Confirmation note is factory evidence pending.

Business key `rolling_lot_id`, grouping `production_order_id`, timestamp `planned_start_ts`. Historical denominator `theoretical_nameplate_energy_kwh`. Derived rate `electrical_energy_to_nameplate_ratio` reports ratio with multiplier 1.

| Field | Description | Type / unit | Role / stage | Origin | Required / nullable | Missing policy | Dependencies | Field bounds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rolling_lot_id | Unique business identifier for one billet-to-rebar rolling campaign lot. | string / — | identifier / pre_production | recorded | True / False | reject | — | — |
| production_order_id | Customer or rolling campaign order grouping sequential lots. | string / — | metadata / pre_production | recorded | True / False | reject | — | — |
| planned_start_ts | Scheduled start timestamp prior to reheating furnace charging (t0). | datetime / — | timestamp / pre_production | recorded | True / False | reject | — | — |
| mill_line_id | Physical rebar hot rolling mill line identifier. | category / — | predictor / static | configured | True / False | reject | — | — |
| planned_billet_mass_t | Total scheduled billet mass entering the rolling campaign lot. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.1, maximum=5000.0, minimum_inclusive=True, maximum_inclusive=True |
| target_rebar_diameter_mm | Ordered nominal deformed rebar diameter (e.g., 10, 12, 16, 25, 32 mm). | float / mm | predictor / pre_production | configured | True / False | reject | — | minimum=6.0, maximum=50.0, minimum_inclusive=True, maximum_inclusive=True |
| rated_kw | Nameplate active electrical power rating (kW) of the furnace or mill drive. | float / kW | predictor / pre_production | configured | True / False | reject | — | minimum=1.0, maximum=250000.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_duration_hr | Scheduled operating or tap-to-tap duration in hours prior to execution. | float / hr | predictor / pre_production | recorded | True / False | reject | — | minimum=0.05, maximum=48.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_utilization_pct | Expected pre-production power utilization percentage. | float / % | predictor / pre_production | configured | False / True | impute | — | minimum=5.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True |
| theoretical_nameplate_energy_kwh | Physics-informed baseline: rated_kw * planned_duration_hr * (utilization / 100). | float / kWh | predictor / pre_production | derived | False / True | impute | rated_kw, planned_duration_hr, planned_utilization_pct | minimum=0.0, minimum_inclusive=True |

## Scrap Waste

**Task** `scrap_delivery_contaminant_prediction` and **dataset** `scrap_yard_delivery_contaminant` v1.0.0. **Target** `total_contaminant_kg`, kg, unconfirmed. **Observation grain** `one_scrap_delivery_vehicle`. **Cutoff** Prediction executed at entry weighbridge before unloading inspection (t <= t0). [Pinned source](https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/src/taqamind/domains/iron_manufacturing/processes/scrap_yard_reception.py)

Total non-metallic waste mass (soil, water/moisture, and other debris) deducted upon unloading inspection of a scrap delivery. Measurement method is Sum of soil_kg + water_kg + other_kg logged at unloading. Included components are soil_dirt_deduction, water_moisture_deduction, other_non_metallic_debris. Excluded components are recoverable_ferrous_scrap_mass, rejected_full_truck_returned_to_supplier. Target field validation is minimum=0.0, maximum=200000.0, minimum_inclusive=True, maximum_inclusive=True. Confirmation note is Awaiting factory confirmation on whether Soil/Water/Other contaminant deductions are physically weighed or inspector-estimated and whether gross_delivery_mass_kg is recorded at entry weighbridge before unloading..

Business key `scrap_delivery_id`, grouping `supplier_group_id`, timestamp `entry_ts`. Historical denominator `gross_delivery_mass_kg`. Derived rate `contaminant_rate_pct` reports % with multiplier 100.

| Field | Description | Type / unit | Role / stage | Origin | Required / nullable | Missing policy | Dependencies | Field bounds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| scrap_delivery_id | Unique business identifier for one incoming scrap vehicle delivery. | string / — | identifier / pre_production | recorded | True / False | reject | — | — |
| supplier_group_id | Supplier identifier used for group-aware splitting and leakage control (prevents memorizing single-supplier bursts across train/test). | string / — | metadata / pre_production | recorded | True / False | reject | — | — |
| entry_ts | Timestamp when the scrap vehicle arrives at the entry weighbridge (t0). | datetime / — | timestamp / pre_production | recorded | True / False | reject | — | — |
| supplier_code | Categorical code identifying the supplying scrap yard or broker. | category / — | predictor / pre_production | recorded | True / False | reject | — | — |
| scrap_grade_code | Commercial scrap grade code declared on the delivery manifest. | category / — | predictor / pre_production | recorded | True / False | reject | — | — |
| gross_delivery_mass_kg | Weighed delivery mass of the incoming scrap load (kg). | float / kg | predictor / pre_production | measured | True / False | reject | — | minimum=0.0, maximum=200000.0, minimum_inclusive=False, maximum_inclusive=True |
| warehouse_zone | Designated scrap yard bay or warehouse zone assigned at entry. | category / — | predictor / pre_production | recorded | False / True | impute | — | — |
| transport_mode | Transport modality delivering the scrap load (e.g., Truck, Rail car). | category / — | predictor / pre_production | recorded | False / True | impute | — | — |
| delivery_mass_metric_ton | Exact SI conversion of gross_delivery_mass_kg / 1000.0. | float / metric_ton | predictor / pre_production | derived | True / False | reject | gross_delivery_mass_kg | minimum=0.0, maximum=200.0, minimum_inclusive=False, maximum_inclusive=True |
| entry_hour_of_day | Deterministic arrival hour (0-23) extracted from entry_ts. | integer / — | predictor / pre_production | derived | False / True | impute | entry_ts | minimum=0.0, maximum=23.0, minimum_inclusive=True, maximum_inclusive=True |

## Scrap Energy

**Task** `scrap_yard_electrical_energy_regression` and **dataset** `scrap_yard_lot_energy` v2.0.0. **Target** `total_electrical_energy_kwh`, kWh, unconfirmed. **Observation grain** `one_scrap_reception_lot`. **Cutoff** Predict scrap yard electrical energy (kWh) prior to batch handling. [Pinned source](https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/src/taqamind/domains/iron_manufacturing/energy_contracts.py)

Total active electrical energy (kWh) consumed by magnetic cranes, hydraulic shears, and scrap balers per scrap processing batch. Measurement method is Sub-metered scrap yard substation feeder. Included components are magnetic_cranes, hydraulic_shears, scrap_balers. Excluded components are diesel_mobile_loaders, meltshop_eaf_transformer. Target field validation is minimum=0.0, minimum_inclusive=True. Confirmation note is factory evidence pending.

Business key `reception_lot_id`, grouping `delivery_batch_id`, timestamp `planned_start_ts`. Historical denominator `theoretical_nameplate_energy_kwh`. Derived rate `electrical_energy_to_nameplate_ratio` reports ratio with multiplier 1.

| Field | Description | Type / unit | Role / stage | Origin | Required / nullable | Missing policy | Dependencies | Field bounds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| reception_lot_id | Unique business identifier for one scrap yard processing batch. | string / — | identifier / pre_production | recorded | True / False | reject | — | — |
| delivery_batch_id | Supplier delivery campaign identifier for group-safe splitting. | string / — | metadata / pre_production | recorded | True / False | reject | — | — |
| planned_start_ts | Scheduled start timestamp prior to crane/shear/baler operation. | datetime / — | timestamp / pre_production | recorded | True / False | reject | — | — |
| planned_scrap_mass_t | Scheduled ferrous scrap mass to be handled/sheared/baled. | float / metric_ton | predictor / pre_production | recorded | True / False | reject | — | minimum=0.1, maximum=2000.0, minimum_inclusive=True, maximum_inclusive=True |
| rated_kw | Nameplate active electrical power rating (kW) of the furnace or mill drive. | float / kW | predictor / pre_production | configured | True / False | reject | — | minimum=1.0, maximum=250000.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_duration_hr | Scheduled operating or tap-to-tap duration in hours prior to execution. | float / hr | predictor / pre_production | recorded | True / False | reject | — | minimum=0.05, maximum=48.0, minimum_inclusive=True, maximum_inclusive=True |
| planned_utilization_pct | Expected pre-production power utilization percentage. | float / % | predictor / pre_production | configured | False / True | impute | — | minimum=5.0, maximum=100.0, minimum_inclusive=True, maximum_inclusive=True |
| theoretical_nameplate_energy_kwh | Physics-informed baseline: rated_kw * planned_duration_hr * (utilization / 100). | float / kWh | predictor / pre_production | derived | False / True | impute | rated_kw, planned_duration_hr, planned_utilization_pct | minimum=0.0, minimum_inclusive=True |

## Local verified unit conversion map

| From | To | Factor |
| --- | --- | --- |
| kg | metric_ton | 0.001 |
| metric_ton | kg | 1000.0 |
| g | kg | 0.001 |
| kg | g | 1000.0 |
| g | metric_ton | 1e-06 |
| metric_ton | g | 1000000.0 |
| mm | m | 0.001 |
| m | mm | 1000.0 |
| cm | m | 0.01 |
| m | cm | 100.0 |
| mm | cm | 0.1 |
| cm | mm | 10.0 |
| MWh | kWh | 1000.0 |
| kWh | MWh | 0.001 |
| MW | kW | 1000.0 |
| kW | MW | 0.001 |
| % | ratio | 0.01 |
| ratio | % | 100.0 |
| s | min | 0.016666666666666666 |
| min | s | 60.0 |
| hr | min | 60.0 |
| min | hr | 0.016666666666666666 |

These are Iron adapter conversions in the pinned source. The separate Core alias gap remains tracked under CIR-IRON-002. Full spellings and exact target bounds are in the snapshot.

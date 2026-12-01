# Final six-task scientific specifications

Accepted software behavior, observational findings and scientific proposals are kept distinct. Exact existing definitions below are read from Checkpoint A's audited contract snapshot at the pinned production reference. All six targets remain **unconfirmed**.

The [feature evidence matrix](../Matrices/IR_Final_Scientific_Feature_Evidence_Matrix.xlsx) supplies mechanism, method, units, timing, confounding and source mappings for potential individual predictors. The [minimal sets workbook](../Matrices/IR_Final_Minimal_Predictor_Sets.xlsx) distinguishes the core comparison design from accepted acquisition controls.

## EAF Waste

Forecast heat-level unrecovered Fe under an approved accounting convention.

**Existing target.** `metallic_waste_loss_t` in `metric_ton`. Net non-recovered metallic mass loss per EAF heat, reconciled from calibrated charge weighbridges and post-tap liquid steel ladle crane scale. Included items are slag_iron_oxide_loss, eaf_baghouse_dust_loss, non_recoverable_splash_loss, scrap_non_metallic_contaminants. Exclusions are returned_scrap_inventory, credited_reusable_ladle_skull, hot_heel_retained_in_vessel. Factory confirmation remains `unconfirmed`.

**Proposed target and boundary.** `unrecovered_elemental_fe_kg`. Elemental Fe streams within the heat plus independently reconciled heel and external recovery. Track nonmetal contaminants separately. Proposed target needs sign-off against metallic_waste_loss_t.

**Grain and cutoff.** One closed furnace heat with scoped charge and tap events. Immediately before first basket charging or DRI feed for the heat. Freeze the latest approved recipe and upstream inventory estimate available at that instant.

**Pre-event comparison design.** Core candidates pending validation are `planned_scrap_mass_t`, `steel_grade_code`. Additional review decisions are `planned_dri_mass_t` (route conditional). Use planned mix, incoming Fe quality, heel and oxygen conditional only after prior-release and credible assay boundaries. Cross-linked after-event measurements cannot enter inference.

**Acquisition and identity.** 25 fields in the accepted acquisition minimum. Preserve factory-local `heat_id`, `production_order_id`, `furnace_id`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. Heat ledger, charge/tap scales, existing Fe chemistry, closing heel and recovery reconciliation. Add metallic/oxide phase assays, dust capture and furnace inventory method verification. Responsible review includes Meltshop metallurgist and metrology lead.

**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are planned_total_metallic_charge_t, planned_dri_share_pct, planned_charge_to_tap_ratio, planned_flux_kg_per_t_charge, planned_oxygen_nm3_per_t_charge, planned_expected_dirt_mass_t. Do not substitute their estimates for labels. Elemental Fe = stream mass × same-basis assay fraction. Account for opening and closing heel and mutually exclusive slag, dust and recoveries. Do not fold closure discrepancy into loss.

**Empirical evidence and unresolved assumptions.** Industrial slag and EAF mass/energy papers support separate conservation streams. Accepted DEPI chemistry/parameter samples do not give paired unrecovered Fe labels. Pinned gross/nonmetal description differs from proposed Fe target; heel, phase assays, dust attribution and recovery method unresolved.

**Baseline, selection and evaluation.** Compare median and Historical Rate only with verified comparable exposure, then Ridge on compact inputs. Test Fe scenario or hybrid residual only after paired calibration. Defer flexible trees. Allocate both an independent future time block and complete furnace/campaign groups where practical. Report MAE in signed target units, signed bias, closure eligibility and hot/DRI regimes. Apply train-only preprocessing, validation-only ranking and frozen evaluation.

**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. Witness one heat linking Level 2/charge/tap scales, chemistry, heel, slag/dust and the recovery ledger. Resolve Fe-vs-legacy target before collecting predictive pairs.

## EAF Energy

Forecast active transformer plus authorized dedusting electricity of an independently attributable heat.

**Existing target.** `total_electrical_energy_kwh` in `kWh`. Total active electrical energy (kWh) metered at the EAF furnace transformer and dedicated fume-extraction feeder per tap-to-tap heat. Included items are eaf_main_transformer, eaf_dedusting_fan_feeder. Exclusions are natural_gas_oxy_fuel_burners, oxygen_plant_air_separation, office_hvac. Factory confirmation remains `unconfirmed`.

**Proposed target and boundary.** `total_electrical_energy_kwh`. Active transformer and included dedusting feeder electricity over the same tap-to-tap heat. Track fuel and reaction energy separately.

**Grain and cutoff.** One tap-to-tap EAF heat. Immediately before first basket charging or DRI feed. Freeze planned mix, grade and schedule. Actual meter start can precede cutoff under approved tap-to-tap alignment.

**Pre-event comparison design.** Core candidates pending validation are `steel_grade_code`, `planned_scrap_mass_t`, `target_tap_temp_c`. Additional review decisions are `planned_dri_mass_t` (route conditional). Use actual charge/grade/oxygen/temperature only as diagnostic. Prior charge temperature/fuel plans can enter after as-of audit. Nameplate stays a conditional estimate.

**Acquisition and identity.** 19 fields in the accepted acquisition minimum. Preserve factory-local `heat_id`, `production_order_id`, `furnace_id`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. Obtain heat timestamps and existing transformer and dedusting meter exports. Validate clock and overlap.. Add synchronized fuel/oxygen and charge temperature for thermal analysis after boundary is sound.. Responsible review includes Energy engineer and furnace historian owner.

**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are planned_total_metallic_charge_t, planned_dri_share_pct, theoretical_nameplate_energy_kwh. Do not substitute their estimates for labels. Net thermal requirement reflects sensible and latent heat, charge state, losses and chemical contributions. Convert using separately calibrated coupling and meter extraction. Keep chemical/thermal inventory separate from active kWh.

**Empirical evidence and unresolved assumptions.** Five-EAF empirical work varies by furnace; DEPI trace has one-to-many temperature/arc records, unknown power-like units/scope. No matched heat meter and frozen plan data. Dedusting overlap, meter direction and synchronization, active-input rating and utilization semantics unverified.

**Baseline, selection and evaluation.** Median and verified nameplate exposure rate as comparisons. Start with Ridge or validated thermal engineering benchmark. Limit HGB to paired independent regime coverage. Grouped forward heat/campaign holdout and whole furnace holdout only for a new-furnace estimand. MAE kWh, signed bias, tail error and missing meter coverage. Apply train-only preprocessing, validation-only ranking and frozen evaluation.

**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. Collect paired frozen heat plans and active transformer/dedusting records from existing systems; prove heat clocks and fan allocation before any code change.

## Rebar Waste

Forecast independently verified aggregate lot loss with explicitly reconciled material streams.

**Existing target.** `total_rolling_waste_kg` in `kg`. Total measured rolling material loss per campaign lot combining crop ends, cobble scrap, mill scale oxidation, and quality-rejected rebar. Included items are crop_ends_scrap, cobble_jam_scrap, mill_scale_oxidation_loss, dimensional_quality_reject_bars. Exclusions are unrolled_billets_returned_to_yard, reclassified_prime_short_bars_sold. Factory confirmation remains `unconfirmed`.

**Proposed target and boundary.** `total_rolling_waste_kg`. Campaign lot crop, cobble, rejects and reconciled scale. Record recoverability and authorized exclusions separately.

**Grain and cutoff.** One campaign lot with scoped billet entry and finished accounting. Before the lot's first billet enters the reheating furnace. Freeze billet plan, product and crop/pass schedules.

**Pre-event comparison design.** Core candidates pending validation are `steel_grade_code`, `planned_input_billet_mass_t`, `rebar_diameter_mm`. Additional review decisions are `planned_billet_count` (method conditional), `planned_billet_geometry` (method conditional), `planned_crop_length_mm` (method conditional), `planned_cut_section_m2` (method conditional). Collect detailed crop geometry only for a validated geometry path, with one approved representation. Passes and reheat route conditional. Actual yields, scale and counts stay downstream.

**Acquisition and identity.** 23 fields in the accepted acquisition minimum. Preserve factory-local `rolling_lot_id`, `production_order_id`, `mill_line_id`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. Use lot ledger, weigh existing separate loss bins, reconcile dry/wet scale and inventory.. Add furnace actuals, defect histories and stage-specific loss logging.. Responsible review includes Rolling production superintendent and QA lead.

**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are planned_input_billet_mass_kg, planned_single_billet_mass_t, is_multi_slit_flag. Do not substitute their estimates for labels. Planned crop can be estimated geometrically using cut-station section, length and density. Scale depends on temperature, time and atmosphere, while cobbles/rejects need separately measured events.

**Empirical evidence and unresolved assumptions.** Lab oxidation and strip/plate analogues support mechanisms. Targeted cobble literature and rebar study offer context only. No paired crop/cobble/scale/reject data. Reheating scope, dry/wet scale, recovery disposition, WIP and allocation unresolved. Geometry field overlap can inflate predictor count.

**Baseline, selection and evaluation.** Median and matched planned-mass Historical Rate, plus engineering crop benchmark for crop component. Compact Ridge first. Credible zeros needed before any hurdle. Group by production order/line campaign with forward cohorts; compare label component coverage and kg error/bias by dimensional product/regime, and independent cobble group counts. Apply train-only preprocessing, validation-only ranking and frozen evaluation.

**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. One pilot lot linking initial billet plan and physically segregated weighed/qualified bins, scale basis and WIP/recovery sign-off.

## Rebar Energy

Forecast scoped active electricity over a rolling campaign lot.

**Existing target.** `total_electrical_energy_kwh` in `kWh`. Total active electrical energy (kWh) consumed by main rolling mill stand drives and reheating furnace electrical auxiliaries per rolling campaign lot. Included items are mill_stand_main_drives, reheating_furnace_electrical_auxiliaries, water_cooling_pumps. Exclusions are reheating_furnace_natural_gas_thermal, meltshop_eaf_feeders. Factory confirmation remains `unconfirmed`.

**Proposed target and boundary.** `total_electrical_energy_kwh`. Rolling stand drives, reheating electrical auxiliaries and water-cooling pumps. Log other auxiliaries separately unless scope owner approves inclusion.

**Grain and cutoff.** One campaign lot, including named electrical components. Before first billet enters reheating. Freeze planned schedule, stage sequence and load plan.

**Pre-event comparison design.** Core candidates pending validation are `planned_billet_mass_t`, `target_rebar_diameter_mm`, `steel_grade_code`. Additional review decisions are `planned_reduction_and_pass_schedule` (method conditional), `planned_duration_hr` (method conditional). Duration, planned passes, temperature and grade enrich comparisons when known and supported; do not admit actual motor/lot electricity.

**Acquisition and identity.** 22 fields in the accepted acquisition minimum. Preserve factory-local `rolling_lot_id`, `production_order_id`, `mill_line_id`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. Map existing meter totals and lot overlap. Preserve idle and regeneration accounting.. Add synchronized stand telemetry and allocated branch meters only if justified.. Responsible review includes Mill electrical engineer and production historian owner.

**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are theoretical_nameplate_energy_kwh. Do not substitute their estimates for labels. Approximate positive drive work from torque/rotation or deformation parameters once. Add authorized reheat electrical auxiliary and cooling-pump energy. Keep fuel and regeneration accounting explicit.

**Empirical evidence and unresolved assumptions.** Egypt-linked industrial slit-rolling paper is narrower than full lot kWh. UCI has 15-minute site scope, no lot meter linkage. Allocation to synchronized lot, idle and meter import/export, active rating and planned pass detail unresolved.

**Baseline, selection and evaluation.** Median and eligible envelope rate comparison plus validated drive estimate. Prospective Ridge, then restricted HGB if labels cover line conditions. Group by lot campaign/order, forward time blocks. Whole-line holdout only for stated transfer goal. MAE kWh, bias, extreme errors and coverage/alignment. Apply train-only preprocessing, validation-only ranking and frozen evaluation.

**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. Start from existing drive, MCC and pump tags plus frozen pass and lot plan. Request small anonymized trial metadata through reviewed author/industrial channel.

## Scrap Yard Waste

Forecast physically measured, nonoverlapping contaminants per independently defined receipt after verifying entry exposure.

**Existing target.** `total_contaminant_kg` in `kg`. Total non-metallic waste mass (soil, water/moisture, and other debris) deducted upon unloading inspection of a scrap delivery. Included items are soil_dirt_deduction, water_moisture_deduction, other_non_metallic_debris. Exclusions are recoverable_ferrous_scrap_mass, rejected_full_truck_returned_to_supplier. Factory confirmation remains `unconfirmed`.

**Proposed target and boundary.** `total_contaminant_kg`. Physical, nonoverlapping soil, water and other contaminant masses on a declared basis. Keep commercial deductions separate.

**Grain and cutoff.** One independently defined incoming receipt/vehicle or shipment. Keep shipment lines separate if applicable.. Immediately after verified entry registration and the permitted entry weighing, before unloading or inspection. A later tare or inspected grade is unavailable.

**Pre-event comparison design.** Core candidates pending validation are `scrap_grade_code`. Additional review decisions are `supplier_code` (site conditional), `gross_delivery_mass_kg` (hold unresolved), `net_payload_at_entry_kg` (method conditional). Use declared grade only before inspection, threshold exposure scientific proof first. Supplier history only when prior event and its independent approved release are strictly earlier. Later tare, grade and settlement remain downstream.

**Acquisition and identity.** 23 fields in the accepted acquisition minimum. Preserve factory-local `scrap_delivery_id`, `supplier_group_id`, `weighbridge_id`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. Reconstruct annotated weigh and inspection workflow with declared fields, original method, zero states and first release clock.. Add representative moisture sampling, transport and earlier released supplier history after timing proof.. Responsible review includes Weighbridge supervisor and receiving QA.

**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are delivery_mass_metric_ton, entry_hour_of_day. Do not substitute their estimates for labels. Measured load and component masses require consistent gross/tare/settlement boundaries. Past release-aware supplier/grade history is a conditional predictor, never same-event physical output.

**Empirical evidence and unresolved assumptions.** ALCHIMIA recorded proxy only. B/C truck Pearson 0.169/0.176 becomes −0.144/−0.123 in common descriptive (15,000,35,000] kg window. B boats and C rail differ materially. Weight, tare, inspected true zeros, component method, supplier locality and B 1,241 repeated groups unresolved. A has no mode and B lacks entry time.

**Baseline, selection and evaluation.** Physical: median, approved exposure rate, compact Ridge only after proof. Recorded proxy: separately authorized design with explicit estimand and proven timing/grouping. No hurdle without verified zero mechanism. Group by verified receipt, shipment/supplier siblings and local mode. Forward holdout and factory isolation. Evaluate kg bias and coverage by mode, not pooled transport or anonymized cross-site codes. Apply train-only preprocessing, validation-only ranking and frozen evaluation.

**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. Priority author metadata clarification plus one consented redacted local receipt from entry → QA → approved release. No physical target from commercial deductions.

## Scrap Yard Energy

Forecast declared included active yard electricity by processing lot rather than delivery receipt.

**Existing target.** `total_electrical_energy_kwh` in `kWh`. Total active electrical energy (kWh) consumed by magnetic cranes, hydraulic shears, and scrap balers per scrap processing batch. Included items are magnetic_cranes, hydraulic_shears, scrap_balers. Exclusions are diesel_mobile_loaders, meltshop_eaf_transformer. Factory confirmation remains `unconfirmed`.

**Proposed target and boundary.** `total_electrical_energy_kwh`. Attributed active electricity of included magnetic cranes, hydraulic shears and balers. Reconcile shared operation, downtime and standby.

**Grain and cutoff.** One independently defined processing lot with equipment assignments. Before first included equipment action. Freeze operation sequence and planned duty and mass.

**Pre-event comparison design.** Core candidates pending validation are `planned_scrap_mass_t`, `planned_operation_mode`. Additional review decisions are `planned_cycles` (method conditional). Planned cycles, lift/travel and duty conditional on local practices. Track equipment identity for grouping. Never use clocked actual durations before cutoff.

**Acquisition and identity.** 18 fields in the accepted acquisition minimum. Preserve factory-local `reception_lot_id`, `delivery_batch_id`, `yard_area_id`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. Map included assets and intervals to lot data and existing feeder meters.. Add scoped asset meters, lifting/travel duty and approved occupancy allocation where coverage gaps persist.. Responsible review includes Yard dispatch lead and electrical engineer.

**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are theoretical_nameplate_energy_kwh. Do not substitute their estimates for labels. Lift work mgh is minimum mechanical work. Account for productive/duty/idle and overlap using actual calibrated active meters and allocations.

**Empirical evidence and unresolved assumptions.** Logistics crane evidence supports work and sensing analogues; facility proxy and ALCHIMIA give no processing-lot electricity. Lot window, shared assets, active input vs apparent/shaft ratings, idle/regeneration and allocation unresolved.

**Baseline, selection and evaluation.** Later median and positive verified exposure baseline, optional calibrated component comparison and compact Ridge. HGB only if independently supported. Grouped forward jobs and equipment coverage. Keep concurrent lot families together. MAE kWh, signed bias, extreme and allocated coverage by job class. Apply train-only preprocessing, validation-only ranking and frozen evaluation.

**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. Map available included meters and dispatch clocks. Resolve productive/idle overlap and unassigned residual before considering instrumentation.

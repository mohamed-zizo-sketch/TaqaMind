# Field definitions

Selected definition fields from the accepted external research artifact. Rows retain their original grain and order.

| Field ID | Entity | Definition | Unit | Quantity kind | Requirement | Availability |
| --- | --- | --- | --- | --- | --- | --- |
| FAC.tenant_id | FAC | Legal tenant namespace | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| FAC.factory_id | FAC | Canonical factory key within tenant | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| FAC.site_id | FAC | Physical plant key within factory | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| FAC.site_zone | FAC | Approved IANA timezone such as Africa/Cairo | Not applicable | TIMEZONE | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| FAC.calendar_id | FAC | Site reporting and accounting calendar reference | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| FAC.legal_entity_id | FAC | Ledger company code for recognized accounting | Not applicable | IDENTITY | CONDITIONAL | Released when owner approves |
| FAC.source_crosswalk | FAC | Reviewed source local-to-canonical mapping version | Not applicable | IDENTITY | CONDITIONAL | Released when owner approves |
| AST.asset_id | AST | Stable equipment identity within site | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| AST.config_id | AST | Immutable approved configuration revision ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| AST.line_id | AST | Site line or area key | Not applicable | IDENTITY | CONDITIONAL | Commissioning and engineering approval |
| AST.asset_class | AST | EAF, mill, crane, baler, shear or other approved type | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| AST.equipment_zone | AST | Approved instrument or layout zone | Not applicable | IDENTITY | CONDITIONAL | Commissioning and engineering approval |
| AST.rated_value | AST | Rated value for context with matching unit | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Commissioning and engineering approval |
| AST.rated_unit | AST | Nameplate unit, equipment capability context only | Not applicable | UNIT_METADATA | CONDITIONAL | Commissioning and engineering approval |
| AST.effective_start | AST | Inclusive configuration start | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| AST.effective_end | AST | Exclusive configuration end | Not applicable | TIME | CONDITIONAL | Commissioning and engineering approval |
| AST.engineering_approval | AST | Evidence approving configuration and applicability | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| GRA.grade_id | GRA | Site-local grade or product identifier | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| GRA.grade_kind | GRA | Product grade or material grade | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| GRA.grade_code | GRA | Raw source grade mapping key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| GRA.product_id | GRA | Catalog product identity where grading applies | Not applicable | IDENTITY | CONDITIONAL | Released when owner approves |
| GRA.diameter_mm | GRA | Released product diameter | mm | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Released when owner approves |
| GRA.length_m | GRA | Qualified required product length | m | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Released when owner approves |
| GRA.grade_method_id | GRA | Effective definition, recipe or sampling reference | Not applicable | IDENTITY | CONDITIONAL | Released when owner approves |
| EVT.event_id | EVT | Stable canonical heat, lot, receipt or handling event ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| EVT.event_kind | EVT | EAF_HEAT, ROLLING_LOT, RECEIPT or HANDLING | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| EVT.asset_id | EVT | Executing asset or mutually exclusive stage | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| EVT.asset_config_id | EVT | Applicable installed configuration | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| EVT.grade_id | EVT | Approved product or feed basis | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| EVT.start_at | EVT | Actual production or handling start | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| EVT.completion_at | EVT | Actual process completion, not administrative close | Not applicable | TIME | CONDITIONAL | Event close and certified revisions |
| EVT.prior_tap_at | EVT | Previous tap used for verified tap-to-tap clock | Not applicable | TIME | CONDITIONAL | Event close and certified revisions |
| EVT.released_at | EVT | Authorized event quality or production release | Not applicable | TIME | CONDITIONAL | Event close and certified revisions |
| EVT.handling_stage_id | EVT | Receipt, sorting, internal transfer or processing stage | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| EVT.receipt_id | EVT | Crosswalk only for event explicitly tied to receipt | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| EVT.process_regime_id | EVT | Owner-approved process regime, mix and ideal-rate key | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| PLN.plan_id | PLN | Stable planning snapshot ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| PLN.event_id | PLN | Canonical scheduled job/event | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| PLN.frozen_at | PLN | Cutoff at which plan version was frozen | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| PLN.planned_start | PLN | Start of expected operating window | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| PLN.planned_end | PLN | Exclusive end of expected operating window | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| PLN.planned_good_mass_t | PLN | Frozen expected released good mass for attainment | t | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Freeze as of decision, publish cancellations |
| PLN.planned_charge_t | PLN | Frozen EAF recipe quantity, separate from measured exposure | t | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Freeze as of decision, publish cancellations |
| PLN.plan_state | PLN | Expected, approved-cancelled, shutdown or excluded with reason | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| PLN.on_time_rule_id | PLN | Approved tolerance and assignment policy | Not applicable | IDENTITY | CONDITIONAL | Freeze as of decision, publish cancellations |
| MOV.movement_id | MOV | Unique weigh/transfer identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.event_id | MOV | Canonical heat/lot/receipt operation | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MOV.material_fragment_id | MOV | Unique material genealogy key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.parent_fragment_id | MOV | Prior issued, returned or split fragment key | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MOV.grade_id | MOV | Applicable scrap/DRI, billet, alloy or output grade | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MOV.movement_type | MOV | CHARGE_SCRAP, CHARGE_DRI, HOT_METAL, ALLOY, OPEN_HEEL, CLOSE_HEEL, TAP, SLAG, DUST, BILLET, OPEN_WIP, CLOSE_WIP, FINISHED, CROP, COBBLE, SCALE, RETURN, RECOVERY, DISPOSE, ISSUE or TRANSFER | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.quantity | MOV | Certified movement mass with declared basis | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.unit | MOV | Physical mass unit | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.quantity_basis | MOV | Gross material, elemental Fe, oxide, dry or wet mass | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.occurred_at | MOV | Movement physical event time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.boundary_id | MOV | Approved process measurement boundary | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.method_id | MOV | Scale/assay route or documented manual measurement | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MOV.instrument_id | MOV | Scale, crane or weighbridge reference | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MOV.qualification_id | MOV | Measurement acceptance evidence | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| ASY.assay_id | ASY | Unique authorized laboratory result ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.fragment_id | ASY | Associated sample/physical material identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.sample_id | ASY | Laboratory sample identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.analyte | ASY | Fe, moisture or owner-approved analyte | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.fraction | ASY | Mass fraction from approved wet/dry assay basis | fraction | Physical or operational value on approved quantity kind, method and boundary | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.basis | ASY | Declared sample and moisture basis | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.method_id | ASY | Accredited procedure or reviewed manual protocol | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| ASY.measured_at | ASY | Assay observation timestamp | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After method release |
| DSP.disposition_id | DSP | Stable unique source disposition ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.fragment_id | DSP | Original material genealogy identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.event_id | DSP | Event producing or receiving the fragment | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.disposition_type | DSP | FIRST_PASS_GOOD, RELEASED_GOOD, REWORK, REJECT, RECOVERABLE, UNRECOVERABLE or COPRODUCT | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.disposition_mass | DSP | Qualified disposed mass when reporting mass basis | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | After review and release |
| DSP.disposition_count | DSP | Qualified count when reporting count basis | Not applicable | COUNT_OR_VERSION | CONDITIONAL | After review and release |
| DSP.disposition_unit | DSP | Selected disposition quantity unit | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.terminal | DSP | Terminal flag for lifecycle policy | Not applicable | STATE | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.release_at | DSP | Owner-approved release time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| DSP.recovery_credit_ref | DSP | Approved matched financial recovery line | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| STA.state_id | STA | Stable interval state identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Real time plus stable validated windows |
| STA.asset_id | STA | Asset key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Real time plus stable validated windows |
| STA.event_id | STA | Matched event where attributable | Not applicable | IDENTITY | CONDITIONAL | Real time plus stable validated windows |
| STA.state | STA | RUN, IDLE, STARTUP, SHUTDOWN, CHANGEOVER, PLANNED_STOP, UNPLANNED_STOP | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Real time plus stable validated windows |
| STA.start_at | STA | Inclusive operating state start | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Real time plus stable validated windows |
| STA.end_at | STA | Exclusive operating state end | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Real time plus stable validated windows |
| STA.cause_id | STA | Approved downtime classification | Not applicable | IDENTITY | CONDITIONAL | Real time plus stable validated windows |
| STA.schedule_rule_id | STA | Approved plan overlap and state reconciliation | Not applicable | IDENTITY | CONDITIONAL | Real time plus stable validated windows |
| STA.state_method_id | STA | Signal derivation or timed operator log | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Real time plus stable validated windows |
| CAP.capacity_id | CAP | Stable capacity or ideal policy identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| CAP.asset_id | CAP | Asset key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| CAP.grade_id | CAP | Qualified grade if not asset-wide | Not applicable | IDENTITY | CONDITIONAL | Commissioning and engineering approval |
| CAP.regime_id | CAP | Approved operating regime | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| CAP.ideal_time_per_unit_h | CAP | Engineering approved ideal cycle time | h/count | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Commissioning and engineering approval |
| CAP.ideal_rate_t_per_h | CAP | Alternative approved production rate | t/h | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Commissioning and engineering approval |
| CAP.usable_capacity_t | CAP | Approved usable capacity in matching window | t | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Commissioning and engineering approval |
| CAP.approval_id | CAP | Technical owner approval | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| CAP.effective_start | CAP | Inclusive availability of this policy | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| CAP.effective_end | CAP | Exclusive end | Not applicable | TIME | CONDITIONAL | Commissioning and engineering approval |
| REC.receipt_id | REC | Canonical verified independent receipt | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Per weighing and approved receipt release |
| REC.delivery_id | REC | Carrier/shipment identifier, not automatically observation grain | Not applicable | IDENTITY | CONDITIONAL | Per weighing and approved receipt release |
| REC.supplier_id | REC | Local supplier master key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Per weighing and approved receipt release |
| REC.commitment_id | REC | Frozen PO commitment link where known | Not applicable | IDENTITY | CONDITIONAL | Per weighing and approved receipt release |
| REC.material_grade_id | REC | Approved material category at defined stage | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Per weighing and approved receipt release |
| REC.transport_mode | REC | Truck, rail, boat, other or unknown | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Per weighing and approved receipt release |
| REC.gross_mass_kg | REC | Empty plus loaded vehicle mass if source defines gross | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Per weighing and approved receipt release |
| REC.tare_mass_kg | REC | Verified tare on comparable truck or shipment basis | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Per weighing and approved receipt release |
| REC.net_payload_kg | REC | Released physical payload, independently derived or qualified | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Per weighing and approved receipt release |
| REC.accepted_mass_kg | REC | Accepted physical mass if partly accepted | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Per weighing and approved receipt release |
| REC.rejected_mass_kg | REC | Released rejected physical mass | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Per weighing and approved receipt release |
| REC.weigh_method_id | REC | Weighbridge method, scale and sequence evidence | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Per weighing and approved receipt release |
| REC.arrived_at | REC | Clocked source arrival | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Per weighing and approved receipt release |
| REC.receipt_release_at | REC | Approved receipt and quality release | Not applicable | TIME | CONDITIONAL | Per weighing and approved receipt release |
| SUP.supplier_id | SUP | Unique supplier key in local site namespace | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| SUP.raw_supplier_code | SUP | Prior source key preserved with scoped crosswalk | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| SUP.supplier_approval_id | SUP | Approved master-data version | Not applicable | IDENTITY | CONDITIONAL | Frozen promise, revisions and commercial release |
| SUP.effective_start | SUP | Inclusive validity | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| SUP.effective_end | SUP | Exclusive validity | Not applicable | TIME | CONDITIONAL | Frozen promise, revisions and commercial release |
| COM.commitment_id | COM | Unique independently frozen PO delivery commitment | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| COM.supplier_id | COM | Local supplier master key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| COM.agreement_id | COM | Authorized purchase agreement version | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| COM.committed_quantity_t | COM | Approved promised volume | t | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Frozen promise, revisions and commercial release |
| COM.expected_start | COM | Start permitted delivery window | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| COM.expected_end | COM | End permitted delivery window | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| COM.fulfilment_rule_id | COM | Quantity, timing and cancellation eligibility rules | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Frozen promise, revisions and commercial release |
| COM.effective_price | COM | Authorized price per compatible rate basis | currency/t | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Frozen promise, revisions and commercial release |
| COM.currency | COM | Separate ISO currency code | Not applicable | CURRENCY | CONDITIONAL | Frozen promise, revisions and commercial release |
| COM.settlement_id | COM | Separate recognized commercial settlement key | Not applicable | IDENTITY | CONDITIONAL | Frozen promise, revisions and commercial release |
| COM.commercial_adjustment | COM | Approved priced deduction or credit, no physical mass claim | currency | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Frozen promise, revisions and commercial release |
| INS.inspection_id | INS | Released inspection identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| INS.receipt_id | INS | Qualified receipt foreign key | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| INS.event_id | INS | Canonical production event if not receipt-specific | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| INS.sample_id | INS | Unique sample identity | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| INS.soil_kg | INS | Eligible physical soil measurement or explicitly tagged recorded proxy | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | After review and release |
| INS.water_kg | INS | Eligible physical water quantity on approved moisture basis or recorded proxy | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | After review and release |
| INS.other_kg | INS | Disjoint other component reading or recorded proxy | kg | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | After review and release |
| INS.moisture_basis | INS | Declared dry, wet or other approved evaluation basis | Not applicable | CATEGORY | CONDITIONAL | After review and release |
| INS.actual_method_id | INS | Measurement and sample-to-receipt aggregation rule version | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| INS.release_decision | INS | Accepted, partially accepted, rejected, pending or unknown | Not applicable | CATEGORY | CONDITIONAL | After review and release |
| INS.zero_meaning | INS | Measured zero, coded zero, below detection, missing or unresolved | Not applicable | CATEGORY | CONDITIONAL | After review and release |
| INS.measured_at | INS | Instrument/sample observation time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| INS.inspected_release_at | INS | Authoritative quality release time | Not applicable | TIME | CONDITIONAL | After review and release |
| INV.snapshot_id | INV | Unique snapshot identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Post/reconcile/close |
| INV.location_id | INV | Owned stock location or WIP scope | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Post/reconcile/close |
| INV.material_grade_id | INV | Qualified comparable grade | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Post/reconcile/close |
| INV.quantity_t | INV | Owned inventory mass on physical basis | t | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Post/reconcile/close |
| INV.carrying_value | INV | Controller-approved recognized stock value | currency | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Post/reconcile/close |
| INV.currency | INV | Currency of carrying value | Not applicable | CURRENCY | CONDITIONAL | Post/reconcile/close |
| INV.valuation_basis_id | INV | Effective accounting valuation and ownership policy | Not applicable | IDENTITY | CONDITIONAL | Post/reconcile/close |
| INV.snapshot_at | INV | Stock timestamp, use next snapshot to establish duration | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Post/reconcile/close |
| MTR.meter_id | MTR | Unique physical meter or channel scope identifier | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| MTR.meter_config_id | MTR | Immutable topology configuration key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| MTR.parent_meter_id | MTR | Immediate physical parent meter identity | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| MTR.site_asset_id | MTR | Asset or feeder served | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| MTR.channel_id | MTR | Directional source channel | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| MTR.installed_unit | MTR | Native measurement unit | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| MTR.effective_start | MTR | Inclusive topology instant | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| MTR.effective_end | MTR | Exclusive replacement instant | Not applicable | TIME | CONDITIONAL | Increment ingestion and qualified release |
| BND.boundary_id | BND | Approved physical scope ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.boundary_version | BND | Positive measurement definition version | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.meter_id | BND | Physical member meter | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.member_role | BND | Required, complementary, residual source or excluded | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.boundary_kind | BND | Electrical import, export, signed net, fuel thermal or approved physical material boundary | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.effective_start | BND | Inclusive membership start | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.effective_end | BND | Exclusive membership end | Not applicable | TIME | CONDITIONAL | Increment ingestion and qualified release |
| BND.boundary_approval_id | BND | Energy or process owner sign-off | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| BND.overlap_policy_id | BND | Topology and exclusions declaration | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.interval_id | INT | Canonical measurement interval identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.meter_id | INT | Meter topology key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.configuration_id | INT | Effective topology configuration | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.boundary_id | INT | Physical measurement scope | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.boundary_version | INT | Positive selected membership version | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.direction | INT | IMPORT, EXPORT, NET or FUEL | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.reading_type | INT | INCREMENT, AVERAGE_POWER, REGISTER or INSTANT_SAMPLE | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.reading_value | INT | Uncoerced source reading, normalized only with provenance | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.unit | INT | Reading native unit compatible with kind | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.start_at | INT | Inclusive zoned interval beginning | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.end_at | INT | Exclusive zoned interval end | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.label_convention | INT | Start, end, instantaneous or explicitly identified source convention | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.quality_state | INT | Measured, invalid, estimated, missing or approved qualified | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| INT.calibration_id | INT | Effective instrumentation certificate | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| INT.reset_event_id | INT | Documented reset or rollover reference if relevant | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| CAL.certificate_id | CAL | Stable calibration or reset evidence identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| CAL.instrument_id | CAL | Meter, scale or sensor identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| CAL.certificate_type | CAL | CALIBRATION, RESET, ROLLOVER | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| CAL.effective_start | CAL | Inclusive qualification start | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| CAL.effective_end | CAL | Exclusive expiry/replacement | Not applicable | TIME | CONDITIONAL | Increment ingestion and qualified release |
| CAL.method_id | CAL | Instrument owner protocol | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| CAL.error_bound | CAL | Owner-approved signed/absolute error model with unit | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Increment ingestion and qualified release |
| CAL.rollover_modulus | CAL | Verified positive cumulative register rollover limit | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Increment ingestion and qualified release |
| CAL.approval_id | CAL | Instrument owner certificate | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| EAL.energy_allocation_id | EAL | Unique interval-recipient-method bridge key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| EAL.interval_id | EAL | One calibrated source interval | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| EAL.event_id | EAL | Recipient canonical event | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| EAL.weight | EAL | Authorized allocation share, partition must conserve | fraction | Rate or allocated amount on recognized financial or policy basis | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| EAL.allocated_kwh | EAL | Estimated attributable energy for scope and window | kWh | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Increment ingestion and qualified release |
| EAL.method_id | EAL | Approved allocation version and uncertainty model | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| EAL.approval_id | EAL | Energy owner authorization | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.fuel_id | FUL | Stable measured quantity identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.event_id | FUL | Qualified affected event | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| FUL.asset_id | FUL | Fuel consumer or independent boundary | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.fuel_kind | FUL | Declared carrier or certified grade | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.fuel_quantity | FUL | Measured fuel quantity | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.fuel_unit | FUL | Compatible L, Nm3 or kg and reference conditions | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.lower_heating_value | FUL | Compatible certified LHV per unit | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Increment ingestion and qualified release |
| FUL.lhv_unit | FUL | MJ per measured unit when reporting thermal input | Not applicable | UNIT_METADATA | CONDITIONAL | Increment ingestion and qualified release |
| FUL.start_at | FUL | Inclusive exposure | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.end_at | FUL | Exclusive exposure | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Increment ingestion and qualified release |
| FUL.basis_approval_id | FUL | Effective fuel standard conditions and certificate | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| TAR.tariff_id | TAR | Identity of effective approved version | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.account_id | TAR | Supplier billing account identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.boundary_id | TAR | Applicable meter scope | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.currency | TAR | Authorized rate currency | Not applicable | CURRENCY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.effective_start | TAR | Inclusive price validity | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.effective_end | TAR | Exclusive price validity | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.usage_rate | TAR | Metered usage charge coefficient | currency/kWh | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| TAR.demand_rate | TAR | Approved coincident-demand coefficient | currency/kW | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| TAR.fixed_charge | TAR | Applicable fixed account fee | currency | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| TAR.time_of_use_code | TAR | Approved interval category under billing calendar | Not applicable | CATEGORY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| TAR.demand_rule_id | TAR | Billing peak, ratchet and demand integration policy | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| TAR.tax_fee_rule_id | TAR | Statutory fees and tax basis reference | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| TAR.billing_calendar_id | TAR | Approved legal billing calendar | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| TAR.tariff_approval_id | TAR | Current signed effective source | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.posting_id | POS | Canonical unique posting or registered scenario contribution | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.invoice_id | POS | Supplier or customer invoice reconciliation ID | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.account_id | POS | Legal account or cost center | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.scope_event_id | POS | Direct link to event only where posting scope is authoritative | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.settlement_id | POS | Commercial purchase/receipt settlement linkage | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.posting_type | POS | PURCHASE, ISSUE, LOSS, RECOVERY_CREDIT, USAGE, DEMAND, FIXED, TAX_FEE, FUEL, LABOR, QUALITY, CONVERSION, EQUIPMENT, INVENTORY, BUDGET or SCENARIO | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.amount | POS | Signed recognized or explicitly estimated money value | currency | Rate or allocated amount on recognized financial or policy basis | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.currency | POS | Original approved ISO currency | Not applicable | CURRENCY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.quantity_basis | POS | Mass, meter energy, demand, time, posted line basis or other approved category | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.quantity | POS | Linked valuation quantity if applicable | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.quantity_unit | POS | Named underlying quantity unit | Not applicable | UNIT_METADATA | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.price | POS | Approved same-basis per-unit amount if applicable | Companion field / named basis | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.rate_basis_id | POS | Effective tariff, settlement or valuation version | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.recognition_rule_id | POS | Controller-approved cost recognition policy | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.posting_at | POS | Ledger timestamp or scenario registration | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.effective_at | POS | Value or rate effective time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.accounting_period_id | POS | Approved posting period | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| POS.credit_reference | POS | Uniquely recognized recovery or adjustment | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.reversal_of | POS | Prior source line reversed by this new record | Not applicable | IDENTITY | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| POS.cost_origin | POS | INCURRED, ESTIMATED, PREDICTED_COST or PLANNED | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.fx_id | FXR | Approved unique exchange rate evidence | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.from_currency | FXR | Source currency | Not applicable | CURRENCY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.to_currency | FXR | Reporting currency | Not applicable | CURRENCY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.rate | FXR | Positive reporting currency per source currency | fraction | Rate or allocated amount on recognized financial or policy basis | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.effective_at | FXR | Approved rate date or period instant | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.provider_id | FXR | Rate source and evidence | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| FXR.approval_id | FXR | Controller-approved conversion convention | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PAL.allocation_id | PAL | Unique reconciled recipient allocation identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PAL.posting_id | PAL | Source ledger/configured cost scenario line | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PAL.recipient_id | PAL | Canonical cost object, event or scoped asset | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PAL.weight | PAL | Conserved approved signed amount partition share | fraction | Rate or allocated amount on recognized financial or policy basis | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PAL.allocated_amount | PAL | Derived value tied to original currency | currency | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Posted effective time; distinct revision and booking periods |
| PAL.allocation_method_id | PAL | Registered approved allocation basis | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PAL.approval_id | PAL | Controller authorization | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Posted effective time; distinct revision and booking periods |
| PRQ.request_id | PRQ | Scoped stable request identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.task_id | PRQ | Published prediction task key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.event_id | PRQ | Canonical eligible production event for production purpose | Not applicable | IDENTITY | CONDITIONAL | Capture, decision issue and released lineage record |
| PRQ.event_version | PRQ | Frozen eligible revision | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Capture, decision issue and released lineage record |
| PRQ.target_id | PRQ | Exact target definition ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.target_version | PRQ | Normalized positive version with raw registry provenance | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.prediction_purpose | PRQ | PRODUCTION, RETROSPECTIVE, BACKTEST or WHAT_IF | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.requested_at | PRQ | Clocked submission timestamp | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.request_status | PRQ | SUCCESS, FAILED, BLOCKED or PENDING | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.retry_of | PRQ | Prior request retried under controlled lineage | Not applicable | IDENTITY | CONDITIONAL | Capture, decision issue and released lineage record |
| OBS.observation_id | OBS | Unique verified input snapshot | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| OBS.request_id | OBS | Authoritative request link | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| OBS.event_id | OBS | Input event link where known | Not applicable | IDENTITY | CONDITIONAL | Capture, decision issue and released lineage record |
| OBS.event_version | OBS | Frozen event revision when used | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Capture, decision issue and released lineage record |
| OBS.source_available_at | OBS | Latest availability among contributing features | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| OBS.captured_at | OBS | Input capture timestamp | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| OBS.snapshot_digest | OBS | Stable content identity with normalized scope | Not applicable | DIGEST | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| OBS.verification_state | OBS | Accepted, rejected or superseded | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| OBS.feature_manifest_id | OBS | Versions and source field availability evidence | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.response_id | PRD | Unique completed successful response | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.request_id | PRD | Canonical request foreign key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.observation_id | PRD | Verified input observation ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.event_id | PRD | Scoped event key for production | Not applicable | IDENTITY | CONDITIONAL | Capture, decision issue and released lineage record |
| PRD.event_version | PRD | Specific eligible event revision | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Capture, decision issue and released lineage record |
| PRD.target_id | PRD | Exact target definition | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.target_version | PRD | Normalized authoritative target version | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.model_id | PRD | Governed registry model identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.model_version | PRD | Exact published model version ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.contract_version | PRD | Published task dataset or contract version | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.predicted_value | PRD | Finite model output with matching native unit | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.unit | PRD | Target native unit | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.boundary_id | PRD | Target physical or outcome boundary | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.issued_at | PRD | Successful actionable time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRD.decision_cutoff | PRD | Latest permitted prospective issue for the decision | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| ACT.actual_id | ACT | Stable original measured outcome identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.event_id | ACT | Canonical production event | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.event_version | ACT | Specific approved event revision | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.task_id | ACT | Analytical task key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.target_id | ACT | Exact declared target | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.target_version | ACT | Authoritative target definition version | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.measured_value | ACT | Qualified measured target, missing is not zero | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | After review and release |
| ACT.unit | ACT | Matched canonical native quantity unit | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.boundary_id | ACT | Approved outcome scope | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.measurement_method_id | ACT | Reviewed actual measurement method and source | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.measured_at | ACT | Physical measurement time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.released_at | ACT | Source outcome release | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.approved_at | ACT | Business authorization time | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| ACT.outcome_state | ACT | Approved, withdrawn, pending or invalid | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| LNK.link_id | LNK | Unique pair decision identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.response_id | LNK | Authorized prediction response | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.actual_id | LNK | Authoritative actual stable key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.actual_version | LNK | Selected as-of actual revision | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.event_id | LNK | Qualified canonical event | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.event_version | LNK | Frozen event revision | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.purpose | LNK | Prospective, retrospective, backtest or scenario | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.match_policy_id | LNK | Exact selection and target compatibility rule | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.report_as_of | LNK | Revision cutoff for reproducibility | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| LNK.link_state | LNK | Valid, unavailable, pending, invalid or withdrawn | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| POP.population_id | POP | Stable independent expected cohort identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.population_version | POP | Positive snapshot revision | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.scope_id | POP | Canonical scoped metric and eligible organization | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.authority_source | POP | SCHEDULE, METER_MAP, QA_PLAN, PO_COMMITMENT, RELEASE_POLICY or FIELD_POLICY | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.policy_id | POP | Versioned eligibility and cancellation rules | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.frozen_at | POP | Frozen as-of independent population cutoff | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.effective_start | POP | Inclusive exposure start | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.effective_end | POP | Exclusive exposure end | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| POP.population_status | POP | Known complete, missing or withdrawn, with evidence | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.population_id | MEM | Expected cohort stable ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.population_version | MEM | Exact frozen population version | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.member_id | MEM | Expected event/window/field or maturity opportunity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.expected_owner_key | MEM | Independent event, receipt, meter or field key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.member_kind | MEM | Event, prediction, outcome, field, delivery, inspection or meter interval | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.expected_start | MEM | Inclusive expected modeled exposure | Not applicable | TIME | CONDITIONAL | Freeze as of decision, publish cancellations |
| MEM.expected_end | MEM | Exclusive expected exposure | Not applicable | TIME | CONDITIONAL | Freeze as of decision, publish cancellations |
| MEM.due_at | MEM | Release or operational maturity cutoff | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.member_state | MEM | EXPECTED, CANCELLED, NOT_APPLICABLE or PLANNED_DOWNTIME | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MEM.policy_reason_id | MEM | Versioned reason/exclusion evidence | Not applicable | IDENTITY | CONDITIONAL | Freeze as of decision, publish cancellations |
| REV.record_id | REV | Canonical original ID scoped to entity/site | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.record_version | REV | Strict positive revision sequence | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.entity_code | REV | Registered entity namespace key | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.previous_version | REV | Required explicit predecessor for superseding revisions | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Released when owner approves |
| REV.effective_start | REV | Inclusive effective start, distinct from release | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.effective_end | REV | Exclusive effective end | Not applicable | TIME | CONDITIONAL | Released when owner approves |
| REV.observed_at | REV | Business observation timestamp for this version | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.recorded_at | REV | Source ingestion timestamp | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.released_at | REV | Availability to governed consumers | Not applicable | TIME | CONDITIONAL | Released when owner approves |
| REV.revision_at | REV | Source correction or append timestamp | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.approved_at | REV | Actual authorization timestamp if required | Not applicable | TIME | CONDITIONAL | Released when owner approves |
| REV.revision_action | REV | CREATE, CORRECT, CANCEL, REVERSE, REPLACE or WITHDRAW | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.previous_record_id | REV | Original line for reversal or explicit replacement | Not applicable | IDENTITY | CONDITIONAL | Released when owner approves |
| REV.revision_reason | REV | Reason evidence for additions or corrections | Not applicable | IDENTITY | CONDITIONAL | Released when owner approves |
| REV.approval_status | REV | Pending, approved, withdrawn, invalid or superseded | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.source_ref | REV | Immutable source evidence and normalization version | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Released when owner approves |
| REV.original_local_text | REV | Unconverted timestamp string retained if relevant | Not applicable | PROVENANCE | CONDITIONAL | Released when owner approves |
| REV.source_zone | REV | Original IANA zone, not assumed fixed offset | Not applicable | TIMEZONE | CONDITIONAL | Released when owner approves |
| REV.source_status_raw | REV | Original source category where normalized | Not applicable | PROVENANCE | CONDITIONAL | Released when owner approves |
| QAL.qualification_id | QAL | Versioned assessment identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.population_id | QAL | Independent applicable expected cohort | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.population_version | QAL | Exact snapshot revision | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.member_id | QAL | Canonical expected member within snapshot | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.field_id | QAL | Stable field dictionary reference | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.observed_status | QAL | Absent, present, pending, invalid or qualified | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.finite_numeric | QAL | Native finite and domain-valid numeric evidence | Not applicable | STATE | CONDITIONAL | After review and release |
| QAL.method_valid | QAL | Approved physical measurement and method | Not applicable | STATE | CONDITIONAL | After review and release |
| QAL.calibration_id | QAL | Approved instrument reference if required | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| QAL.released_qualified | QAL | Allowed business qualification at cutoff | Not applicable | STATE | CONDITIONAL | After review and release |
| QAL.assessed_at | QAL | Qualification as-of timestamp | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| QAL.evidence_ref | QAL | Source version and quality record linkage | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | After review and release |
| CLK.calendar_id | CLK | Site-approved schedule or billing key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.period_id | CLK | Unique shift, report or accounting interval ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.calendar_version | CLK | Positive calendar revision | Not applicable | COUNT_OR_VERSION | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.period_kind | CLK | Shift, report month, billing, accounting or operation | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.iana_zone | CLK | Owner-approved IANA timezone | Not applicable | TIMEZONE | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.start_at | CLK | Inclusive boundary with offset | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.end_at | CLK | Exclusive boundary with offset | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| CLK.approval_id | CLK | Site scheduling or controller owner evidence | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Freeze as of decision, publish cancellations |
| MIX.mix_id | MIX | Stable comparison and normalization snapshot key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MIX.stratum_id | MIX | Attached regime/grade/mode and boundary combination | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MIX.reference_weight | MIX | Nonnegative frozen stratum weight; shares sum one | fraction | Rate or allocated amount on recognized financial or policy basis | CONDITIONAL | Event close and certified revisions |
| MIX.reference_period | MIX | Approved reference calendar period | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| MIX.compared_period | MIX | Comparable period when defined | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MIX.feature_id | MIX | Drift feature identity version | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MIX.category_id | MIX | Frozen bin/category definition | Not applicable | IDENTITY | CONDITIONAL | Event close and certified revisions |
| MIX.support_count | MIX | Qualified exposure count, if used as a normalized derived input | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Event close and certified revisions |
| MIX.approved_method_id | MIX | Approved scale, comparable support and overlap rule | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| ORP.parameter_id | ORP | Canonical approved engineering parameter ID | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.scope_id | ORP | Asset, boundary or process scope | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.parameter_kind | ORP | Capacity, limit, demand, price or eligible scenario | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.value | ORP | Owner-qualified parameter estimate or bound | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.unit | ORP | Native canonical parameter quantity basis | Not applicable | UNIT_METADATA | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.lower_bound | ORP | Approved uncertainty or operating bound under declared method | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Commissioning and engineering approval |
| ORP.upper_bound | ORP | Approved uncertainty or operating bound under declared method | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Commissioning and engineering approval |
| ORP.valid_from | ORP | Inclusive effective instant | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.valid_to | ORP | Expiry instant | Not applicable | TIME | CONDITIONAL | Commissioning and engineering approval |
| ORP.uncertainty_rule_id | ORP | Uncertainty, calibration and restriction register | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| ORP.owner_approval_id | ORP | Independent safety/process/accounting authorization | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Commissioning and engineering approval |
| MOV.unit_count | MOV | Qualified original or produced unique unit count on the specific grade and movement basis | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Event close and certified revisions |
| INS.source_row_id | INS | Immutable source-record key for anonymous datasets, separate from validated receipt ID | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| INS.source_local_supplier | INS | Plant-local supplier category for exploratory use | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| INS.source_local_grade | INS | Plant-local grade category on file basis | Not applicable | IDENTITY | CONDITIONAL | After review and release |
| INS.source_mode_code | INS | Recorded transport category, unspecified if absent | Not applicable | CATEGORY | CONDITIONAL | After review and release |
| FEA.feature_instance_id | FEA | Observation-by-feature immutable identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| FEA.observation_id | FEA | Verified input snapshot owner | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| FEA.feature_id | FEA | Versioned feature dictionary identity | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| FEA.observed_state | FEA | Present, missing, invalid or inapplicable | Not applicable | CATEGORY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| FEA.numeric_value | FEA | Finite canonical numeric value if feature is numeric | Companion field / named basis | Physical or operational value on approved quantity kind, method and boundary | CONDITIONAL | Capture, decision issue and released lineage record |
| FEA.category_value | FEA | Qualified categorized or binned value under registered dictionary | Not applicable | IDENTITY | CONDITIONAL | Capture, decision issue and released lineage record |
| FEA.unit | FEA | Native physical unit when numeric | Not applicable | UNIT_METADATA | CONDITIONAL | Capture, decision issue and released lineage record |
| FEA.available_at | FEA | Original source availability at prediction or baseline cutoff | Not applicable | TIME | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| EAL.uncertainty_ref | EAL | Approved installation-specific uncertainty evidence for estimated allocation | Not applicable | IDENTITY | CONDITIONAL | Increment ingestion and qualified release |
| EVT.domain_id | EVT | Governed published domain key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| EVT.subsector_id | EVT | EAF, Rebar or Scrap process namespace | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Event close and certified revisions |
| PRQ.domain_id | PRQ | Governed published domain key | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| PRQ.subsector_id | PRQ | Authorized Iron process namespace for prediction request | Not applicable | IDENTITY | REQUIRED_WITHIN_SELECTED_ENTITY | Capture, decision issue and released lineage record |
| MEM.event_version | MEM | Exact event revision when population includes prediction eligibility | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Freeze as of decision, publish cancellations |
| MEM.decision_cutoff | MEM | Frozen prospective cutoff for eligible prediction response | Not applicable | TIME | CONDITIONAL | Freeze as of decision, publish cancellations |
| MEM.task_id | MEM | Production task membership key where applicable | Not applicable | IDENTITY | CONDITIONAL | Freeze as of decision, publish cancellations |
| MEM.target_id | MEM | Expected target definition key if reporting a prediction cohort | Not applicable | IDENTITY | CONDITIONAL | Freeze as of decision, publish cancellations |
| MEM.target_version | MEM | Frozen expected target version if reporting a prediction cohort | Not applicable | COUNT_OR_VERSION | CONDITIONAL | Freeze as of decision, publish cancellations |

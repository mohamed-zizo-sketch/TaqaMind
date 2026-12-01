# IR-R-B scientific research report

## Findings and decision

Scrap Waste remains the strongest directly inspectable research case. Its resolved observations are descriptive recorded components, with physical contamination, tare and reporting semantics still unresolved. The observed associations depend on transport and the weight window.

- The three original ALCHIMIA datasets contain 40,797 source records. B has 1,241 ID groups of two records. Of those, 91 groups have identical rows and 1,150 have varying rows. Independent delivery counts remain unknown. The primary analysis uses original rows without collapsing identities.
- Pooled Weight/proxy Pearson is 0.718 in B. B Truck is 0.169 and B Boat 0.733. C Truck is 0.176 and C Rail car −0.248, while pooled C is 0.468. Restricting B/C trucks to the common descriptive weight window (15,000, 35,000] kg yields −0.144 and −0.123 respectively, on 12,715 and 6,593 rows. This is a selected support comparison, not an adjusted causal result or an engineering range.
- Plant A/B/C recorded-zero percentages are 26.32%, 8.77% and 1.78%. B and C separate into distinctly different mode contexts. The variation may reflect transport, grade, supplier and inspection or commercial conventions. Equal coded names give no cross-plant entity match.
- The 122 Checkpoint A evidence rows have a corresponding tracked V2 row. Grade A remains zero. V2 contains 45 B, 51 C, 24 D and two deterministic identities. The current ScrapType evidence grade was reduced pending proof of declared-before-inspection values and plant-specific code semantics. Identifiers and grouping metadata remain separate from candidate predictors.
- The DEPI originals used for auxiliary checks match their Checkpoint A hashes. A heat-key join of arc and temperature rows would yield 78,315 pairings for 3,214 shared keys. This grain check does not confer metering rights or units. UCI remains a facility-interval reference. The two DEPI publisher archives remain scenario, parameter or synthetic evidence.

## Decision by task

| Task | Intended measurement | Pre-event drivers and evidence | Review proposal and next research |
| --- | --- | --- | --- |
| EAF Waste | Reconciled heat-level net iron loss with opening/closing inventory and recoverability | Scrap/DRI composition, charge, prior heel, grade and recipe. Industrial slag evidence supports separate streams, without verified loss labels. | Resolve iron versus gross charge loss, contaminant inclusion and recoverable skulls. Audit matched charge, output, heel and residue assays. |
| EAF Energy | Active kWh for transformer and included extraction on the same heat | Frozen mix, mass, grade, setpoint and equipment. Published actual process data support plausible mechanisms and equipment dependence. | Audit meter circuits, event windows and frozen plan versions before requesting paired factory data. |
| Rebar Waste | Weighed crop/cobble/reject streams and dry/wet scale reconciliation per lot | Geometry, cut plan, grade, route and reheating conditions. Laboratory oxidation and analogous force studies provide mechanism evidence. | Separate streams and acceptance/return accounting. Confirm where reheating begins and avoid duplicate reject counts. |
| Rebar Energy | Lot-attributed drives, reheating electrical auxiliaries and water pump energy | Planned mass, grade, schedule, size and temperature/route when timestamped. Plate and strip studies support physical hypotheses. | Verify synchronized submetering, shared auxiliary allocation and pass-plan replay. |
| Scrap Waste | Component-level receipt outcome with explicit measurement/deduction basis | Entry Weight only if confirmed, supplier and declared grade, plus conditional mode/routing/history. ALCHIMIA provides conditional proxy evidence and stratified results. | Seek author clarification, then verify the receipt/mode grain, original weight event and label publication at a partner factory. |
| Scrap Energy | Included yard feeder energy for assigned active batches | Frozen equipment task, handled mass and lift/routing plan. Logistics crane work is analogous and factory energy observations are missing. | Map meter-to-asset attribution and record concurrent use before evaluating batch targets. |

The [detailed target assessment](IR_Six_Task_Target_and_Feature_Assessment.md) and [factory requirements workbook](../Matrices/IR_Preliminary_Factory_Training_Data_Requirements.xlsx) distinguish existing contract definitions and scientific proposals. The [source traceability table](../Provenance/IR_Literature_Evidence_Traceability.csv) locates published mechanisms and their limits. The [clarification draft](IR_ALCHIMIA_Author_Clarification_Request.md) is prepared for review.

## Evidence controls

The accepted Checkpoint A ZIP matches 1,329,117 bytes and its accepted SHA-256. All 37 manifest rows and the 38 loose archive members were checked byte-for-byte. The four original files were referenced by path and hash. The source remains pinned to `ed695e04336cbccdaef822e29a670ea9217214d1`. This checkpoint stops at scientific and engineering review. It did not fit models or estimate industrial predictive accuracy.

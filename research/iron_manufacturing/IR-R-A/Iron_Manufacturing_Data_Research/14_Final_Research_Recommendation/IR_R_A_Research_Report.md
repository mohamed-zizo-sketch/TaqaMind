# IR-R-A research report

## Decision

The strongest candidate is Scrap Yard Waste. ALCHIMIA Plants A and C have inspection-component outcomes, supplier and scrap-grade identifiers, weights and entry times. Both remain conditional because supplier datasets do not document how weight and deductions were produced. Plant C additionally mixes road and rail deliveries, and Plant B lacks entry timestamps. The other five tasks need event-level factory measurements with confirmed boundaries before meaningful compatibility claims.

## Evidence at this checkpoint

- Published sector branch matched local Git HEAD at `ed695e04336cbccdaef822e29a670ea9217214d1`, with parent `5455cc8fd8114aaea7057f63ea1bfc708d91667a`. The final patch SHA-256 matched `cecceffaebd2c472f524ed739d9fcdd8786d283dc0416a58d2948427100f7a93`. WP05 compatibility reference remains `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`. [Published commit](https://github.com/mohamed-zizo-sketch/TaqaMind/commit/ed695e04336cbccdaef822e29a670ea9217214d1)
- Six executed, in-memory contract definitions were extracted from the pinned source, with each target, input field and dependency supplied in the inventory. The feature workbook also catalogs evidence and limitations for all current predictors and selected proposed fields.
- Evidence counts are defined in the [dataset manifest](../07_Dataset_Manifests/IR_Dataset_Manifest.json). There are 16 verified dated publications or official research reports, 17 verified discovery records (including four article-based leads and a probable UCI repackaging), and one unresolved IEEE lead. Twelve distinct dataset leads had a public listing or mirror. Uninspected leads retain a separate evidence status. Search coverage and access gaps are recorded in the search history.
- Four original public dataset packages were downloaded in this checkpoint. Three additional DEPI datasets were inspected from existing material. The public downloads are the ALCHIMIA A/B/C CSV files and the original UCI ZIP. DEPI material includes an archived mirror with unresolved dataset rights and two publisher packages checked against their published checksums.
- There are zero directly compatible candidates, two conditional candidates and five inspected auxiliary candidates. The five auxiliary sources span Plant B, UCI, the seven-table EAF mirror and two DEPI scenario/parameter studies. Metadata-only sources are outside the candidate counts.

## Decisions by task

| Task | Status | Grounding | Action for independent review |
| --- | --- | --- | --- |
| EAF Waste | TARGET_CONFIRMATION_REQUIRED | Iron balance and slag evidence support the mechanism. Public material found here provides no reconciled target. | Agree on Fe balance, retained heel, skull credits and nonmetal contaminant treatment. Obtain paired heat records. |
| EAF Energy | DATA_COLLECTION_REQUIRED | Strong published evidence for furnace-specific electricity modelling, weak coverage of measured feeder boundaries and pre-event plans in accessible rows. | Request transformer and dedusting active kWh with the synchronized heat ledger and frozen recipes. |
| Rebar Waste | FEATURE_RESEARCH_REQUIRED | Oxidation studies and mill practice support individual waste mechanisms. No acquired lot dataset measures the aggregate. | Verify component weighing, scale moisture and recoverability before summing the label. |
| Rebar Energy | DATA_COLLECTION_REQUIRED | Commercial roll-force and plate-energy evidence supports candidate features. No downloaded rebar lot meter series. | Match driving and auxiliary feeders, cooling pumps and planned pass/temperature data to rebar lots. |
| Scrap Waste | CONDITIONALLY_SUPPORTED | A and C provide candidate outcome components at useful grain with unresolved semantics. | Obtain publisher clarification for entry weight and deductions. Validate on an independently documented factory pilot. |
| Scrap Energy | AUXILIARY_RESEARCH_ONLY | Crane-cycle evidence supports an engineering estimate. Public scrap receiving files carry no electricity measurements. | Check whether the same facility offers feeder-level batch attribution and frozen equipment plans. |

## Checkpoint boundary

IR-R-A is an initial scientific and data-availability audit. The evidence archive contains lightweight EDA, measurement gaps and follow-up decision gates. The legacy DEPI calibrated CSV and earlier model results have mixed measured, model-derived and assumed fields. They are contextual artifacts and do not support an industrial accuracy claim here. Direct use of its training or optimization scripts is outside the checkpoint. Production and Core tracked files were verified clean. Independent scientific and engineering review is the next gate.

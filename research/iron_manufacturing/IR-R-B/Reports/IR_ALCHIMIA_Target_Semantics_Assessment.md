# ALCHIMIA target and measurement semantics

Use **recorded component sum**, in kg, for the research quantity defined by the sum of the three source fields. This mapping remains an unconfirmed proxy for Scrap Waste `total_contaminant_kg`. Use a component-sum-to-reported-Weight ratio only where reported Weight is positive. Its denominator definition is unconfirmed, so it cannot be presented as a scrap waste rate.

| Claim | What the source establishes | Unresolved question and effect |
| --- | --- | --- |
| Weight | The three records report kg. | UNKNOWN whether gross vehicle mass, net payload, declared mass, measured incoming scrap, adjusted commercial mass or another quantity. No separate tare field or weight event time is present. Adjustment by deductions is UNKNOWN. |
| Soil | Recorded soil contaminant amount in kg. | Physical separation/weighing, visual/sampling estimate, conversion into kg or commercial deduction are UNKNOWN. |
| Water | Recorded water contaminant amount in kg. | Sampling, wet/dry basis, free water vs moisture, estimation and settlement convention are UNKNOWN. |
| Other | Recorded other contaminant amount in kg. | Constituents, overlap with soil/water and estimation basis are UNKNOWN. |
| Zeros | Numeric zero is present, including all-three-zero rows in each plant. | Physical absence, a rounding threshold, default, uninspected load and zero deduction remain possible. |
| Precision | Positive values display different degree of digit heaping and Plant B has fractional values. | Scale resolution, rounding rules and ETL precision are UNKNOWN. Numeric patterns do not identify the instrument. |
| ID and grain | Depositors describe the identifier as an arrived scrap load. | Exact grain per exported row is UNKNOWN. Multiple categories, weighing events, inspections or transactions remain possible in B. A/C uniqueness alone does not prove independent deliveries. |
| Timing | A/C give entry and exit, with a recorded difference. B gives an exit date. | Timestamp zone, event vs administrative clock, description of the weighing instant and actual availability of the final fields are UNKNOWN. |
| Supplier and grade | Coded fields exist in all three plants. | Supplier code namespace, grade dictionary, declared vs final codes and version timing require confirmation. |
| Routing and mode | Warehouse appears in A/B. Transport appears in B/C. | No transport inference for A. Timing of warehouse assignment and actual loading or commercial grain by mode are UNKNOWN. |

D2.1 documents qualitatively different scrap processing and inspection across project use cases. Printed page 13 describes manual post-unload inspection, arrival camera inspection and a yard trial using sensor-equipped unloading bays. Printed page 23 discusses coarse charge recipe/basket weights, a different quantity from reception Weight. These passages show why inspection protocol can differ without identifying any particular A/B/C code or quantification method. The D5.1 demonstration material provides application context. It does not resolve the exported field lineage, basis or update timing used by this study. [D2.1, scrap processing](https://alchimia-project.eu/wp-content/uploads/2024/03/ALCHIMIA_D2.1_v1.0.pdf#page=13) · [D5.1 demonstration](https://alchimia-project.eu/wp-content/uploads/2024/03/ALCHIMIA_D5.1-V2.0.pdf) · [Plant A](https://zenodo.org/records/17630721) · [Plant B](https://zenodo.org/records/17632122) · [Plant C](https://zenodo.org/records/17633305)

The proposed contract review should trace at least one annotated receipt from weigh ticket through inspection and finalization, reconcile the mass basis, record unknown and uninspected cases distinctly, and identify any amendments. Ask for separate raw and settled weights, independent component method flags and outcome availability time. Without those facts, keep the proxy conditional and avoid using same-delivery settlement records as predictors.

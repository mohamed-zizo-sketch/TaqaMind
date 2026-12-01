# ALCHIMIA grouping and duplicate assessment

Plant B has 15,029 rows and 13,788 distinct IDs. Its 1,241 excess rows belong to 1,241 repeated-ID groups containing 2,482 rows. There are 91 repeated groups with a single unique full row and 1,150 with varying rows. The full-file exact duplicate excess is 91. Report row and ID counts, while keeping the effective number of independent observations **UNKNOWN**. Identical copies could be accidental repeats or legitimate indistinguishable exports. Distinct repeated rows may represent material lines, weighing stages, inspection revisions or settlement splits. Constant supplier, mode and exit date support a common arrival hypothesis but cannot resolve line semantics.

| Mode | Source rows | Distinct IDs | Exact duplicate excess | Nonpositive Weight |
| --- | --- | --- | --- | --- |
| Boat | 494 | 494 | 0 | 0 |
| Truck | 14,535 | 13,294 | 91 | 168 |

No repeated group spans transport modes in the audited extract. Across repeated groups, the recorded Transport, ExitDate, Warehouse and Supplier stay constant. Variables with observed changes and their support are below. This statement concerns repeated-ID groups, rather than variation across the plant.

| field | groups_where_field_varies |
| --- | --- |
| Weight | 1,004 |
| Soil | 997 |
| ScrapType | 850 |
| Water | 103 |
| Other | 45 |

| Varying-field pattern | Repeated ID groups |
| --- | --- |
| ScrapType · Weight · Soil | 607 |
| Weight · Soil | 246 |
| ScrapType | 146 |
| none | 91 |
| ScrapType · Weight · Soil · Water | 55 |
| Weight · Soil · Water | 44 |
| ScrapType · Weight · Soil · Other | 34 |
| Weight · Soil · Other | 7 |
| ScrapType · Weight · Soil · Water · Other | 4 |
| ScrapType · Weight | 4 |
| Weight | 3 |

## Representative records

| Source ID | Rows | Exact duplicate excess | Varies | Stays constant | Mode | Min Weight | Max Weight | Min proxy | Max proxy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 25,241,837 | 2 | 1 | — | Transport · ExitDate · Warehouse · Supplier · ScrapType · Weight · Soil · Water · Other | Truck | 13,845.000 | 13,845.000 | 775.000 | 775.000 |
| 25,405,719 | 2 | 0 | ScrapType | Transport · ExitDate · Warehouse · Supplier · Weight · Soil · Water · Other | Truck | 13,605.000 | 13,605.000 | 575.000 | 575.000 |
| 25,405,812 | 2 | 0 | ScrapType · Weight · Soil · Water | Transport · ExitDate · Warehouse · Supplier · Other | Truck | 10,932.000 | 16,398.000 | 140.000 | 210.000 |

Source IDs are public, coded identifiers. The examples represent exact equality, grade-only variation and grade/weight/component variation. The underlying group file documents all counted fields. Do not aggregate distinct rows without a verified line identity and conservation rule. Keep a future operation's line/grain and edit provenance explicit. A and C have unique IDs as delivered but independence is still a scientific design question. B Boat, B Truck, C Rail car and C Truck remain separate contexts, with no explicit mode for A.

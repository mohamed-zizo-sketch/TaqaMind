# Scientific feature relationship assessment

## Reported Weight and recorded components

| Plant | Scope | Paired rows | Pearson | Spearman |
| --- | --- | --- | --- | --- |
| A | Mode unavailable | 16,369 | 0.073 | -0.008 |
| B | All reported modes | 15,029 | 0.718 | -0.069 |
| B | Boat | 494 | 0.733 | 0.535 |
| B | Truck | 14,535 | 0.169 | -0.011 |
| C | All reported modes | 9,399 | 0.468 | 0.364 |
| C | Rail car | 2,023 | -0.248 | -0.314 |
| C | Truck | 7,376 | 0.176 | 0.036 |

B's pooled Pearson is high despite a near-zero negative Spearman. In B trucks the Pearson is materially lower and in C trucks it falls to a similar magnitude. C's Rail car Pearson and Spearman are negative even though its overall estimates are positive. B Boat remains positively associated within mode, but has only 77 records with both positive Weight and positive component sum and a different mass range. Results mix zero prevalence, magnitude, lateral group composition and tail leverage. B Truck and C Truck have similar unadjusted Pearson but limited rank association, unknown mass semantics and different time periods. That is insufficient for transfer. A has no recorded mode. [Scatterplots by plant and transport](../Figures/Weight_by_Transport.png) · [Correlation and weight-stratum tables](../Results/Weight_Associations.csv)

Group-specific correlations are computed only when paired observations vary and at least three paired rows exist. Spearman uses average ranks for ties. The [group table](../Results/Group_Statistics.csv) provides support, zero share, median, interquartile range, P90, positive median and both correlations. Weight bands are fixed descriptive bands in kg, not engineering bounds. They expose range and mix differences at overlapping support. Very small or low-variation groups carry little inferential support. No supplier or grade codes were numerically ranked.

## Categorical, timing and measurement considerations

| Candidate | Expected mechanism and observed analysis | Cutoff and site limitation |
| --- | --- | --- |
| Supplier | Storage, sorting or commercial coding can shift recorded contaminant composition. Within-plant Supplier and Supplier × ScrapType group rows separate zero prevalence from positive magnitude. | Supplier may be known by entry but verified historical quality is unavailable. Different supplier mix, coding and inspections confound cross-site comparisons. |
| ScrapType | Material type and handling influence impurity burden. Compare types within supplier and supplier strata within type. | Verify initial declaration versus final regrade. Codes cannot be aligned across plants. |
| Transport | Different load size, handling and inspection policies affect both the weight range and component reporting. Observed transport stratification changes the association. | B and C share a Truck label only. Boat and Rail car stay distinct. Do not assume A mode. Verify timestamp and mode-specific observation grain. |
| Warehouse | Planned routing can encode material stream or inspection policy. A/B distributions and counts describe patterns; C has no Warehouse. | Final assignment may depend on inspection. A/B assignments need audited as-of versions. |
| Entry time | Seasonal/shift exposures may alter water and intake mix. A/C month/hour summaries describe the recorded clock; B month uses exit date solely for diagnostic coverage. | Site timezone and administrative vs event clock UNKNOWN. Do not interpret recorded hour as plant shift without confirmation. |
| Historical supplier quality | Prior material and process history is plausible context. No eligible historical feature is constructed because outcome availability times are absent. | Require prior event and first availability strictly before cutoff, newest already approved version, stable plant-local entities and no current/related delivery rows. |

A's recorded entry-month Pearson varies from 0.045 to 0.093. C's ranges from 0.400 to 0.505 on all modes. Those are descriptive, not stability estimates adjusted for mix. B has two November rows and 22 December rows, so the late months have limited support. B's period is 2022, C covers the first half of 2024 and A covers July through September 2024. Cross-plant differences cannot be separated from calendar, procurement and potential inspection differences here.

## Group support

| Plant | Group definition | Levels | Levels with n < 20 | Largest group n |
| --- | --- | --- | --- | --- |
| A | Month | 3 | 0 | 6,636 |
| A | RecordedEntryHour | 17 | 2 | 2,085 |
| A | ScrapType | 11 | 0 | 6,270 |
| A | Supplier | 37 | 8 | 7,453 |
| A | Supplier × ScrapType | 135 | 73 | 3,296 |
| A | Warehouse | 59 | 16 | 2,095 |
| A | WeightBand | 6 | 2 | 10,823 |
| B | Month | 12 | 1 | 1,823 |
| B | ScrapType | 12 | 0 | 5,215 |
| B | Supplier | 296 | 194 | 2,011 |
| B | Supplier × ScrapType | 859 | 713 | 1,624 |
| B | Transport | 2 | 0 | 14,535 |
| B | Transport × Month | 22 | 2 | 1,757 |
| B | Transport × ScrapType | 19 | 2 | 5,083 |
| B | Transport × WeightBand | 11 | 3 | 10,342 |
| B | Warehouse | 13 | 2 | 5,436 |
| B | WeightBand | 9 | 1 | 10,343 |
| C | Month | 6 | 0 | 1,760 |
| C | RecordedEntryHour | 24 | 1 | 960 |
| C | ScrapType | 15 | 5 | 2,876 |
| C | Supplier | 130 | 49 | 549 |
| C | Supplier × ScrapType | 430 | 301 | 234 |
| C | Transport | 2 | 0 | 7,376 |
| C | Transport × Month | 12 | 0 | 1,349 |
| C | Transport × ScrapType | 25 | 9 | 2,219 |
| C | Transport × WeightBand | 8 | 2 | 4,957 |
| C | WeightBand | 6 | 1 | 4,967 |

The n < 20 column is an evidence-reading flag, not an exclusion or universal adequacy requirement. Future analyses should use clearly defined groups, receipt grain, temporal availability and verified measurement methods. Conditional profiles are exploratory associations and do not establish interventions, model ranking or predictive validity.

## Comparisons within common support

The selected descriptive window (15,000, 35,000] kg is used to compare overlapping reported Weight without treating the band as a validity rule. Truck associations in B and C become negative inside the band. Boats have only one record in the window and rail shows a much smaller, composition-sensitive subset. Site, time and label semantics remain unresolved.

| plant | scope | eligible_from_n | n | zero_pct | median_proxy_kg | pearson | spearman |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | Reported mode unavailable | 16,369 | 15,322 | 23.561 | 400.000 | -0.024 | -0.117 |
| B | Boat | 494 | 1 | 100.000 | 0.000 | — | — |
| B | Truck | 14,535 | 12,715 | 5.222 | 600.000 | -0.144 | -0.254 |
| C | Rail car | 2,023 | 75 | 8.000 | 650.000 | 0.516 | 0.513 |
| C | Truck | 7,376 | 6,593 | 1.395 | 300.000 | -0.123 | -0.166 |

## Within-group association

Subtract the corresponding plant-mode-grade or plant-mode-supplier means separately from positive-weight observations, then correlate the residual quantities within that mode. Groups with one observation provide no within-level deviations and are omitted. This is not simultaneous adjustment for grade and supplier or a fitted model. The high boat correlation persists after either centering, while the C rail sign varies by the grouping choice. These are descriptive changes under different conditioning rules.

| plant | scope | condition | n_inside_groups_with_repeats | levels | within_centered_pearson |
| --- | --- | --- | --- | --- | --- |
| A | Reported mode unavailable | ScrapType | 16,369 | 11 | 0.079 |
| A | Reported mode unavailable | Supplier | 16,368 | 37 | 0.018 |
| B | Boat | ScrapType | 494 | 7 | 0.746 |
| B | Boat | Supplier | 494 | 25 | 0.749 |
| B | Truck | ScrapType | 14,367 | 11 | 0.194 |
| B | Truck | Supplier | 14,329 | 270 | 0.184 |
| C | Rail car | ScrapType | 2,023 | 11 | 0.160 |
| C | Rail car | Supplier | 2,023 | 20 | -0.146 |
| C | Truck | ScrapType | 7,373 | 14 | 0.372 |
| C | Truck | Supplier | 7,370 | 124 | 0.142 |

## Supplier variation within the largest recorded grade

The table compares the three suppliers with the most rows in each plant's largest grade. Supplier contrasts remain after holding the recorded grade constant, but weight, mode, repeated IDs and processes can still differ. C's ST17 has a median of 300 kg for SP350 and 850 kg for SP379. These codes and medians apply to each local data extract only.

| plant | grade | supplier | grade_rows | n | unique_ids | zero_pct | median_proxy_kg | p90_proxy_kg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A | ST02 | SP02 | 6,270 | 3,296 | 3,296 | 4.035 | 950.000 | 2,000.000 |
| A | ST02 | SP10 | 6,270 | 491 | 491 | 8.758 | 1,200.000 | 1,600.000 |
| A | ST02 | SP08 | 6,270 | 479 | 479 | 3.549 | 900.000 | 1,400.000 |
| B | ST02 | SP63 | 5,215 | 844 | 811 | 0.355 | 1,350.000 | 1,850.000 |
| B | ST02 | SP104 | 5,215 | 563 | 503 | 1.066 | 1,200.000 | 1,800.000 |
| B | ST02 | SP74 | 5,215 | 422 | 395 | 0.711 | 1,400.000 | 2,000.000 |
| C | ST17 | SP335 | 2,876 | 184 | 184 | 1.087 | 400.000 | 467.000 |
| C | ST17 | SP350 | 2,876 | 123 | 123 | 0.000 | 300.000 | 450.000 |
| C | ST17 | SP379 | 2,876 | 115 | 115 | 0.000 | 850.000 | 1,200.000 |

# ALCHIMIA deep descriptive analysis

The verified A/B/C CSVs contain 40,797 records. The plants were profiled independently. All original rows remain in the primary summaries. Recorded component sum is a research proxy. The ratio is component sum divided by positive reported Weight, whose mass basis is unverified. Unit and measurement limitations for the source fields are in the target semantics report.

## Coverage and quality

| Plant | Rows | Distinct IDs | Suppliers | Grades | Exact duplicates | Repeat excess | Nonpositive Weight | Zero proxy | Zero % | First source timestamp | Last source timestamp |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A | 16,369 | 16,369 | 37 | 11 | 0 | 0 | 0 | 4,309 | 26.324 | 2024-07-01 06:03:18 | 2024-09-30 20:02:33 |
| B | 15,029 | 13,788 | 296 | 12 | 91 | 1,241 | 168 | 1,318 | 8.770 | 2022-01-03 00:00:00 | 2022-12-14 00:00:00 |
| C | 9,399 | 9,399 | 130 | 15 | 0 | 0 | 0 | 167 | 1.777 | 2024-01-02 07:58:43 | 2024-06-29 13:36:57 |

A and C use the recorded entry timestamp. B uses exit dates for lifecycle description only. All date values parsed without errors in the selected source fields. Field-level missingness and cardinalities are in [Quality.csv](../Results/Quality.csv). Transport is absent in A, Warehouse is absent in C and EntryDate is absent in B. Absence of a field is different from missing cells within a provided field. No negative components or component sums exceeding observed Weight were found in the source values. This is a numeric screen, with no inference about weighing validity.

## Target and feature distributions

| Plant | Field | Eligible n | Zeros | Min | Median | P90 | P99 | Max | Positive median |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A | Weight | 16,369 | 0 | 140.000 | 24,280.000 | 25,900.000 | 27,160.000 | 62,400.000 | 24,280.000 |
| A | Soil | 16,369 | 4,382 | 0.000 | 350.000 | 1,400.000 | 4,000.000 | 23,771.000 | 600.000 |
| A | Water | 16,369 | 15,618 | 0.000 | 0.000 | 0.000 | 500.000 | 2,500.000 | 250.000 |
| A | Other | 16,369 | 15,689 | 0.000 | 0.000 | 0.000 | 1,000.000 | 1,000.000 | 500.000 |
| A | Recorded_component_sum_kg | 16,369 | 4,309 | 0.000 | 400.000 | 1,500.000 | 5,000.000 | 23,771.000 | 600.000 |
| A | Component_sum_over_positive_reported_Weight_pct | 16,369 | 4,309 | 0.000 | 1.577 | 6.552 | 23.007 | 93.957 | 2.721 |
| B | Weight | 15,029 | 168 | 0.000 | 27,010.000 | 28,680.000 | 735,759.000 | 5,307,500.000 | 27,040.000 |
| B | Soil | 15,029 | 1,359 | 0.000 | 500.000 | 1,650.000 | 3,144.400 | 450,915.166 | 520.000 |
| B | Water | 15,029 | 13,993 | 0.000 | 0.000 | 0.000 | 400.000 | 1,650.000 | 250.000 |
| B | Other | 15,029 | 14,457 | 0.000 | 0.000 | 0.000 | 957.000 | 2,904.000 | 500.000 |
| B | Recorded_component_sum_kg | 15,029 | 1,318 | 0.000 | 500.000 | 1,700.000 | 4,199.360 | 450,915.166 | 600.000 |
| B | Component_sum_over_positive_reported_Weight_pct | 14,861 | 1,150 | 0.000 | 2.114 | 6.632 | 16.535 | 68.836 | 2.203 |
| C | Weight | 9,399 | 0 | 60.000 | 24,080.000 | 50,800.000 | 57,650.000 | 63,450.000 | 24,080.000 |
| C | Soil | 9,399 | 183 | 0.000 | 300.000 | 800.000 | 1,700.000 | 4,000.000 | 300.000 |
| C | Water | 9,399 | 9,398 | 0.000 | 0.000 | 0.000 | 0.000 | 19.000 | 19.000 |
| C | Other | 9,399 | 7,695 | 0.000 | 0.000 | 200.000 | 650.000 | 3,900.000 | 250.000 |
| C | Recorded_component_sum_kg | 9,399 | 167 | 0.000 | 300.000 | 950.000 | 2,200.000 | 5,500.000 | 350.000 |
| C | Component_sum_over_positive_reported_Weight_pct | 9,399 | 167 | 0.000 | 1.285 | 3.566 | 5.831 | 25.000 | 1.304 |

The recorded proxy and numerical component fields are kg. The ratio rows are percentages over positive reported Weight only. See the reusable [distribution table](../Results/Distributions.csv) for the complete quantiles and mode scope. The [joint pattern table](../Results/Component_Patterns.csv) uses three bit positions ordered Soil, Water, Other. The all-zero group is 000, and a 1 records a strictly positive component. Positive tails and repeated zeros may reflect inspection, rounding, mode or actual material. [Component boxplots](../Figures/Components_Boxplots.png)

| Plant | Mode | Rows | Zero proxy % | Median Weight kg | Median proxy kg | Median positive proxy kg | Pearson | Spearman |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B | Boat | 494 | 84.413 | 528,904.000 | 0.000 | 74,557.020 | 0.733 | 0.535 |
| B | Truck | 14,535 | 6.199 | 26,940.000 | 500.000 | 600.000 | 0.169 | -0.011 |
| C | Truck | 7,376 | 2.034 | 23,520.000 | 250.000 | 250.000 | 0.176 | 0.036 |
| C | Rail car | 2,023 | 0.840 | 50,300.000 | 750.000 | 750.000 | -0.248 | -0.314 |

## Digit preference

| Plant | Field | Positive n | Positive integer n | Positive multiples of 10 % |
| --- | --- | --- | --- | --- |
| A | Weight | 16,369 | 16,369 | 99.976 |
| A | Soil | 11,987 | 11,987 | 99.750 |
| A | Water | 751 | 751 | 100.000 |
| A | Other | 680 | 680 | 100.000 |
| A | Recorded_component_sum_kg | 12,060 | 12,060 | 99.751 |
| B | Weight | 14,861 | 14,746 | 84.806 |
| B | Soil | 13,670 | 13,592 | 96.664 |
| B | Water | 1,036 | 1,036 | 94.595 |
| B | Other | 572 | 562 | 72.552 |
| B | Recorded_component_sum_kg | 13,711 | 13,623 | 95.442 |
| C | Weight | 9,399 | 9,399 | 100.000 |
| C | Soil | 9,216 | 9,216 | 100.000 |
| C | Water | 1 | 1 | 0.000 |
| C | Other | 1,704 | 1,704 | 100.000 |
| C | Recorded_component_sum_kg | 9,232 | 9,232 | 99.989 |

The [digit diagnostics](../Results/Digit_Preference.csv) additionally count terminal digits and multiples of 5 and 100 on the stated domains. Heaping can arise from device precision, inspection estimates, quantity steps or reporting transformation. It cannot identify the instrument or the nondetection rule.

## Sensitivity and exclusions

| Plant | Sensitivity scenario | Source n | Affected rows | Kept n | Median proxy kg | P90 kg | Pearson | Spearman |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A | All source rows | 16,369 | 0 | 16,369 | 400.000 | 1,500.000 | 0.073 | -0.008 |
| A | Weight > 0 | 16,369 | 0 | 16,369 | 400.000 | 1,500.000 | 0.073 | -0.008 |
| A | Drop later exact full-row copies | 16,369 | 0 | 16,369 | 400.000 | 1,500.000 | 0.073 | -0.008 |
| A | Weight > 0 and drop later exact copies | 16,369 | 0 | 16,369 | 400.000 | 1,500.000 | 0.073 | -0.008 |
| A | Only IDs appearing once | 16,369 | 0 | 16,369 | 400.000 | 1,500.000 | 0.073 | -0.008 |
| A | Proxy > 0 | 16,369 | 4,309 | 12,060 | 600.000 | 1,600.000 | -0.012 | -0.169 |
| B | All source rows | 15,029 | 0 | 15,029 | 500.000 | 1,700.000 | 0.718 | -0.069 |
| B | Weight > 0 | 15,029 | 168 | 14,861 | 500.000 | 1,700.000 | 0.718 | -0.102 |
| B | Drop later exact full-row copies | 15,029 | 91 | 14,938 | 500.000 | 1,700.000 | 0.718 | -0.069 |
| B | Weight > 0 and drop later exact copies | 15,029 | 259 | 14,770 | 500.000 | 1,700.000 | 0.718 | -0.102 |
| B | Only IDs appearing once | 15,029 | 2,482 | 12,547 | 600.000 | 1,780.000 | 0.718 | -0.301 |
| B | Proxy > 0 | 15,029 | 1,318 | 13,711 | 600.000 | 1,750.000 | 0.792 | 0.015 |
| C | All source rows | 9,399 | 0 | 9,399 | 300.000 | 950.000 | 0.468 | 0.364 |
| C | Weight > 0 | 9,399 | 0 | 9,399 | 300.000 | 950.000 | 0.468 | 0.364 |
| C | Drop later exact full-row copies | 9,399 | 0 | 9,399 | 300.000 | 950.000 | 0.468 | 0.364 |
| C | Weight > 0 and drop later exact copies | 9,399 | 0 | 9,399 | 300.000 | 950.000 | 0.468 | 0.364 |
| C | Only IDs appearing once | 9,399 | 0 | 9,399 | 300.000 | 950.000 | 0.468 | 0.364 |
| C | Proxy > 0 | 9,399 | 167 | 9,232 | 350.000 | 950.000 | 0.466 | 0.363 |

The Weight > 0 rule defines the valid arithmetic denominator only. Drop-later-exact-copy and unique-ID-only results test sensitivity to uncertain source behaviors and are not recommended cleaning. The positive-proxy screen changes the estimand to observed positive records. A source repeat may be legitimate. Extreme values remain in the primary analysis and are inspected in their mode context. No numerical ceiling was imposed. [Sensitivity definitions and counts](../Results/Sensitivity.csv)

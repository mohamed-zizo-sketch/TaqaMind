# Initial exploratory data analysis

EDA used original publisher bytes for ALCHIMIA and UCI. It also profiled the seven existing DEPI mirror tables and selected tables inside two verified DEPI publisher archives. Each source and plant was assessed separately. No data were cleaned in place, joined across plants or used for model fitting. The [field-level diagnostics](IR_Data_Quality_Metrics.csv) include type, missingness, distinct values, bounds, quartiles, zero/negative/infinite counts, timestamp parsing and Tukey flags. Extremes are review signals that depend on process and transport groups.

## ALCHIMIA receiving data

| Source | Rows | Columns | Repeated ID rows above distinct count | Exact duplicate rows | Zero component sum | Nonpositive Weight |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Plant A | 16,369 | 11 | 0 | 0 | 4,309 | 0 |
| Plant B | 15,029 | 10 | 1,241 | 91 | 1,318 | 168 |
| Plant C | 9,399 | 11 | 0 | 0 | 167 | 0 |

All three component fields were observed on every row. The initial screen found zero negative component rows and zero cases with the component sum greater than source Weight. This does not confirm how the components or weight were measured. Plant A entry spans 1 July to 30 September 2024. Plant C spans 2 January to 29 June 2024. No parsed exit preceded entry for either. Plant B records an exit date from 3 January to 14 December 2022 and lacks an entry field. B contains 14,535 truck records and 494 boat records. C contains 7,376 truck and 2,023 rail-car records. B includes weights up to 5,307,500 kg across mixed transport modes. Do not interpret a large multimodal weight by a truck-only bound or deduplicate its repeated IDs without understanding the shipment grain.

The component sum is an exploratory derived label. A reported zero can reflect true absence, an inspection convention or a default. Differences between plants can arise from mode, purchasing and reporting practice. Any later exploratory comparison should stratify by plant and transport and exclude observations unavailable at the original forecast cutoff. Supplier pseudonyms cannot be joined across plants. [Publisher data A](https://zenodo.org/records/17630721) · [Publisher data B](https://zenodo.org/records/17632122) · [Publisher data C](https://zenodo.org/records/17633305)

![Loads with zero recorded contaminant components](ALCHIMIA_Recorded_Zero_Contaminants.svg)

## UCI facility electricity

The CSV contains 35,040 rows and 11 columns. There were no duplicate rows or timestamps. All 35,039 adjacent sorted intervals were 15 minutes over calendar year 2018. The reported `Usage_kWh` median is 4.57 kWh per interval. The minimum is zero and the maximum is 157.18 kWh. There is no key to allocate facility load across a heat, rolling lot or scrap handling batch. Calendar fields may be known ahead. Current-interval reactive load, power factor, emissions and load type require source-timing and derivation audits before any forecasting use. [UCI source](https://archive.ics.uci.edu/dataset/851/steel+industry+energy+consumption)

## DEPI archive reuse

- The seven mirrored files share a heat key. There are 3,241 distinct keys across the union and 3,022 in the intersection. Arc and temperature tables have 14,876 and 15,907 rows respectively, so a direct row-level join will multiply observations. Arc times showed no end-before-start case. One reactive value is approximately −715.505 in undocumented units. Treat it as a flag for unit, instrument or sign clarification. Power values cannot establish active meter kWh without correct units, interval coverage, transformer/extraction scope and an authoritative measurement method. The mirror is accessible with unresolved original data rights. [Public mirror](https://github.com/shradha289/steel-temperature-prediction)
- The blending archive matches the publisher checksum. The inspected inputs contain seven material parameter rows, three product scenarios, nine chemistry reference samples and a 12-entry source registry. Duplicate package paths mirror some tables. These are source/parameter records and computational assumptions, with chemistry at sample grain. They supply no joined industrial heat-level metallic loss label. [Blending archive](https://zenodo.org/records/22162000)
- The flexibility archive matches the publisher checksum. Its inspected parameter provenance table has 42 entries. The 24-row reference schedule and 96-interval reference profile are synthetic/model outputs. They are useful to understand the model's operating assumptions and have no measured factory target role. [Flexibility archive](https://zenodo.org/records/21447633)

Detailed [file profiles](profile_results.json) and [DEPI package inspection](depi_archive_audit.json) record aggregate structures. Raw files from the DEPI project were inspected in place and remain outside the evidence ZIP.

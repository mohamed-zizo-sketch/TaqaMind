# 02 — Dataset Qualification Findings & Preserved Limitations

Full machine-readable register: [TX_R_F_Final_Dataset_Qualification_and_Limitations_Register.csv](tables/TX_R_F_Final_Dataset_Qualification_and_Limitations_Register.csv). All archived evidence SHA-256 digests are preserved in [TX_R_F_Historical_Archive_Identity_Register.csv](tables/TX_R_F_Historical_Archive_Identity_Register.csv).

## Weaving Public Proxies (`DS-TX-001` & `DS-TX-002`, `CC BY 4.0`)

- **`DS-TX-001` (`Weaving_Rejection_Dataset.csv`, 22,502 rows):** `61.45%` exact duplicate multiplicity (`8,674` distinct rows); unconfirmed target unit (`yd` vs `pieces`, `D-TX-05`); four denominator-dependent ratio definitions; month-only timestamps; candidate group dependence without authoritative beam IDs. **Status:** `DESCRIPTIVE_RESEARCH_ONLY_NOT_TRAINING_QUALIFIED`.
- **`DS-TX-002` (`Weaving_Dataset_2.csv`, 22,010 rows):** `0` exact numeric matches against `DS-TX-001`, with strong approximate numerical overlap at rounded precisions. Earlier review analyses reported differing four-decimal match counts depending on normalization details (`20,369` matching secondary rows / `92.54%` with `4,657` shared unique signatures in the independent raw-data check vs `92.38%` in an earlier normalization variant); this exact normalization discrepancy remains documented and unresolved.
- **Preserved Prohibitions:** Do **not** pool `DS-TX-001` and `DS-TX-002`; do **not** treat approximate numerical overlap as proof of the original transformation pipeline; do **not** auto-deduplicate identical observed rows.

## Knitting Public Proxy (`DS-TX-003`, `CC BY 4.0`)

- **Source Files:** `raw_data_production_reports_20222.xlsx` and `knitting_dataset.csv` (`12,569` rows).
- **Target & Corruption Forensics:** `4,448` missing targets + `1` invalid nonnumeric target (`0` infinite); `298` positive waste events across `188` clustered Lots; `5,150` OpenXML date-corrupted `Yarn Count` cells (`5,149` `REQUIRES_SOURCE_OWNER_CONFIRMATION` + `1` `AMBIGUOUS`; epoch `1899-12-30`; styles `12: 2405`, `14: 2372`, `4: 199`, `6: 174`) preserved untouched + `33` missing raw yarn counts; missing prospective `planned_qty_kg` (`Shift Total` is retrospective leakage).
- **Bounded Physical Reconstruction (`E-R02` / `F-R03`):** Executed via [bounded_physical_verification.py](reproducibility/bounded_physical_verification.py) using declared tolerance-based numerical matching (`rtol = 2e-2`, `atol = 0.1` tex / `0.05` TF — not bit-for-bit equality):
  - **`1,484` unambiguous full-string single-ply `Ne/1` + single-feeder stitch rows:** `1,484 / 1,484` matched author `yarn_count_tex_1` and `mm`-convention `tightness_factor`; `0 / 1,484` matched TaqaMind's `cm` convention ($10\times$ larger).
  - **`29` complex multi-component rows with leading `Ne/1` prefix + single-feeder stitch** (`30/1,70/D`: 16, `34/1,70/D`: 9, `24/1,30/1`: 1, `32/1,75D/72F`: 1, `30/1,28/1`: 1, `30/1,26/1`: 1): retained **only** for first-component verification (`29 / 29` `tex` and `mm`-TF matches; `0 / 29` `cm`-TF matches) and explicitly **not** treated as verification of complete yarn composition.
- **Unresolved Row-Alignment Limitation:** Ten `Lot` representation mismatches persist between raw XLSX and author CSV (comma-separated multi-lot / leading-zero formatting differences). Row-order alignment does **not** establish complete raw-to-processed row identity.
- **Preserved Prohibitions:** Do **not** recover the `5,150` corrupted yarn counts; do **not** replace `4,448` missing targets with zero; do **not** substitute `Shift Total` for `planned_qty_kg`.

## Textile Electrical Energy (Weaving & Knitting)

- *No suitable independent real measured run-level Textile electrical energy dataset has been located within the documented research scope.*

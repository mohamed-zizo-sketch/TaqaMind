# Food & Beverage Dataset License, Provenance, and Attribution Register

All public datasets inspected during `FB-R-A` and `FB-R-B` were evaluated for redistribution rights, attribution requirements, and confidentiality before publication. **Zero confidential factory data, credentials, or private personal information are included in this repository.**

## 1. Acquired Public Datasets (Included Inside `08_archives/FOOD_BEVERAGE_Research_Checkpoint_A.zip`)
| Dataset ID | Title / Scope | Source / DOI | Verified License | Attribution Requirement | PII / Confidentiality Check |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DS-01` | Beverage Bottling Production (`production_raw.xlsx`) | `10.5281/zenodo.18146866` | `CC-BY-4.0` | Credit original Zenodo authors & DOI | No PII; synthetic/anonymized batch records |
| `DS-02` | Vegetable Juice Processing Trials (`vaculiq_processing_trials`) | `10.5281/zenodo.18164174` | `CC-BY-4.0` | Credit original Zenodo authors & DOI | No PII; pilot processing trials |
| `DS-03` | Bakery Line Scheduling BK20 (`Babor_Hitzmann_2022_BK20.xlsx`) | `10.17632/7x5t3rxx5f.1` | `CC-BY-4.0` (Mendeley) | Credit Babor & Hitzmann (2022) & DOI | Anonymized IDs (`Employee 1`..`N`), no PII |
| `DS-04` | Jordan Bakery Oven Operations (`Bakery_Data.xlsx`) | `10.17632/fpbsk3rn6k.1` | `CC-BY-4.0` (Mendeley) | Credit original Mendeley authors & DOI | No PII; equipment/process measurements |
| `DS-05` | Dairy Spray Drying (`Final_Moisture_Content.xlsx`, `Residual_Thermal_Rate.xlsx`, `Yield_Model.xlsx`) | `10.17632/hjc3v9ytwj.3` | `CC-BY-4.0` (Mendeley) | Credit original Mendeley authors & DOI | No PII; experimental drying runs |
| `DS-06` | Norwegian Dairy Electric Boiler & SEC (`01_DATA_*`, `03_DATA_*`) | `10.5281/zenodo.22877098` | `CC-BY-4.0` | Credit original Zenodo authors & DOI | No PII; facility boiler telemetry |
| `DS-07` | FikElectricity Reference (`README.md` only) | `10.17605/OSF.IO/K3G8N` | `CC-BY-4.0` | Credit OSF authors & DOI | Metadata/README only |

To avoid unnecessary repository duplication, extracted raw files from `06_Datasets_Raw/` are not duplicated loose in Git; they remain preserved byte-for-byte inside `08_archives/FOOD_BEVERAGE_Research_Checkpoint_A.zip`.

## 2. Catalog-Only Non-Acquired Datasets (Excluded from Repository)
The following datasets were cataloged for scientific comparison only (`acquired=No`) and **are not redistributed** in Git or in any archive:
- `DS-08`, `DS-09` (`kaggle.com`, `Community` license) — Excluded: not acquired; Kaggle community terms vary and redistribution permission was not established.
- `DS-10` (`archive.ics.uci.edu`, `CC-BY-4.0`) — Catalog-only reference.
- `DS-11` (`10.5281/zenodo.14188732`, `Open/Zenodo`), `DS-12` (`10.5281/zenodo.17414346`, `CC-BY-4.0`), `DS-13` (`10.5281/zenodo.8403247`, `CC-BY-4.0`) — Catalog-only references.

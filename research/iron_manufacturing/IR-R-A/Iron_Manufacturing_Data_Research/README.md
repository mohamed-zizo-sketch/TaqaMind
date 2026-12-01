# Iron Manufacturing Research Checkpoint A

Start with [the checkpoint report](14_Final_Research_Recommendation/IR_R_A_Research_Report.md). All evidence belongs to IR-R-A, the scientific foundation and data availability audit.

| Item | Location |
| --- | --- |
| Six pinned contracts, source conditions and units | [Contract inventory](01_Contract_Inventory/IR_Contract_Feature_Inventory.md) |
| Process flows, targets and measurement gates | [Process and target assessment](02_Process_Scientific_Research/IR_Initial_Process_and_Target_Assessment.md) |
| Current and proposed feature evidence | [Feature workbook](03_Feature_Evidence/IR_Initial_Scientific_Feature_Evidence_Matrix.xlsx) |
| Search and publications | [Search history](04_Search_Evidence/IR_Search_History.csv) and [literature register](05_Literature/IR_Literature_References.csv) |
| Source, licensing, counts and checksums | [Catalog](07_Dataset_Manifests/IR_Dataset_Catalog.csv) and [dataset manifest](07_Dataset_Manifests/IR_Dataset_Manifest.json) |
| Initial data profiles and chart | [EDA summary](08_EDA/IR_Initial_EDA_Summary.md) |
| Candidate, task and field mapping | [Compatibility workbook](09_Compatibility_Assessment/IR_Initial_Compatibility_Matrix.xlsx) |
| File sizes and SHA-256 digests | [Evidence manifest](IR_R_A_Evidence_Manifest.md) |

## Reproducibility

Run from the extracted archive folder. Use Python with pandas for the local descriptive analysis. The raw directory contains original publisher downloads. The separate DEPI project was read in place. The DEPI-dependent steps below require read access to its original data folder.

```powershell
python Reproducibility/profile_datasets.py 06_Datasets_Raw 08_EDA --depi-raw 'D:/abdallah_1/Cursor/DEPI Project/data/raw'
python Reproducibility/scrap_diagnostics.py 06_Datasets_Raw 08_EDA
python Reproducibility/audit_depi_archives.py 'D:/abdallah_1/Cursor/DEPI Project/data/raw' Reproducibility 08_EDA/depi_archive_audit.json
python Reproducibility/assemble_evidence.py
```

To regenerate the contract snapshot, use the project's configured Python environment against the clean pinned checkout. This instantiates the default definitions in memory. It does not train models or write into the checkout.

```powershell
& 'D:/TaqaMind/.venv/Scripts/python.exe' Reproducibility/extract_contracts.py 'D:/tm_wt_iron_wp10' 01_Contract_Inventory/contract_snapshot.json
```

The workbook inputs JSON and feature rows CSV contain the tables underlying the delivered workbooks. Both workbooks are static audit records. Publication verification used a read-only GitHub `ls-remote` of the sector branch. Source data verification used publisher MD5 values where provided and locally computed SHA-256.

## Provenance and license

Original ALCHIMIA and UCI data included in this archive are distributed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The attached source CSVs and source ZIP are unmodified. Derived descriptions, tables and figures are checkpoint analysis. Full attribution and source URLs are in the [raw data notice](06_Datasets_Raw/ATTRIBUTION.md). DEPI raw bytes are outside the packet. The manifest still records the checksums of the exact files examined.

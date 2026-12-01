# Iron Manufacturing Research Checkpoint D

Start with [the research report](Reports/IR_R_D_Research_Report.md) and [measurement protocols](Reports/IR_Measurement_Protocols.md). Use the [collection templates](Matrices/IR_Industrial_Data_Collection_Templates.xlsx), [minimal schemas](Matrices/IR_Six_Task_Minimal_Training_Schemas.xlsx) and [exit criteria](Matrices/IR_Collection_Mode_Exit_Criteria.xlsx) for scoping. The templates have 18 blank task/stage sheets plus two blank supporting sheets for provenance and detail. Placeholder rows are on a separate sheet and must stay out of data intake. The other tabs are field references, instructions and guidance.

The workspace is designed to sit next to `IR-R-A`, `IR-R-B` and `IR-R-C`. Unpack here to preserve relative paths. Keep the accepted archives plus their original loose evidence trees. No need to duplicate prior notebooks or data. The archive [manifest](IR_R_D_Evidence_Manifest.md) has exact byte counts and hashes.

## Reproduce and validate

Use Python 3.12. Install the notebook dependencies in [requirements-notebooks.txt](Scripts/requirements-notebooks.txt) in an approved environment. Core data assembly uses the Python standard library.

```text
python Scripts/verify_prior.py
python Scripts/build_acquisition_spec.py
python Scripts/run_notebooks.py
python Scripts/package_checkpoint.py
```

The notebook runner starts a fresh local kernel for each of the two notebooks. You can also use **Restart Kernel & Run All** in `Notebooks/` with the assembled reference files present. The notebooks read prior source schemas and scientific evidence and produce no factory observations.

Regenerate the Excel workbooks with the Codex-bundled `@oai/artifact-tool`. Run `Scripts/build_workbooks.mjs` with the research root and a writable preview folder as arguments. Before release, independently check all header keys and leave every factory entry row blank. The shipped Excel files were checked after export. The collection workbook separates readings and event summaries from field-level timing/provenance and repeating details. Editable category codes should follow plant-specific qualified dictionaries; no universal categories are enforced.

## Outreach materials

The `Outreach/` folder contains drafts to review. The public contact registry and targeted acquisition leads specify official sources, verification status and known limitations. Published materials, possible interest and an available communication channel do not grant access to plant records.

# Unified Iron Manufacturing Research README

## Start here

This workspace covers only the accepted Iron Manufacturing scientific workstream and the final consolidation. [Final research report](Reports/IR_R_F_Final_Research_Report.md) summarizes all decisions. [Scientific task specifications](Reports/IR_Final_Six_Task_Scientific_Specifications.md), [Core recommendations](Reports/IR_Core_Integration_Recommendations.md) and the [readiness matrix](Matrices/IR_Final_Scientific_Readiness_Matrix.xlsx) support independent review.

| Checkpoint | Scope | Accepted local relative folder |
| --- | --- | --- |
| A | Discovery, contract inventory, frozen original public files and initial EDA | `../IR-R-A` |
| B | Deep EDA, semantics and evidence revision | `../IR-R-B` |
| C | Methodology, engineering scenarios and prospective evaluation | `../IR-R-C` |
| D | Acquisition requirements, blank templates and outreach drafts | `../IR-R-D` |
| E | Deferred conditional fitting study | No artifact or experiment |
| F | Consolidation and engineering/scientific recommendations | Current folder |

## Reproduce from accepted archives

Use the companion archive index to verify archive SHA-256 and bytes. Work on an entirely separate reproduction copy to preserve the accepted artifacts. Keep all five folders as siblings. Save the A ZIP immediately under `IR-R-A` and unpack its members into `IR-R-A/Iron_Manufacturing_Data_Research`. For B, C, D and F place each ZIP directly inside its checkpoint folder and extract members into that same folder. Do not overwrite the accepted archives or original notebooks. Original DEPI inputs remain separately controlled; missing optional access prevents repeating in-place external audits but the accepted disclosure-safe summaries remain available.

Use Python 3.12 for the F scripts. From `IR-R-F` run:

```text
python Scripts/verify_accepted.py
python Scripts/assemble_reviews.py
python Scripts/package_checkpoint.py
```

The first command validates every A–D evidenced member and records the 12 prior notebook hashes. The second builds six workbook input sets and the machine-readable crosswalk and readiness tables. To re-export Excel, install the authorized Codex `@oai/artifact-tool` runtime and run `Scripts/build_workbooks.mjs` with the IR-R-F path and a writable preview directory. The package script verifies the pinned production reference and clean tracked state in the same checkout. The delivered Excel files were independently checked after export.

For prior analyses, consult the [notebook index](Reports/IR_Research_Notebook_Index.md) and the respective phase README. Notebook execution requires the phase's relative inputs and specified dependencies. No prior notebook was re-executed during F. The acceptance receipts and [source map](Provenance/Evidence_Source_Map.md) locate every source and limitation. The [F evidence manifest](IR_R_F_Evidence_Manifest.md) records exact size and SHA-256 for each packaged artifact. The detached archive digest covers the manifest too.

IR-R-E remains deferred. No production or published branch changes, new measurements, fitted models, outreach or optimization implementation are part of F. Await independent review after the final checkpoint.

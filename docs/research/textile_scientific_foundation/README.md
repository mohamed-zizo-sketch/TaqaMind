# TaqaMind Textile Manufacturing Scientific Foundation (`TX-R-A` .. `TX-R-F`)

- **Publication Branch:** `research/textile/scientific-foundation-tx-r`
- **Approved Engineering Parent:** `91192e51b450a9b76b3343b297e6029806dec1b1` (`feature/textile/sector-readiness-wp10`, tree `a8b823333440b102e6ba1430bf794de1c399780a`)
- **Publication Scope:** Curated Textile Manufacturing scientific research foundation, factory acquisition specification, and portable research reproducibility utilities for Weaving Waste V1, Knitting Waste V1, Weaving Energy V2, and Knitting Energy V2. Zero production source or scientific contract modifications.

## Included Publication Contents

### Scientific Documentation
1. [01_scientific_contracts_and_unit_conventions.md](01_scientific_contracts_and_unit_conventions.md) — Immutable contract fingerprints, ISO 1144 yarn density, knitting tightness factor (`cm` vs `mm`), numerical comparison tolerances, and energy/waste boundaries.
2. [02_dataset_qualification_and_limitations.md](02_dataset_qualification_and_limitations.md) — Forensic qualification of `DS-TX-001`, `DS-TX-002`, `DS-TX-003` (`CC BY 4.0`) and Energy public-data search, preserving all unresolved alignment and cross-dataset normalization limitations.
3. [03_four_task_modelability_and_unresolved_decisions.md](03_four_task_modelability_and_unresolved_decisions.md) — Final four-task readiness dispositions (`SCIENTIFIC_MODELABILITY_DEFERRED` / `COLLECTION_MODE_ONLY`) and open owner decisions `D-TX-01`..`D-TX-05`.
4. [04_factory_acquisition_and_conditional_methodology.md](04_factory_acquisition_and_conditional_methodology.md) — Research-stage factory acquisition specification, 22-field contract gap disclosure, structural-vs-authoritative qualification boundary, and conditional Shared Core modeling/evaluation protocol.
5. [05_central_engineering_handover.md](05_central_engineering_handover.md) — Actionable handover distinguishing confirmed scientific requirements from provisional `DB-R` and `BE-R` recommendations.

### Machine-Readable Registers (`tables/`)
- [TX_R_F_Final_Four_Task_Modelability_Matrix.csv](tables/TX_R_F_Final_Four_Task_Modelability_Matrix.csv)
- [TX_R_F_Final_Dataset_Qualification_and_Limitations_Register.csv](tables/TX_R_F_Final_Dataset_Qualification_and_Limitations_Register.csv)
- [TX_R_F_Semantically_Qualified_Field_Dictionary.csv](tables/TX_R_F_Semantically_Qualified_Field_Dictionary.csv)
- [TX_R_F_Contract_Fields_Not_In_Templates.csv](tables/TX_R_F_Contract_Fields_Not_In_Templates.csv)
- [TX_R_F_Historical_Archive_Identity_Register.csv](tables/TX_R_F_Historical_Archive_Identity_Register.csv)

### Factory Collection Templates & Owner Confirmation Forms
- Templates (`templates/`): [TPL_01](templates/TPL_01_Shared_Factory_and_Machine_Reference.csv), [TPL_02](templates/TPL_02_Weaving_Waste_V1_Collection.csv), [TPL_03](templates/TPL_03_Knitting_Waste_V1_Collection.csv), [TPL_04](templates/TPL_04_Weaving_Energy_V2_Measurement.csv), [TPL_05](templates/TPL_05_Knitting_Energy_V2_Measurement.csv), [TPL_06](templates/TPL_06_Data_Correction_and_Provenance_Log.csv)
- Confirmation Forms (`forms/`): [FORM_01_TargetConfirmation.md](forms/FORM_01_TargetConfirmation.md), [FORM_02_MeasurementBoundary.md](forms/FORM_02_MeasurementBoundary.md)

### Portable Reproducibility Utilities (`reproducibility/`)
- [research_config.py](reproducibility/research_config.py)
- [research_template_validator.py](reproducibility/research_template_validator.py)
- [test_research_template_validator.py](reproducibility/test_research_template_validator.py)
- [bounded_physical_verification.py](reproducibility/bounded_physical_verification.py)
- [verify_publication_csv_consistency.py](reproducibility/verify_publication_csv_consistency.py)

## Reproducibility & Authorized External Data Reacquisition

Large raw publisher datasets (`CC BY 4.0`) and historical checkpoint evidence ZIP archives (cataloged by SHA-256 in [TX_R_F_Historical_Archive_Identity_Register.csv](tables/TX_R_F_Historical_Archive_Identity_Register.csv)) are intentionally excluded from Git publication.

To execute the included research utilities locally:

```bash
# 1. Run research-only template validator regression suite
PYTHONPATH=docs/research/textile_scientific_foundation/reproducibility \
  pytest docs/research/textile_scientific_foundation/reproducibility/test_research_template_validator.py -v

# 2. Verify CSV schema & documentation reference consistency
PYTHONPATH=docs/research/textile_scientific_foundation/reproducibility \
  python docs/research/textile_scientific_foundation/reproducibility/verify_publication_csv_consistency.py

# 3. Execute bounded Knitting physical verification against authorized CC BY 4.0 raw files
# Place raw_data_production_reports_20222.xlsx and knitting_dataset.csv under <RAW_ROOT>/DS-TX-003/
TAQAMIND_RAW_DATA_ROOT=<RAW_ROOT> \
PYTHONPATH=docs/research/textile_scientific_foundation/reproducibility \
  python docs/research/textile_scientific_foundation/reproducibility/bounded_physical_verification.py
```

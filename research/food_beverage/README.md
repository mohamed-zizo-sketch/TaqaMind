# TaqaMind — Food & Beverage Scientific Research Foundation

> **Authoritative Status**: All six Food & Beverage batch-level modeling tasks (`bakery_waste_v1`, `dairy_waste_v1`, `beverage_waste_v1`, `bakery_energy_v2`, `dairy_energy_v2`, `beverage_energy_v2`) remain **`COLLECTION_MODE_ONLY`**. Checkpoint `FB-R-E` is **formally deferred** because no qualified direct factory-measured training dataset has been established. No supervised model training is authorized, and no production code or Shared Core files were modified.

## Directory Structure (`research/food_beverage/`)
1. `01_scientific_foundation/` — Authoritative scientific foundation report (`FB_Final_Scientific_Foundation_Report.md`), final publication gate report (`FB_Final_Publication_Gate_Report.md`), updated research limitations (`FB_Updated_Research_Limitations_and_Validation_Spec.md`), literature & search registers, and formal `FB-R-E` deferral decision.
2. `02_datasets_and_provenance/` — Dataset catalog, manifest, license & attribution register (`FB_Dataset_License_and_Attribution_Register.md`), compatibility matrix, and six-task readiness assessment.
3. `03_eda_and_feature_evidence/` — Executed exploratory notebooks (`checkpoint_a_*` through `checkpoint_f_*`), figures, deep EDA reports, cutoff/leakage matrix, and final scientific feature evidence matrix.
4. `04_methodology/` — Physical foundations (Waste V1, Energy V2, Historical Rate), small-data & hybrid/transfer learning methodology, and collection-mode exit criteria.
5. `05_collection_specifications/` — Authoritative 62-field industrial dictionary, minimal & extended collection schemas, empty CSV templates & Excel factory collection workbooks (`collection_package/`), target confirmation forms, measurement/identity/revision protocols, data governance/confidentiality, and factory acquisition planning.
6. `06_handoff_and_ba_or/` — Engineering handoff (`FB_Final_WP10_WP11_WP12_Handoff.csv`) and scientific foundations for Business Analytics and Operations Research (for future authorized phases only).
7. `07_verification_and_gate/` — Final corrected research verification scripts (`validate_publication_gate.py`, `extract_contracts_publication_gate.py`, `reproduce_gate_defects.py`, `package_publication_gate.py`) and actual verification logs/CSVs (`76` checks: `30` structural, `44` behavioral, `2` meta-verification, `0` failures).
8. `08_archives/` — Byte-for-byte preserved standalone checkpoint archives (`A`, `B`, `C`, `D`, `F`, `Final_Assurance`, `Final_Publication_Gate`) and the unified archive index (`FB_Unified_Archive_Index.md`).

## Authoritative vs. Historical Artifacts
- **Authoritative**: `01_scientific_foundation/FB_Final_Scientific_Foundation_Report.md`, `01_scientific_foundation/FB_Final_Publication_Gate_Report.md`, `01_scientific_foundation/FB_Updated_Research_Limitations_and_Validation_Spec.md`, `05_collection_specifications/` (Checkpoint F package + dictionary), and `07_verification_and_gate/` (Final Publication Gate scripts & logs).
- **Historical / Superseded**: Earlier checkpoint archives in `08_archives/` (`A`, `B`, `C`, `D`, `F`, `Final_Assurance`) are preserved byte-for-byte for full traceability; superseded validation scripts and draft matrices inside earlier archives must not be used in place of `07_verification_and_gate/`.

## Explicit Research Limitations
- `validate_publication_gate.py` is a **bounded research demonstration**, not a replacement for TaqaMind Shared Core, production ingestion, metering, or training authorization engines.
- `QUALIFIED_REFERENCE_RECORD` refers strictly to bounded research reference validation of a single record and **does not** establish production training eligibility.
- Single-record `correction_reason` checks do not constitute full multi-record revision-chain verification.
- `link_and_verify_energy_topology` performs pairwise authoritative interval overlap checks, boundary-to-meter register matching, and single-batch parent-child meter double-counting checks only.

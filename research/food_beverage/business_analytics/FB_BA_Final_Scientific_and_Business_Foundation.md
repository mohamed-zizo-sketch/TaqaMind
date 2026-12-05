# Food & Beverage Business Analytics — Final Scientific and Business Foundation (`FB-BA-F`)

## 1. Executive Answers to the Final Research Questions

1. **Supported Business Questions:** TaqaMind Food & Beverage Business Analytics supports **61 KPI families** and **110 scalar metrics** across Bakery, Dairy, Beverage, and cross-domain operations (Energy, Production/OEE, Maintenance, CIP/Changeover, Quality/Food Safety, Procurement, Inventory, Finance, Prediction Monitoring, and Data Readiness).
2. **Metric-to-Question Traceability:** Every business question maps deterministically to its KPI family, scalar metric, formal mathematical formula, symbol-level disposition (`CANONICAL_FIELD`, `DERIVED_QUANTITY`, `EXTERNAL_INPUT`, `UNRESOLVED_PREREQ`), analytical method, verification cases, and presentation specification in [FB_BA_Final_110_Metric_Traceability_Matrix.xlsx](./data/FB_BA_Final_110_Metric_Traceability_Matrix.xlsx).
3. **Mathematical Authority:** Defined in `fb_ba_math_reference_c.py` (Checkpoint C), hardened in `fb_ba_analytics_e.py` (Checkpoint E), and finalized in `fb_ba_analytics_f.py` (Checkpoint F) with overflow-safe scaled summation, finite-output enforcement, strict numeric validation, zero-denominator `UNDEFINED` semantics, and exact `Decimal` financial arithmetic.
4. **Source Data & Qualification Authority:** Conceptual schema of **25 entities** and **51 canonical fields** (Checkpoint D) paired with `FB_BA_Final_Math_Symbol_Binding_Matrix_F.csv` (**212** symbol bindings: `60` `CANONICAL_FIELD`, `28` `DERIVED_QUANTITY`, `21` `EXTERNAL_INPUT`, `103` `UNRESOLVED_PREREQ`) and explicit factory/lab/QA/accounting owner-decision gates.
5. **Scientific Boundaries & Limitations:** All six Food ML tasks remain `COLLECTION_MODE_ONLY`. No production-qualified industrial KPI or validated factory predictive accuracy is claimed. Public datasets support descriptive proxies only; observational associations never imply causal intervention effects.

## 2. Unified Research Authority Index (`A` through `F`)

| Checkpoint | Authoritative Artifact(s) | Status | Supersession / Scope |
|---|---|---|---|
| **A / A1** | `FOOD_BEVERAGE_BA_Checkpoint_A_Evidence.zip` (`59029` B), `A1` (`84169` B) | Historical Foundation | Industrial process assessment, business questions, 11 user roles, initial capability audit |
| **B / B1** | `FOOD_BEVERAGE_BA_Checkpoint_B_Evidence.zip` (`76854` B), `B1` (`67991` B) | Historical Math Baseline | 61 KPI families, 110 scalar metrics (`FB_BA_Formal_Scalar_Metric_Catalog_B1.xlsx`), scalar verification |
| **C** | `FOOD_BEVERAGE_BA_Checkpoint_C_Evidence.zip` (`126732` B) | Active Math Reference Base | `fb_ba_math_reference_c.py` (scoped sums, ratio-of-sums, equal-event/weighted stats, financial decimal) |
| **D** | `FOOD_BEVERAGE_BA_Checkpoint_D_Evidence.zip` (`84959` B) | Active Conceptual Model Base | `FB_BA_Business_Entity_Catalog_D.xlsx` (25 entities), `FB_BA_Industrial_Field_Dictionary_D.xlsx` (51 fields), `fb_ba_schema_qualification_d.py` |
| **E** | `FOOD_BEVERAGE_BA_Checkpoint_E_Evidence.zip` (`777160` B) | Active Prototype & Persona Base | `FB_BA_User_Persona_and_Decision_Matrix.xlsx` (11 roles), `FB_BA_110_Metric_Presentation_Catalog.xlsx`, 6 static HTML pages + 12 screenshots |
| **F** | `Food_Beverage_Business_Analytics_F/` | **Current Authoritative Consolidation** | Closes `FB-BA-E-F01..F04`; authoritative `fb_ba_analytics_f.py`, `fb_ba_presentation_f.py`, `FB_BA_Final_Math_Symbol_Binding_Matrix_F.csv`, 110-metric traceability, convergence & handoff |

## 3. Domain & Cross-Domain Scientific Specifications

- **Bakery:** Preserves strict distinction between intended oven moisture loss (`baked_kg`, `x_b`, `dough_kg`, `x_d` -> `FLD-011/012/009/010`) and avoidable waste; separates `trim_kg` (`UNRES-BAK-TRIM-KG`), `reject_kg` (`UNRES-BAK-REJECT-KG`), and `recov_dough_kg` (`UNRES-BAK-RECOV-DOUGH-KG`); distinguishes `first_pass_qty` (`FLD-049`) from `DRV-QUALIFIED-GOOD-OUTPUT` pending rework-eligibility approval (`UNRES-OWN-DEC-01`).
- **Dairy:** Preserves component-specific material boundaries (wet-mass yield, dry-solids/fat/protein recovery, intended whey/water removal vs avoidable transfer loss, filling loss, spoilage, and CIP entrained solids) without assuming intended by-products are waste.
- **Beverage:** Keeps liquid volume (`prepared_volume_l`, `actual_fill_i_l`, `nominal_fill_i_l`) strictly separate from packaging mass (`packaging_scrap_kg`); requires approved density evidence where mass-volume conversion is relevant; never invents legal metrology tolerances.
- **Cross-Domain (Production, OEE, Energy, CIP, Quality, Finance, MLOps):** Preserves approved scientific boundaries; never creates food-safety control authority or recommends reducing mandatory CIP/sanitation; keeps `mass_or_vol` fields (`FLD-022/023/042/047/049/051`) observation-unit scoped so `kg` and `L` are never summed together.

## 4. Final Analytical Methods Catalog (13 Methods) & Result Contract

- **13 Consolidated Methods:** Scoped Sum, Scoped Ratio-of-Sums, Equal-Event Mean/SD, Weighted Mean/SD, Batch Weight Variability (`MTH-05`), Interval Power & Load Factor (`MTH-06`), Operating-State Energy Decomposition (`MTH-07`), Mass/Volume Balance Reconciliation (`MTH-08`), Product-Mix Normalization (`fb_ba_analytics_f.py`), Prediction Error Monitoring (`MTH-09`), Exact Decimal Financial Arithmetic (`MTH-10`), Population Completeness & Coverage (`MTH-11`), and Scenario/What-If Sensitivity (`is_what_if`).
- **Analytical Result & Presentation Contract (`fb_ba_presentation_f.py`):** Enforces `metric_id`, `definition_version`, finite `value`, `unit`, `quantity_kind`, `result_status` (`VALID`, `PARTIAL`, `UNAVAILABLE`, `UNDEFINED`, `INVALID`, `NOT_APPLICABLE`, `PENDING`), `value_origin` (`MEASURED_ACTUAL`, `RECORDED_PROXY`, `PREDICTED`, `ESTIMATED`, `PLANNED`, `SYNTHETIC`, `WHAT_IF`, `RECOGNIZED_FINANCIAL`), `coverage_policy` vs `coverage_kind` (distinguishing caller coverage label from independently qualified population evidence), timezone-aware `as_of_ts`, strict numeric input validation (rejecting `bool` and raw `str`), and exact `Decimal` formatting (rejecting nonzero underflow `< 1e-12`).

## 5. Factory Data Acquisition & Owner Decisions

Collection templates remain empty (`COLLECTION_MODE_ONLY`) and distinguish Minimum Viable Collection, Extended Research Collection, Conditional Process-Specific Measurements, and External Reference Parameters, governed by the 6 unresolved owner decisions in [FB_BA_Final_Unresolved_Owner_Decision_Register.xlsx](./data/FB_BA_Final_Unresolved_Owner_Decision_Register.xlsx).

## 6. Implemented Research Presenter vs. Future Production Result Contract

- **Implemented in `reference/fb_ba_presentation_final.py` (`RenderedCard`):** `metric_id`, `label`, `status` (`DisplayStatus`), `display_text`, `unit`, `value_origin`, `coverage_badge`, `as_of_ts`, `reason_code`.
- **Proposed for Future Production Contract Only (Not Yet Implemented in Research Presenter):** `definition_version`, `numerator`, `denominator`, `expected_support`, `observed_support`, `reporting_period`, `source_authority`, `source_lineage`, `scientific_limitations`.

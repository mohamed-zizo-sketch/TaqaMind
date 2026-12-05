# TaqaMind — Textile Manufacturing Business Analytics Research Foundation (`TX-BA-A` .. `TX-BA-F`)

- **Approved Publication Parent:** `d28ffb64975c8e71c9e7d5885f8831c0562e8183` (`research/textile/scientific-foundation-tx-r`, tree `3a7dc08a0c4cd5cb6c0f27bbcd08181dbb857b87` — directly extends the accepted Textile Scientific Research publication without modifying central WP10 engineering)
- **Approved Dedicated Publication Branch:** `research/textile/business-analytics-tx-ba`
- **Approved Repository Directory:** `docs/research/textile_business_analytics/`
- **Scope:** Curated, maintainable Textile Business Analytics scientific, economic, mathematical, financial-parameter, presentation-gate, and cross-workstream handover foundation (`23` curated files, including bounded residual closures `TX-BA-F-R01`..`TX-BA-F-R04`). Zero production Shared BA, database, backend, or contract code changes.

## Included Publication Contents

### Consolidated Research Specifications
1. [01_mathematical_metric_specifications_and_entity_model.md](01_mathematical_metric_specifications_and_entity_model.md) — `28` formal metrics (`23` industrial KPIs + `5` descriptive proxies), `61` complete symbol bindings, `42` field definitions (`N:1` `ProductionObservation` + `PublicProxyRecord`), and explicit formula vs executable verification traceability (`14/28` executed representative metrics).
2. [02_economic_cost_and_material_valuation_model.md](02_economic_cost_and_material_valuation_model.md) — Material valuation, waste/recovery/rework/downgrade accounting (`1,840 CUR` vs qualified `2,190 CUR`), and 6-class savings/comparison controls.
3. [03_electricity_tariff_and_shared_utility_allocation.md](03_electricity_tariff_and_shared_utility_allocation.md) — Configurable electricity tariff billing (`other_charges`, TOU, tiered, demand non-avoidability & contractual minimums) and conserved shared-utility allocation (`1e-9` tolerance, `+0.0` residual, duplicate-consumer guard).
4. [04_presentation_gate_and_scientific_limitations.md](04_presentation_gate_and_scientific_limitations.md) — Positive-allowlist presentation gate (strict metadata type validation, partial financial coverage preservation, genuine zero vs zero-substitution boundary) and preserved `TX-R` scientific readiness limitations.
5. [05_shared_ba_and_db_backend_handover.md](05_shared_ba_and_db_backend_handover.md) — Shared BA Core handover (reconciled with Iron BA `072bc1d3` & Food BA `edfdc3ac`) and `DB-R` (Khaled) / `BE-R` (Mohamed Mansour) coordination.

### Machine-Readable Registers (`tables/`) & Financial Acquisition Templates (`templates/`)
- [TX_BA_DEF_Final_Metric_Catalog.csv](tables/TX_BA_DEF_Final_Metric_Catalog.csv), [TX_BA_DEF_Complete_Metric_Symbol_Binding_Register.csv](tables/TX_BA_DEF_Complete_Metric_Symbol_Binding_Register.csv), [TX_BA_DEF_Field_Level_Semantics_and_Entity_Register.csv](tables/TX_BA_DEF_Field_Level_Semantics_and_Entity_Register.csv), [TX_BA_DEF_Mathematical_Specification_Assurance_Register.csv](tables/TX_BA_DEF_Mathematical_Specification_Assurance_Register.csv), [TX_BA_DEF_Executable_Metric_Coverage_Traceability.csv](tables/TX_BA_DEF_Executable_Metric_Coverage_Traceability.csv)
- [TX_BA_DEF_Financial_Parameter_Template_Dictionary.csv](tables/TX_BA_DEF_Financial_Parameter_Template_Dictionary.csv), [TX_BA_DEF_Scientific_and_Economic_Limitations_Register.csv](tables/TX_BA_DEF_Scientific_and_Economic_Limitations_Register.csv), [TX_BA_DEF_Cross_Sector_Reuse_Matrix.csv](tables/TX_BA_DEF_Cross_Sector_Reuse_Matrix.csv), [TX_BA_DEF_DB_and_Backend_Coordination_Register.csv](tables/TX_BA_DEF_DB_and_Backend_Coordination_Register.csv), [TX_BA_DEF_Corrected_Accepted_Source_Identity_Register.csv](tables/TX_BA_DEF_Corrected_Accepted_Source_Identity_Register.csv), [TX_BA_DEF_Historical_Archive_Identity_Register.csv](tables/TX_BA_DEF_Historical_Archive_Identity_Register.csv)
- Financial Acquisition Templates (`templates/`): [FIN_TPL_01](templates/FIN_TPL_01_Material_and_Recovery_Valuation.csv), [FIN_TPL_02](templates/FIN_TPL_02_Rework_Disposal_and_Downgrade_Rates.csv), [FIN_TPL_03](templates/FIN_TPL_03_Electricity_Tariff_and_Shared_Utility_Allocation.csv), [FIN_TPL_04](templates/FIN_TPL_04_Financial_Scenario_Assumptions.csv)

### Portable Research-Only Reference Utilities (`reproducibility/`)
- [tx_ba_reference_harness.py](reproducibility/tx_ba_reference_harness.py) & [test_tx_ba_reference_harness.py](reproducibility/test_tx_ba_reference_harness.py)

## Portable Reproducibility Instructions

```bash
# 1. Execute focused regression tests (research-only reference harness)
PYTHONPATH=docs/research/textile_business_analytics/reproducibility \
  pytest -p no:cacheprovider docs/research/textile_business_analytics/reproducibility/test_tx_ba_reference_harness.py -v

# 2. Execute synthetic scenario verification & 4-task walkthroughs (normal and Python -O)
PYTHONPATH=docs/research/textile_business_analytics/reproducibility \
  python docs/research/textile_business_analytics/reproducibility/tx_ba_reference_harness.py
PYTHONPATH=docs/research/textile_business_analytics/reproducibility \
  python -O docs/research/textile_business_analytics/reproducibility/tx_ba_reference_harness.py
```

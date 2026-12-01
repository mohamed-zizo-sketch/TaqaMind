# Research notebook index

All twelve prior notebooks are preserved byte-for-byte. Their saved outputs and counts were inspected during F. None was re-executed or altered.

Open from the actual sibling checkpoint's `Notebooks/` folder. Use that checkpoint's README and **Restart Kernel & Run All** only in a reproducibility copy. Retain the relative paths to the preceding archive folders. For B use Python 3.12, pandas, NumPy and Pillow for scripts/figures, plus IPython/Jupyter (nbformat, nbclient, ipykernel). C and D notebooks use Python 3.12 standard library and the same Jupyter tooling. C/D requirements pin notebook dependencies. Detailed input locations below refer to the preceding accepted folders.

## 01 Scrap Waste Data Quality and Distributions

**Checkpoint and entry.** B. [Original notebook](../../IR-R-B/Notebooks/01_Scrap_Waste_Data_Quality_and_Distributions.ipynb) has 3 executed code cells and 10 saved outputs.

**Scientific purpose and input.** A original ALCHIMIA A/B/C and B quality/profile tables and boxplots.

**Reproduce.** Python 3.12, pandas, NumPy and Jupyter/IPython; Pillow for B figure regeneration. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Plant-by-plant counts, component quantiles and different zero recording rates.

**Limit.** Source Weight and zero/inspection semantics remain unknown.

## 02 Scrap Waste Relationships and Leakage

**Checkpoint and entry.** B. [Original notebook](../../IR-R-B/Notebooks/02_Scrap_Waste_Relationships_and_Leakage.ipynb) has 3 executed code cells and 7 saved outputs.

**Scientific purpose and input.** A original ALCHIMIA CSVs and B groups, figures, duplicate and common-window summaries.

**Reproduce.** Python 3.12, pandas, NumPy and Jupyter/IPython; Pillow for B figure regeneration. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Mode-sensitive correlation and strong differences across plants and weight support.

**Limit.** No causality, site transfer or validated receipt grain.

## 03 EAF Auxiliary Grain and Energy Boundaries

**Checkpoint and entry.** B. [Original notebook](../../IR-R-B/Notebooks/03_EAF_Auxiliary_Grain_and_Energy_Boundaries.ipynb) has 2 executed code cells and 4 saved outputs.

**Scientific purpose and input.** B Results/DEPI_and_UCI_Auxiliary.json, produced from accepted A and external DEPI evidence in place.

**Reproduce.** Python 3.12, pandas, NumPy and Jupyter/IPython; Pillow for B figure regeneration. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** 78,315 potential arc/temperature pairings for 3,214 shared keys. Meter boundary is unresolved.

**Limit.** No verified raw source scope, no measured derived kWh, no materialized many-to-many join.

## 04 Rebar Auxiliary Facility Energy and Target Gaps

**Checkpoint and entry.** B. [Original notebook](../../IR-R-B/Notebooks/04_Rebar_Auxiliary_Facility_Energy_and_Target_Gaps.ipynb) has 2 executed code cells and 4 saved outputs.

**Scientific purpose and input.** A original UCI facility ZIP and verified A archive.

**Reproduce.** Python 3.12, pandas, NumPy and Jupyter/IPython; Pillow for B figure regeneration. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** 35,040 15-minute facility intervals cannot resolve lot-attributed energy.

**Limit.** No rebar lot labels or permissible same-boundary proxy.

## 05 Scrap Yard Energy Feeder Coverage

**Checkpoint and entry.** B. [Original notebook](../../IR-R-B/Notebooks/05_Scrap_Yard_Energy_Feeder_Coverage.ipynb) has 2 executed code cells and 3 saved outputs.

**Scientific purpose and input.** A ALCHIMIA original schemas and accepted A verification.

**Reproduce.** Python 3.12, pandas, NumPy and Jupyter/IPython; Pillow for B figure regeneration. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Receiving-record fields do not provide active processing-lot meter energy.

**Limit.** No yard electricity outcome or aligned dispatch records.

## 06 Historical Rate Feasibility

**Checkpoint and entry.** C. [Original notebook](../../IR-R-C/Notebooks/06_Historical_Rate_Feasibility.ipynb) has 3 executed code cells and 3 saved outputs.

**Scientific purpose and input.** A pinned contract snapshot and B common truck weight-window table.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Six denominator definitions and strict exposure/ratio-scope requirements.

**Limit.** No scientifically confirmed ALCHIMIA waste rate or estimated accuracy.

## 07 EAF Physical Modeling Assessment

**Checkpoint and entry.** C. [Original notebook](../../IR-R-C/Notebooks/07_EAF_Physical_Modeling_Assessment.ipynb) has 2 executed code cells and 2 saved outputs.

**Scientific purpose and input.** C methodology.py scenario definitions and accepted A/B baseline verification.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Fe mass and thermal-to-active engineering sensitivity demonstrate units and boundaries.

**Limit.** Explicit illustrative examples. No site performance observed.

## 08 Rebar Physical Modeling Assessment

**Checkpoint and entry.** C. [Original notebook](../../IR-R-C/Notebooks/08_Rebar_Physical_Modeling_Assessment.ipynb) has 2 executed code cells and 2 saved outputs.

**Scientific purpose and input.** C methodology.py illustrative geometry/drive work and accepted A/B baselines.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Planned crop component and positive work can be calculated under assumptions.

**Limit.** No measured loss/yield, torque/reheat or pump energy evidence.

## 09 Scrap Yard Physical Modeling Assessment

**Checkpoint and entry.** C. [Original notebook](../../IR-R-C/Notebooks/09_Scrap_Yard_Physical_Modeling_Assessment.ipynb) has 2 executed code cells and 2 saved outputs.

**Scientific purpose and input.** C methodology.py gravitational work and named duty-envelope scenarios.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Minimum lift work and nameplate are different engineering quantities from active-meter electricity.

**Limit.** Scrap Waste physical outcome and exposure unresolved. Energy examples hypothetical.

## 10 Data Scarcity and Sensitivity Analysis

**Checkpoint and entry.** C. [Original notebook](../../IR-R-C/Notebooks/10_Data_Scarcity_and_Sensitivity_Analysis.ipynb) has 2 executed code cells and 2 saved outputs.

**Scientific purpose and input.** C method source and Scripts/workbook_inputs.json task classification.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Nineteen deterministic checks and task-scope evidence scarcity.

**Limit.** No inferred uncertainty distribution, accuracy, or fit.

## 11 Measurement Coverage and Acquisition Gaps

**Checkpoint and entry.** D. [Original notebook](../../IR-R-D/Notebooks/11_Measurement_Coverage_and_Acquisition_Gaps.ipynb) has 3 executed code cells and 4 saved outputs.

**Scientific purpose and input.** B plant profile and D acquisition lead register plus accepted A/B/C verification.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** Public schema presence and absence reveal unresolved measurement gaps. No acquired physical labels.

**Limit.** Coverage is lexical, and author-request leads do not establish usable data.

## 12 Training Schema and Feature Availability

**Checkpoint and entry.** D. [Original notebook](../../IR-R-D/Notebooks/12_Training_Schema_and_Feature_Availability.ipynb) has 3 executed code cells and 4 saved outputs.

**Scientific purpose and input.** D Field_Dictionary.csv and workbook_inputs.json plus accepted A/B/C verification.

**Reproduce.** Python 3.12 and Jupyter/IPython. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.

**Finding.** 199 specifications, distinct intended stages, and 20 blank collection sheets.

**Limit.** Specifications are not observed data or eligibility.

F adds no notebook. Exact counts and source reconciliation are generated from deterministic joins and archive verification rather than a repeated EDA narrative.

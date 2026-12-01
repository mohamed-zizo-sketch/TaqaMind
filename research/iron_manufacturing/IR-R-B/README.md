# Iron Manufacturing Research Checkpoint B

Begin with [the scientific research report](Reports/IR_R_B_Scientific_Research_Report.md). The [evidence manifest](IR_R_B_Evidence_Manifest.md) lists the packaged files. The archive uses the same parent directory as `IR-R-A` and references its verified original bytes. Extract the package into `IR-R-B` next to `IR-R-A` for relative paths to work.

## Reproduce the tables, figures and notebooks

Use Python 3.12 with pandas, NumPy, Pillow, nbformat, nbclient and ipykernel. Optional external DEPI data are read only. Use the accepted A artifact tree and original archive, with the audited relative paths in [the preservation receipt](Provenance/IR_R_A_Preservation.json).

```powershell
python Scripts/alchimia_analysis.py
python Scripts/conditional_profiles.py
python Scripts/make_figures.py
python Scripts/audit_auxiliary.py --depi-raw "<DEPI data/raw folder>"
python Scripts/append_conditional_report.py
python Scripts/build_matrices.py
python Scripts/run_notebooks.py
```

The auxiliary audit can run without the DEPI path and still profile the UCI original and read the accepted A receipts. In that mode it skips the new many-to-many key-count check. The delivered auxiliary outputs were computed with the original DEPI path accessible.

Use **Restart Kernel & Run All** from a notebook in `Notebooks/` with the prepared `Results/`, figures and adjacent IR-R-A folder. The executable notebook runner builds the five notebooks and executes each in a fresh Jupyter kernel. The delivered notebooks include outputs. No synthetic observation was substituted for missing data.

The three Excel matrices are static audit tables. Their structured authoring inputs are in `Scripts/workbook_inputs.json`. `Scripts/build_workbooks.mjs` uses the Codex bundled artifact tool when available. The research evidence archive excludes temporary renderings, dependencies and duplicated A originals.

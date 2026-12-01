# Iron Manufacturing Research Checkpoint C

Start with [the research report](Reports/IR_R_C_Research_Report.md). The [evidence manifest](IR_R_C_Evidence_Manifest.md) lists packaged files and SHA-256 digests. The research folder belongs next to the accepted `IR-R-A` and `IR-R-B` folders. Keep both accepted archives and their loose evidence available there. The archive references the prior stages by hash instead of duplicating their data or notebooks.

## Reproduce

Use Python 3.12 and the dependencies in [requirements-notebooks.txt](Scripts/requirements-notebooks.txt). The calculations themselves use the Python standard library. The notebooks use local Jupyter kernels without supervised fittings. From the extracted IR-R-C folder run:

```text
python Scripts/methodology.py
python Scripts/run_notebooks.py
python Scripts/package_checkpoint.py
```

Alternatively open a notebook from `Notebooks/` and use **Restart Kernel & Run All**. New notebooks independently verify accepted A and B bytes and reference only relative paths. The CSV scenarios show fixed choices, swept parameters, analytical formulas and units. They are deliberately labeled illustrative. Model-family design is prospective.

The optional Excel reproduction uses `Scripts/build_workbooks.mjs` and `Scripts/workbook_inputs.json`. Run with Node and the Codex-bundled `@oai/artifact-tool`, passing the IR-R-C folder root and a writable preview directory as arguments. The published Excel files were separately checked after export. The [source register](Provenance/IR_Methodology_Source_References.csv) lists exact research and source-code locators.

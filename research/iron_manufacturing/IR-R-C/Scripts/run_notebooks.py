"""Execute the five Checkpoint C notebooks from clean local Jupyter kernels."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

import nbformat as nbf
from nbclient import NotebookClient
from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager

ROOT=Path(__file__).resolve().parents[1]
M=nbf.v4.new_markdown_cell
C=nbf.v4.new_code_cell
def common():
    return C("""from pathlib import Path
import sys
import json
import csv
from IPython.display import display, Markdown
root = Path.cwd() if (Path.cwd() / 'Scripts').is_dir() else Path.cwd().parent
assert (root / 'Scripts' / 'methodology.py').is_file()
sys.path.insert(0, str(root / 'Scripts'))
from methodology import verify_baseline, load_contract_denominators, scenario_rows, domain_checks
receipt = verify_baseline()
print('Accepted A/B manifest rows:', receipt['checkpoint_A']['verified_manifest_entries'], receipt['checkpoint_B']['verified_manifest_entries'])
def show_scenarios(*tasks):
    rows = [row for row in scenario_rows() if row['task'] in tasks]
    display(Markdown('| Task | Illustrative quantity | Varied parameter | Scenario | Calculated value | Unit |\\n'
                     '| --- | --- | --- | ---: | ---: | --- |\\n'
                     + '\\n'.join('| ' + ' | '.join(str(row[col]) for col in ['task','quantity','varied_parameter','scenario_value','result','unit']) + ' |' for row in rows)))""")
specs={
"06_Historical_Rate_Feasibility":[
M("# Historical Rate feasibility\nVerify all six denominator names from the accepted runtime contract snapshot. No physical rate or estimator is computed on ALCHIMIA."),
common(),
C("""denom = load_contract_denominators()
for row in denom:
    print(row['task'], '→', row['denominator'], row['unit'], '| dependencies:', ', '.join(row['dependency']))
print('Rate reporting multipliers:', [row['reporting_multiplier'] for row in denom])"""),
M("The pinned trainer computes an exposure-weighted ratio of sums after numeric median filling. The WP05-compatible route has a stricter original-unit measured denominator policy. Scientific eligibility still requires a verified exposure and target basis. A nonnumeric or missing utilization value is not evidence of full load."),
C("""path = root.parent/'IR-R-B'/'Results'/'Common_Weight_Window.csv'
with path.open(encoding='utf-8',newline='') as stream:
    data = [x for x in csv.DictReader(stream) if x['scope']=='Truck']
for x in data:
    print(x['plant'], x['n'], float(x['pearson']))
print('B figures are archived descriptive results, not rate estimates.')"""),
M("Predefine chronological/grouped eligibility and re-estimate any future training baseline only within its eligible historical window. The unresolved B/C measurement semantics rule out a physical waste rate now.")
],
"07_EAF_Physical_Modeling_Assessment":[
M("# EAF Waste and Energy methodology\nReconcile elemental Fe by stream and separate measured transformer-plus-extraction kWh from furnace thermal demand. Only the SI conversions and transparent engineering scenarios are numerical."),
common(),
C("show_scenarios('EAF Waste','EAF Energy')"),
M("The Fe calculation covers the elemental content of one hypothetical stream, not heat loss. Furnace thermal demand divided by an assumed coupling factor gives a conditional scalar electrical component. Do not apply the factor if those losses already entered the thermal balance. No local efficiency, site load or actual energy is inferred. Independent validation needs traced heat, metering, recovery and assay records.")
],
"08_Rebar_Physical_Modeling_Assessment":[
M("# Rebar Waste and Energy methodology\nUniform crop geometry gives a scheduled component. Torque integrated over rotation approximates positive drive work. Fuel and included electrical auxiliaries must be handled separately."),
common(),
C("show_scenarios('Rebar Waste','Rebar Energy')"),
M("Illustrative quantities use chosen geometry, torque and efficiency with no observed mill labels. The crop amount does not establish scale, rejects or cobble rates. Verify geometry at the actual cut point and reconcile separately weighed streams. The drive scenario excludes regeneration, standby and auxiliaries, and cannot be presented as measured lot kWh.")
],
"09_Scrap_Yard_Physical_Modeling_Assessment":[
M("# Scrap Yard Waste and Energy methodology\nThe receiving deposit has no validated physical contamination target or time-verified exposure. For energy, compare minimum lift work with an explicitly labeled duty envelope."),
common(),
C("show_scenarios('Scrap Energy')"),
M("A weighed payload requires documented gross/tare availability and stable protocol. Moisture and observed zeros need method and inspected-state flags. Do not compute a scientifically confirmed waste rate. Minimum theoretical lift work excludes drive losses, travel, idle duty and auxiliaries. The 100% load row is a named scenario, not a repair for missing utilization.")
],
"10_Data_Scarcity_and_Sensitivity_Analysis":[
M("# Data scarcity and sensitivity checks\nCompare structural availability gaps before discussing future supervised work. Scenarios vary one dimensioned assumption at a time. No confidence intervals or synthetic observational data are generated."),
common(),
C("""print(domain_checks())
scenarios = scenario_rows()
print(len(scenarios), 'engineering scenario evaluations; zero fitted estimators')
source = json.loads((root/'Scripts'/'workbook_inputs.json').read_text(encoding='utf-8'))
for row in source[0][1][0]['rows']:
    print(row[0], '| evidence:', row[2], '| severity:', row[6])
"""),
M("For later uncertainty propagation, encode meter, scale, basis, timeline and allocation uncertainties separately. Validate credible parameter ranges and covariance before statistical intervals. Until then, sensitivity endpoints are conditional scenario outputs, and a data-collection mode gives measurable coverage progress.")
]}
def main():
    with TemporaryDirectory(prefix="taqamind-ir-c-kernel-") as tmp:
        kernel_dir=Path(tmp)/"ir-c"
        kernel_dir.mkdir()
        spec={"argv":[sys.executable,"-m","ipykernel_launcher","-f","{connection_file}"],"display_name":"Python 3","language":"python"}
        (kernel_dir/"kernel.json").write_text(json.dumps(spec),encoding="utf-8")
        ksm=KernelSpecManager(kernel_dirs=[tmp])
        runs={}
        for name,cells in specs.items():
            nb=nbf.v4.new_notebook(cells=cells,metadata={"kernelspec":{"display_name":"Python 3","language":"python","name":"python3"}})
            km=KernelManager(kernel_name="ir-c",kernel_spec_manager=ksm)
            ran=NotebookClient(nb,km=km,timeout=150,resources={"metadata":{"path":str(ROOT/"Notebooks")}}).execute()
            nbf.validate(ran)
            code=[c for c in ran.cells if c.cell_type=="code"]
            assert [c.execution_count for c in code]==list(range(1,len(code)+1))
            assert all(c.outputs and all(o.output_type!="error" for o in c.outputs) for c in code)
            nbf.write(ran,ROOT/"Notebooks"/f"{name}.ipynb")
            runs[name]={"executed_cells":len(code),"saved_outputs":sum(len(c.outputs) for c in code),"errors":0}
            print(name,runs[name])
        receipt={"execution":"Independent fresh Jupyter kernel per notebook in bundled Python 3.12",
                 "fitted_estimators":0,"runs":runs}
        (ROOT/"Provenance"/"Notebook_Execution.json").write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf-8")

if __name__=="__main__":
    main()

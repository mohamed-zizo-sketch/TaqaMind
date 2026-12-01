"""Read prior accepted archives, record notebook identities, and index reproducibility."""
from hashlib import sha256
from pathlib import Path
import json
import sys

ROOT=Path(__file__).resolve().parents[1]
P=ROOT.parent
D=P/"IR-R-D"
sys.path.insert(0,str(D/"Scripts"))
from verify_prior import verify as verify_a_b_c, verify_archive

D_HASH="e6f06192efcb3de3051c488e5611a7d4c685d14b279d56a066090ca5dfef5dac"
def verify():
    receipt=verify_a_b_c()
    d=verify_archive(D/"IRON_Research_Checkpoint_D.zip",D,345962,D_HASH,38,"IR_R_D_Evidence_Manifest.md")
    assert (d["notebooks"],d["executed_code_cells"],d["saved_outputs"],d["saved_error_outputs"])==(2,6,8,0)
    receipt["checkpoint_D"]=d
    receipt["prior_notebooks_preserved"]=12
    receipt["prior_notebooks_reexecuted"]=False
    return receipt

notebooks=[
("B","01_Scrap_Waste_Data_Quality_and_Distributions","A original ALCHIMIA A/B/C and B quality/profile tables and boxplots.","Plant-by-plant counts, component quantiles and different zero recording rates.","Source Weight and zero/inspection semantics remain unknown."),
("B","02_Scrap_Waste_Relationships_and_Leakage","A original ALCHIMIA CSVs and B groups, figures, duplicate and common-window summaries.","Mode-sensitive correlation and strong differences across plants and weight support.","No causality, site transfer or validated receipt grain."),
("B","03_EAF_Auxiliary_Grain_and_Energy_Boundaries","B Results/DEPI_and_UCI_Auxiliary.json, produced from accepted A and external DEPI evidence in place.","78,315 potential arc/temperature pairings for 3,214 shared keys. Meter boundary is unresolved.","No verified raw source scope, no measured derived kWh, no materialized many-to-many join."),
("B","04_Rebar_Auxiliary_Facility_Energy_and_Target_Gaps","A original UCI facility ZIP and verified A archive.","35,040 15-minute facility intervals cannot resolve lot-attributed energy.","No rebar lot labels or permissible same-boundary proxy."),
("B","05_Scrap_Yard_Energy_Feeder_Coverage","A ALCHIMIA original schemas and accepted A verification.","Receiving-record fields do not provide active processing-lot meter energy.","No yard electricity outcome or aligned dispatch records."),
("C","06_Historical_Rate_Feasibility","A pinned contract snapshot and B common truck weight-window table.","Six denominator definitions and strict exposure/ratio-scope requirements.","No scientifically confirmed ALCHIMIA waste rate or estimated accuracy."),
("C","07_EAF_Physical_Modeling_Assessment","C methodology.py scenario definitions and accepted A/B baseline verification.","Fe mass and thermal-to-active engineering sensitivity demonstrate units and boundaries.","Explicit illustrative examples. No site performance observed."),
("C","08_Rebar_Physical_Modeling_Assessment","C methodology.py illustrative geometry/drive work and accepted A/B baselines.","Planned crop component and positive work can be calculated under assumptions.","No measured loss/yield, torque/reheat or pump energy evidence."),
("C","09_Scrap_Yard_Physical_Modeling_Assessment","C methodology.py gravitational work and named duty-envelope scenarios.","Minimum lift work and nameplate are different engineering quantities from active-meter electricity.","Scrap Waste physical outcome and exposure unresolved. Energy examples hypothetical."),
("C","10_Data_Scarcity_and_Sensitivity_Analysis","C method source and Scripts/workbook_inputs.json task classification.","Nineteen deterministic checks and task-scope evidence scarcity.","No inferred uncertainty distribution, accuracy, or fit."),
("D","11_Measurement_Coverage_and_Acquisition_Gaps","B plant profile and D acquisition lead register plus accepted A/B/C verification.","Public schema presence and absence reveal unresolved measurement gaps. No acquired physical labels.","Coverage is lexical, and author-request leads do not establish usable data."),
("D","12_Training_Schema_and_Feature_Availability","D Field_Dictionary.csv and workbook_inputs.json plus accepted A/B/C verification.","199 specifications, distinct intended stages, and 20 blank collection sheets.","Specifications are not observed data or eligibility."),
]
def write():
    receipt=verify()
    identity=[]
    output=["# Research notebook index", "All twelve prior notebooks are preserved byte-for-byte. Their saved outputs and counts were inspected during F. None was re-executed or altered.",
       "Open from the actual sibling checkpoint's `Notebooks/` folder. Use that checkpoint's README and **Restart Kernel & Run All** only in a reproducibility copy. Retain the relative paths to the preceding archive folders. For B use Python 3.12, pandas, NumPy and Pillow for scripts/figures, plus IPython/Jupyter (nbformat, nbclient, ipykernel). C and D notebooks use Python 3.12 standard library and the same Jupyter tooling. C/D requirements pin notebook dependencies. Detailed input locations below refer to the preceding accepted folders."]
    for checkpoint,name,inputs,finding,limitation in notebooks:
        path=P/f"IR-R-{checkpoint}"/"Notebooks"/(name+".ipynb")
        data=path.read_bytes()
        nb=json.loads(data)
        code=[c for c in nb["cells"] if c["cell_type"]=="code" and c.get("execution_count") is not None]
        assert code and all(c["outputs"] and all(o["output_type"]!="error" for o in c["outputs"]) for c in code)
        result={"checkpoint":checkpoint,"path":path.relative_to(P).as_posix(),"bytes":len(data),"sha256":sha256(data).hexdigest(),
                "executed_cells":len(code),"saved_outputs":sum(len(c["outputs"]) for c in code)}
        identity.append(result)
        environment="Python 3.12, pandas, NumPy and Jupyter/IPython; Pillow for B figure regeneration" if checkpoint=="B" else "Python 3.12 and Jupyter/IPython"
        output.extend([f"## {name.replace('_',' ')}",
         f"**Checkpoint and entry.** {checkpoint}. [Original notebook](../../{result['path']}) has {result['executed_cells']} executed code cells and {result['saved_outputs']} saved outputs.",
         f"**Scientific purpose and input.** {inputs}",
         f"**Reproduce.** {environment}. From that checkpoint's folder use `python Scripts/run_notebooks.py` in a reproducibility copy or open its notebook by the path above.",
         f"**Finding.** {finding}",f"**Limit.** {limitation}"])
    assert len(identity)==12 and sum(r["executed_cells"] for r in identity)==29 and sum(r["saved_outputs"] for r in identity)==47
    output.append("F adds no notebook. Exact counts and source reconciliation are generated from deterministic joins and archive verification rather than a repeated EDA narrative.")
    (ROOT/"Reports"/"IR_Research_Notebook_Index.md").write_text("\n\n".join(output)+"\n",encoding="utf-8")
    paths={"Accepted_Archive_Verification.json":receipt,"Prior_Notebook_Identities.json":identity}
    for name,data in paths.items():
        (ROOT/"Provenance"/name).write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    print("A–D verified. Twelve notebook hashes and execution metadata recorded.")

if __name__=="__main__":
    write()

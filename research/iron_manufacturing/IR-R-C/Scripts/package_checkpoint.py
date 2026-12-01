"""QA and package Checkpoint C without copying its accepted source stages."""
import ast
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

from methodology import ROOT, PRODUCTION, verify_baseline, domain_checks, scenario_rows

REQUIRED={
    "IR_R_C_Research_Report.md","IR_Six_Task_Data_Scarcity_Matrix.xlsx","IR_Historical_Rate_Scientific_Assessment.md",
    "IR_EAF_Physical_Modeling_Assessment.md","IR_Rebar_Physical_Modeling_Assessment.md","IR_Scrap_Yard_Physical_Modeling_Assessment.md",
    "IR_Hybrid_Modeling_Feasibility.md","IR_Small_Data_Model_Suitability_Matrix.xlsx","IR_Transfer_and_Hierarchical_Modeling_Assessment.md",
    "IR_Simulation_and_Synthetic_Data_Boundaries.md","IR_Uncertainty_and_Sensitivity_Assessment.md","IR_Future_Training_Experiment_Design.md",
    "IR_Factory_Collection_Mode_Strategy.md","IR_Final_Modeling_Methodology_Matrix.xlsx","IR_R_C_Evidence_Manifest.md",
}
SECTIONS=("Reports","Matrices","Notebooks","Scripts","Results","Provenance")
SUFFIX={".md",".csv",".json",".xlsx",".ipynb",".py",".mjs",".txt"}
def dig(blob):
    return sha256(blob).hexdigest()

def main():
    baseline=verify_baseline()
    rev=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"]).decode().strip()
    assert PRODUCTION==rev and not subprocess.check_output(["git","-C",str(ROOT),"status","--porcelain","--untracked-files=no"])
    manifest=ROOT/"IR_R_C_Evidence_Manifest.md"
    files=[ROOT/"README.md"]+[p for section in SECTIONS for p in (ROOT/section).glob("*") if p.is_file() and p.suffix in SUFFIX]
    assert not (REQUIRED - ({p.name for p in files}|{manifest.name}))
    expected=json.loads((ROOT/"Scripts"/"workbook_inputs.json").read_text(encoding="utf-8"))
    expected_sizes=[6,48,54]
    for idx,(filename,specs) in enumerate(expected):
        core=specs[0]["rows"]
        counts=Counter(r[0] for r in core)
        assert len(counts)==6 and len(core)==expected_sizes[idx] and all(n==expected_sizes[idx]//6 for n in counts.values())
        assert all(len(r)==len(spec["headers"]) for spec in specs for r in spec["rows"]),filename
    observed={}
    for p in files:
        if p.suffix==".py":
            ast.parse(p.read_text(encoding="utf-8"))
        if p.suffix==".xlsx":
            with ZipFile(p) as z:
                assert z.testzip() is None and "xl/workbook.xml" in z.namelist()
        if p.suffix==".md":
            for link in re.findall(r"\]\(([^\s)]+)\)",p.read_text(encoding="utf-8")):
                if "://" not in link:
                    local=(p.parent/link.split("#")[0]).resolve()
                    assert local.exists() or local==manifest.resolve(),(p.name,link)
        if p.suffix==".ipynb":
            nb=json.loads(p.read_text(encoding="utf-8"))
            assert nb["nbformat"]==4 and any(c["cell_type"]=="markdown" for c in nb["cells"])
            code=[c for c in nb["cells"] if c["cell_type"]=="code"]
            assert [c["execution_count"] for c in code]==list(range(1,len(code)+1))
            assert all(c["outputs"] and all(o["output_type"]!="error" for o in c["outputs"]) for c in code)
            assert not any(re.search(r"[A-Za-z]:[/\\]","".join(c["source"])) for c in code)
            observed[p.stem]={"executed_cells":len(code),"saved_outputs":sum(len(c["outputs"]) for c in code),"errors":0}
    receipt=json.loads((ROOT/"Provenance"/"Notebook_Execution.json").read_text(encoding="utf-8"))
    assert len(observed)==5 and observed==receipt["runs"]
    audit={"production_head":rev,"tracked_checkout_clean":True,"notebooks_fresh_kernel":observed,"scenario_rows":len(scenario_rows()),
           "dimensional_domain_checks":domain_checks(),"required_artifact_count":len(REQUIRED),"model_fits":0,"added_factory_observations":0}
    audit_path=ROOT/"Provenance"/"IR_R_C_Verification.json"
    audit_path.write_text(json.dumps(audit,indent=2)+"\n",encoding="utf-8")
    files=set(files)|{audit_path}
    contents={p.relative_to(ROOT).as_posix():p.read_bytes() for p in sorted(files)}
    lines=["# IR-R-C evidence manifest","","Prepared on 2026-12-01 in the Africa/Cairo date context.",
           f"Pinned production reference `{rev}`. Tracked checkout clean at verification.",
           f"Checkpoint A matched SHA-256 `{baseline['checkpoint_A']['sha256']}` and 37 manifest hashes.",
           f"Checkpoint B matched SHA-256 `{baseline['checkpoint_B']['sha256']}` and 50 manifest hashes.",
           "Original prior-stage inputs and notebooks are referenced by their accepted archive paths. This manifest omits its own hash to avoid self-reference. The archive digest covers every member.",
           "","| Archive path | Bytes | SHA-256 |","| --- | ---: | --- |"]
    lines += [f"| `{n}` | {len(data)} | `{dig(data)}` |" for n,data in contents.items()]
    manifest.write_text("\n".join(lines)+"\n",encoding="utf-8")
    contents[manifest.name]=manifest.read_bytes()
    out=ROOT/"IRON_Research_Checkpoint_C.zip"
    tmp=out.with_suffix(".tmp.zip")
    with ZipFile(tmp,"w",ZIP_DEFLATED,compresslevel=8) as z:
        for name in sorted(contents): z.write(ROOT/name,name)
    with ZipFile(tmp) as z:
        assert z.testzip() is None and set(z.namelist())==set(contents) and len(z.namelist())==len(contents)
        for info in z.infolist():
            assert info.file_size==len(contents[info.filename]) and dig(z.read(info.filename))==dig(contents[info.filename])
    tmp.replace(out)
    checksum=dig(out.read_bytes())
    out.with_suffix(".zip.sha256").write_text(f"{checksum}  {out.name}\n",encoding="ascii")
    print(json.dumps({"archive":str(out),"members":len(contents),"bytes":out.stat().st_size,"sha256":checksum,**audit}))

if __name__=="__main__":
    main()

"""Validate required evidence, preserve the accepted baseline, and write the IR-R-B ZIP."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import ast
import json
import re
import subprocess
import csv

from alchimia_analysis import ROOT, verify_a

COMMIT="ed695e04336cbccdaef822e29a670ea9217214d1"
REQUIRED={
    "IR_R_B_Scientific_Research_Report.md","IR_ALCHIMIA_Target_Semantics_Assessment.md",
    "IR_ALCHIMIA_Deep_EDA_Report.md","IR_ALCHIMIA_Grouping_and_Duplicate_Assessment.md",
    "IR_Scientific_Feature_Relationship_Assessment.md","IR_Prediction_Cutoff_and_Leakage_Matrix.xlsx",
    "IR_Scientific_Feature_Evidence_Matrix_V2.xlsx","IR_Feature_Evidence_Change_Log.csv",
    "IR_Six_Task_Target_and_Feature_Assessment.md","IR_Preliminary_Factory_Training_Data_Requirements.xlsx",
    "IR_Literature_Evidence_Traceability.csv","IR_ALCHIMIA_Author_Clarification_Request.md","IR_R_B_Evidence_Manifest.md",
}
SECTIONS={"Reports","Matrices","Results","Notebooks","Figures","Provenance","Scripts"}
SUFFIX={".md",".csv",".json",".xlsx",".png",".py",".mjs",".ipynb"}
def digest(x):
    return sha256(x).hexdigest()

def main():
    baseline=verify_a()
    rev=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"]).decode().strip()
    assert rev==COMMIT and not subprocess.check_output(["git","-C",str(ROOT),"status","--porcelain","--untracked-files=no"])
    manifest=ROOT/"IR_R_B_Evidence_Manifest.md"
    files=[ROOT/"README.md"]+[p for d in sorted(SECTIONS) for p in sorted((ROOT/d).glob("*"))
                              if p.is_file() and p.suffix in SUFFIX]
    assert not (REQUIRED - ({p.name for p in files}|{manifest.name}))
    notebook_receipt={}
    charts={p.name:p.read_bytes() for p in files if p.suffix==".png"}
    for p in files:
        if p.suffix==".py": ast.parse(p.read_text(encoding="utf-8"))
        if p.suffix==".xlsx":
            with ZipFile(p) as book:
                assert book.testzip() is None and "xl/workbook.xml" in book.namelist()
        if p.suffix==".ipynb":
            nb=json.loads(p.read_text(encoding="utf-8"))
            assert nb["nbformat"]==4
            code=[c for c in nb["cells"] if c["cell_type"]=="code"]
            assert any(c["cell_type"]=="markdown" for c in nb["cells"])
            assert [c["execution_count"] for c in code]==list(range(1,len(code)+1))
            assert all(c["outputs"] and all(o["output_type"]!="error" for o in c["outputs"]) for c in code)
            for c in code:
                assert not re.search(r"[A-Za-z]:[/\\]", "".join(c["source"]))
            notebook_receipt[p.name]=len(code)
            if p.name.startswith(("01_","02_")):
                import base64
                expected=charts["Components_Boxplots.png" if p.name.startswith("01_") else "Weight_by_Transport.png"]
                saved=[o["data"]["image/png"] for c in code for o in c["outputs"] if "image/png" in o.get("data",{})]
                assert any(base64.b64decode("".join(x))==expected for x in saved),p.name
        if p.suffix==".md":
            for link in re.findall(r"\]\(([^\s)]+)\)",p.read_text(encoding="utf-8")):
                if "://" not in link:
                    assert (p.parent/link.split("#")[0]).exists() or (p.parent/link).resolve()==manifest, (p.name,link)
    assert len(notebook_receipt)==5
    with (ROOT/"Matrices"/"IR_Feature_Evidence_Change_Log.csv").open(encoding="utf-8",newline="") as f:
        records=list(csv.DictReader(f))
    assert len(records)==122 and sum(r["Updated grade"]=="Identity" for r in records)==2
    assert not any(r["Updated grade"]=="A" for r in records)
    from collections import Counter
    counts=dict(Counter(r["Updated grade"] for r in records))
    packet={"pinned_production_commit":rev,"tracked_checkout_clean":True,"checkpoint_a_sha256":baseline["archive_sha256"],
            "verified_a_manifest_rows":baseline["manifest_files_verified"],"executed_notebooks":notebook_receipt,
            "feature_rows":len(records),"grades":counts,"delivered_production_model_fits":0}
    receipt=ROOT/"Provenance"/"IR_R_B_Verification.json"
    receipt.write_text(json.dumps(packet,indent=2)+"\n",encoding="utf-8")
    if receipt not in files: files.append(receipt)
    content={p.relative_to(ROOT).as_posix():p.read_bytes() for p in sorted(files)}
    lines=["# IR-R-B evidence manifest","","Prepared on 2026-12-01 in the Africa/Cairo date context.",
           f"Accepted production commit `{COMMIT}`. Tracked checkout clean at verification.",
           f"Checkpoint A archive `{baseline['archive_sha256']}`, 1,329,117 bytes. Verified all 37 listed hashes and all 38 loose copies.",
           "The archive carries analysis, aggregate evidence and public-record-derived summaries. Original A and DEPI inputs are referenced in provenance receipts.",
           "This manifest omits its own hash to avoid self-reference. The detached archive checksum covers every member.",
           "","| Archive path | Bytes | SHA-256 |","| --- | ---: | --- |"]
    lines.extend(f"| `{name}` | {len(data)} | `{digest(data)}` |" for name,data in content.items())
    manifest.write_text("\n".join(lines)+"\n",encoding="utf-8")
    content[manifest.name]=manifest.read_bytes()
    out=ROOT/"IRON_Research_Checkpoint_B.zip"
    tmp=out.with_suffix(".tmp.zip")
    with ZipFile(tmp,"w",ZIP_DEFLATED,compresslevel=8) as z:
        for rel in sorted(content):
            z.write(ROOT/rel,rel)
    with ZipFile(tmp) as z:
        assert z.testzip() is None and set(z.namelist())==set(content) and len(z.namelist())==len(content)
        for item in z.infolist():
            assert item.file_size==len(content[item.filename]) and digest(z.read(item))==digest(content[item.filename])
    tmp.replace(out)
    checksum=digest(out.read_bytes())
    out.with_suffix(".zip.sha256").write_text(f"{checksum}  {out.name}\n",encoding="ascii")
    print(json.dumps({"archive":str(out),"members":len(content),"bytes":out.stat().st_size,"sha256":checksum,
                      "workbooks":sum(x.endswith(".xlsx") for x in content),"notebooks":notebook_receipt}))

if __name__=="__main__":
    main()

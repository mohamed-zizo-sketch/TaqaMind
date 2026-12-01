"""Verify evidence, blank intake sheets, and bundle IR-R-D."""
import ast
from collections import Counter
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile
import csv
import json
import re
import subprocess

from verify_prior import ROOT, verify

REQUIRED={
 "IR_R_D_Research_Report.md","IR_Six_Task_Minimal_Training_Schemas.xlsx","IR_Six_Task_Extended_Training_Schemas.xlsx",
 "IR_Industrial_Data_Collection_Templates.xlsx","IR_Measurement_Protocols.md","IR_Field_Acquisition_Priority_Matrix.xlsx",
 "IR_Industrial_Contacts.csv","IR_Targeted_Data_Acquisition_Leads.csv","IR_ALCHIMIA_Author_Clarification_Request.md",
 "IR_Academic_Data_Request_Email.md","IR_Factory_Collaboration_Email_EN.md","IR_Factory_Collaboration_Email_AR.md",
 "IR_Industrial_Interview_Questionnaire.md","IR_Data_Governance_and_Anonymization.md","IR_Collection_Mode_Exit_Criteria.xlsx",
 "IR_R_D_Evidence_Manifest.md","IR_Industrial_Contact_Message.md","IR_LinkedIn_Outreach_Template.md",
 "IR_Faculty_Supervised_Data_Request_Draft.md",
}
SECTIONS=("Reports","Matrices","Notebooks","Scripts","Results","Provenance","Outreach")
SUFFIX={".md",".csv",".json",".xlsx",".ipynb",".py",".mjs",".txt",".psv"}
S="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

def digest(blob):
    return sha256(blob).hexdigest()

def inspect_entry_sheets(spec):
    file,tabs=spec
    expected=[(i,s) for i,s in enumerate(tabs,1) if s.get("kind")=="entry"]
    assert len(expected)==20 and all(not s["rows"] for _,s in expected)
    verified=[]
    with ZipFile(ROOT/file) as book:
        for i,item in expected:
            root=ET.fromstring(book.read(f"xl/worksheets/sheet{i}.xml"))
            assert root.find(".//"+S+"pane").get("ySplit")=="5"
            for row in root.iter(S+"row"):
                if int(row.get("r"))>5:
                    assert all(c.find(S+"v") is None and c.find(S+"is") is None and c.find(S+"f") is None
                               for c in row.findall(S+"c")),item["name"]
            verified.append(item["name"])
        example_tab=next(i for i,s in enumerate(tabs,1) if s["name"]=="Illustrative Examples")
        assert all(r[0]=="ILLUSTRATIVE PLACEHOLDER ONLY" for r in tabs[example_tab-1]["rows"])
    return verified

def read_csv(path):
    with path.open(encoding="utf-8",newline="") as f:
        data=list(csv.DictReader(f))
    assert data and all(None not in row for row in data),path
    return data

def main():
    prior=verify()
    revision=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"]).decode().strip()
    assert revision==prior["production"] and not subprocess.check_output(
        ["git","-C",str(ROOT),"status","--porcelain","--untracked-files=no"])
    manifest=ROOT/"IR_R_D_Evidence_Manifest.md"
    files=[ROOT/"README.md"]+[p for section in SECTIONS for p in (ROOT/section).glob("*") if p.is_file() and p.suffix in SUFFIX]
    assert not (REQUIRED-({p.name for p in files}|{manifest.name})), REQUIRED-({p.name for p in files}|{manifest.name})
    workbooks=json.loads((ROOT/"Scripts"/"workbook_inputs.json").read_text(encoding="utf-8"))
    assert len(workbooks)==5
    fields=read_csv(ROOT/"Results"/"Field_Dictionary.csv")
    assert len({(r["Task"],r["Field"]) for r in fields})==len(fields)
    assert all(r["Stage"]=="PRE" for r in fields if r["Scientific class"]=="ESSENTIAL_PREDICTOR")
    minimum=[r for r in fields if r["Acquisition tier"]=="Minimal"]
    assert len(Counter(r["Task"] for r in minimum))==6
    assert Counter(r["Task"] for r in minimum if r["Scientific class"]=="ACTUAL_OUTCOME").most_common(1)[0][1]==1
    assert len({r["Task"] for r in minimum if r["Scientific class"]=="ACTUAL_OUTCOME"})==6
    collect=next(spec for spec in workbooks if "Collection_Templates" in spec[0])
    entry_names=inspect_entry_sheets(collect)
    observed={}
    for p in files:
        if p.suffix==".py": ast.parse(p.read_text(encoding="utf-8"))
        if p.suffix==".xlsx":
            with ZipFile(p) as z:
                assert z.testzip() is None and "xl/workbook.xml" in z.namelist()
        if p.suffix==".md":
            for link in re.findall(r"\]\(([^\s)]+)\)",p.read_text(encoding="utf-8")):
                if "://" not in link:
                    target=(p.parent/link.split("#")[0]).resolve()
                    assert target.exists() or target==manifest.resolve(),(p.name,link)
        if p.suffix==".ipynb":
            nb=json.loads(p.read_text(encoding="utf-8"))
            code=[c for c in nb["cells"] if c["cell_type"]=="code"]
            assert nb["nbformat"]==4 and any(c["cell_type"]=="markdown" for c in nb["cells"])
            assert [c["execution_count"] for c in code]==list(range(1,len(code)+1))
            assert all(c["outputs"] and all(o["output_type"]!="error" for o in c["outputs"]) for c in code)
            assert not any(re.search(r"[A-Za-z]:[/\\]","".join(c["source"])) for c in code)
            observed[p.stem]={"kernel":"Fresh local Jupyter kernel","cells":len(code),"outputs":sum(len(c["outputs"]) for c in code),"errors":0}
    assert len(observed)==2 and observed==json.loads((ROOT/"Provenance"/"Notebook_Execution.json").read_text(encoding="utf-8"))
    contacts=read_csv(ROOT/"Provenance"/"IR_Industrial_Contacts.csv")
    leads=read_csv(ROOT/"Provenance"/"IR_Targeted_Data_Acquisition_Leads.csv")
    audit={"pinned_production":revision,"tracked_checkout_clean":True,"notebooks":observed,
           "dictionary_fields":len(fields),"minimal_fields":len(minimum),"blank_factory_entry_sheets":entry_names,
           "public_contact_records":len(contacts),"targeted_leads":len(leads),"outbound_contacts":0,
           "acquired_factory_datasets":0,"supervised_model_fits":0,"prior_notebooks_preserved":prior["prior_notebooks_preserved"]}
    dest=ROOT/"Provenance"/"IR_R_D_Verification.json"
    dest.write_text(json.dumps(audit,indent=2)+"\n",encoding="utf-8")
    verified={p.relative_to(ROOT).as_posix():p.read_bytes() for p in sorted(set(files)|{dest})}
    lines=["# IR-R-D evidence manifest","","Prepared on 2026-12-01 in the Africa/Cairo time context.",
           f"Pinned production reference `{revision}`. Tracked checkout clean at verification.",
           "The accepted source stages are referenced by hash. Original files, datasets and notebooks are preserved in their prior folders.",
           "This manifest omits its own hash. The detached archive hash covers it and every member.",""]
    for k in ("checkpoint_A","checkpoint_B","checkpoint_C"):
        a=prior[k]
        lines.append(f"- {k[-1]} · {a['bytes']} bytes, {a['members']} members, {a['verified_manifest_entries']} verified entries, SHA-256 `{a['sha256']}`.")
    lines += ["","| Archive path | Bytes | SHA-256 |","| --- | ---: | --- |"]
    lines += [f"| `{n}` | {len(data)} | `{digest(data)}` |" for n,data in verified.items()]
    manifest.write_text("\n".join(lines)+"\n",encoding="utf-8")
    verified[manifest.name]=manifest.read_bytes()
    out=ROOT/"IRON_Research_Checkpoint_D.zip"
    temp=out.with_suffix(".tmp.zip")
    with ZipFile(temp,"w",ZIP_DEFLATED,compresslevel=8) as z:
        for n in sorted(verified): z.write(ROOT/n,n)
    with ZipFile(temp) as z:
        assert z.testzip() is None and set(z.namelist())==set(verified) and len(z.namelist())==len(verified)
        for item in z.infolist():
            assert item.file_size==len(verified[item.filename]) and digest(z.read(item))==digest(verified[item.filename])
    temp.replace(out)
    checksum=digest(out.read_bytes())
    out.with_suffix(".zip.sha256").write_text(f"{checksum}  {out.name}\n",encoding="ascii")
    print(json.dumps({"archive":str(out),"bytes":out.stat().st_size,"members":len(verified),"sha256":checksum,**audit}))

if __name__=="__main__":
    main()

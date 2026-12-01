"""Validate and package F, then write a portable A–F index with detached checksums."""
import ast
from collections import Counter
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import csv
import json
import re
import subprocess

from verify_accepted import ROOT, P, verify

REQUIRED={
"IR_R_F_Final_Research_Report.md","IR_Final_Six_Task_Scientific_Specifications.md","IR_Final_Scientific_Feature_Evidence_Matrix.xlsx",
"IR_Acquisition_to_Predictor_Mapping.xlsx","IR_Final_Minimal_Predictor_Sets.xlsx","IR_Proposed_Contract_Changes.xlsx",
"IR_Waste_V1_Scientific_Recommendations.md","IR_Energy_V2_Scientific_Recommendations.md","IR_Final_Modeling_Methodology.md",
"IR_Conditional_Experimental_Feasibility_Plan.md","IR_Core_Integration_Recommendations.md","IR_WP10_WP11_WP12_Integration_Matrix.xlsx",
"IR_Business_Analytics_Scientific_Foundations.md","IR_Operations_Research_Scientific_Foundations.md","IR_Final_Acquisition_Priorities.md",
"IR_Final_Scientific_Readiness_Matrix.xlsx","IR_Academic_Presentation_Summary.md","IR_Research_Notebook_Index.md",
"IR_R_F_Evidence_Manifest.md","Unified Research README.md"}
SECTIONS=("Reports","Matrices","Scripts","Provenance","Results")
SUFFIX={".md",".xlsx",".csv",".json",".txt",".py",".mjs",".psv"}
def dig(blob):
    return sha256(blob).hexdigest()
def read(name):
    with (ROOT/"Results"/name).open(encoding="utf-8",newline="") as handle:
        return list(csv.DictReader(handle))
def checked_origin(head):
    location=ROOT/"Provenance"/"Published_Origin_Heads.txt"
    strings=location.read_text(encoding="utf-8").splitlines()
    refs={parts[1]:parts[0] for line in strings if len(parts:=line.split())==2 and
          re.fullmatch(r"[0-9a-f]{40}",parts[0]) and parts[1].startswith("refs/heads/")}
    assert refs["refs/heads/feature/iron_manufacturing/sector-readiness-wp10"]==head
    assert refs["refs/heads/feature/core/wp07-protected-evaluation"]=="afaa4d3ab92504a522854ed7cb3df356c21c620d"
    assert not any(re.search(r"wp0?[89]",r,re.I) for r in refs)
    return refs
def archive_verify(path, expected):
    with ZipFile(path) as z:
        assert z.testzip() is None and len(z.namelist())==len(expected) and set(z.namelist())==set(expected)
        for info in z.infolist():
            assert info.file_size==len(expected[info.filename]) and dig(z.read(info.filename))==dig(expected[info.filename])
def index(prior,out,digest,members):
    proof={k[-1]:v for k,v in prior.items() if k.startswith("checkpoint_")}
    proof["F"]={"archive":out.relative_to(P).as_posix(),"bytes":out.stat().st_size,"sha256":digest,
                "members":members,"verified_manifest_entries":members-1}
    for letter,v in proof.items():
        path=P/v["archive"]
        assert (path.stat().st_size,dig(path.read_bytes()))==(v["bytes"],v["sha256"])
    table=["| Checkpoint | Relative ZIP path from research parent | Bytes | ZIP members | Manifested files | SHA-256 |",
           "| --- | --- | ---: | ---: | ---: | --- |"]
    for letter,v in proof.items():
        table.append(f"| {letter} | `{v['archive']}` | {v['bytes']} | {v['members']} | {v['verified_manifest_entries']} | `{v['sha256']}` |")
    docs=["# Reproducible Iron research archive index","","This detached index covers the five accepted research stages. Its path base is the parent directory containing IR-R-A, IR-R-B, IR-R-C, IR-R-D and IR-R-F.","",*table,"",
          "IR-R-E was deferred. No archive is expected.",
          "Use the path and digest columns to verify each archive. Extract the accepted files to their documented sibling directories in a reproduction copy. For A, extract into IR-R-A/Iron_Manufacturing_Data_Research. For the other stages, extract under the corresponding checkpoint folder.",
          "Source, notebook and scientific reproducibility details are in the Unified Research README and the notebook index in F. This index does not include or redistribute any raw restricted source data."]
    (ROOT/"IRON_Research_Archive_Index.md").write_text("\n".join(docs)+"\n",encoding="utf-8")
    (ROOT/"IRON_Research_Archive_Index.json").write_text(json.dumps(proof,indent=2)+"\n",encoding="utf-8")

def main():
    prior=verify()
    head=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"]).decode().strip()
    assert head==prior["production"] and not subprocess.check_output(["git","-C",str(ROOT),"status","--porcelain","--untracked-files=no"])
    refs=checked_origin(head)
    fmanifest=ROOT/"IR_R_F_Evidence_Manifest.md"
    files=[ROOT/"Unified Research README.md"]+[p for name in SECTIONS for p in (ROOT/name).glob("*")
          if p.is_file() and p.suffix in SUFFIX]
    assert not (REQUIRED-({p.name for p in files}|{fmanifest.name})), REQUIRED-({p.name for p in files}|{fmanifest.name})
    packages=json.loads((ROOT/"Scripts"/"workbook_inputs.json").read_text(encoding="utf-8"))
    assert len(packages)==6 and len([p for p in files if p.suffix==".xlsx"])==6
    cover=read("Readiness_Gates.csv")
    assert len(cover)==60 and len(Counter(r["Task"] for r in cover))==6
    assert all(r["Status"]=="COLLECTION_MODE_ONLY" for r in cover if r["Axis"]=="Industrial deployment readiness")
    assert all(r["Status"]=="DEFERRED_NOT_ELIGIBLE" for r in cover if r["Axis"]=="Supervised experimental eligibility")
    features=read("Consolidated_Feature_Evidence.csv")
    rows=read("Acquisition_Predictor_Crosswalk.csv")
    minimum=read("Minimal_Acquisition_Review.csv")
    protected_roles={"REQUIRED_FOR_TARGET_VALIDITY","ACTUAL_OUTCOME","GROUPING_OR_IDENTITY","POST_PRODUCTION_ANALYTICS_ONLY"}
    assert len(features)==224 and len(rows)==199 and len(minimum)==130
    assert not any(r["F evidence grade"]=="A" for r in features)
    assert all(r["Use"]!="Prospective pre-cutoff predictor only" for r in rows if r["D class"] in protected_roles)
    timing=ROOT/"Reports"/"IR_Final_Six_Task_Scientific_Specifications.md"
    text=timing.read_text(encoding="utf-8")
    assert text.count("**Grain and cutoff.**")==6 and text.count("**Proposed target and boundary.**")==6
    assert text.count("Factory confirmation remains `unconfirmed`.")==6
    notebooks=json.loads((ROOT/"Provenance"/"Prior_Notebook_Identities.json").read_text(encoding="utf-8"))
    assert len(notebooks)==12 and all(dig((P/r["path"]).read_bytes())==r["sha256"] for r in notebooks)
    for p in files:
        if p.suffix==".py": ast.parse(p.read_text(encoding="utf-8"))
        if p.suffix==".xlsx":
            with ZipFile(p) as z:
                assert z.testzip() is None and "xl/workbook.xml" in z.namelist()
        if p.suffix==".md":
            for link in re.findall(r"\]\(([^\s)]+)\)",p.read_text(encoding="utf-8")):
                if "://" not in link:
                    t=(p.parent/link.split("#")[0]).resolve()
                    assert t.exists() or t==fmanifest.resolve(), (p.name,link)
    receipt={"production_pinned":head,"tracked_checkout_clean":True,"published_iron_matches_pin":True,
             "latest_published_core_work_package":"WP07","published_core_wp07":refs["refs/heads/feature/core/wp07-protected-evaluation"],
             "tasks":6,"readiness_axis_rows":len(cover),"prior_notebooks_preserved":len(notebooks),
             "consolidated_records":len(features),"d_acquisition_rows":len(rows),"minimum_acquisition_rows":len(minimum),
             "new_factory_observations":0,"supervised_model_fits":0,"accuracy_claims":0,"outbound_contacts":0,"IR-R-E":"DEFERRED"}
    check=ROOT/"Provenance"/"IR_R_F_Verification.json"
    check.write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf-8")
    expected={p.relative_to(ROOT).as_posix():p.read_bytes() for p in sorted(set(files)|{check})}
    lines=["# IR-R-F evidence manifest","","Prepared on 2026-12-01 in the Africa/Cairo date context.",
           f"Pinned production `{head}`. No tracked modifications at verification.",
           "Prior evidence remains in accepted sibling folders. See the detached A–F archive index for complete stage identities.",
           "The manifest omits its own hash. The detached archive digest covers every member.",""]
    for letter in "ABCD":
        a=prior[f"checkpoint_{letter}"]
        lines.append(f"- {letter} · {a['bytes']} bytes, {a['members']} members, {a['verified_manifest_entries']} manifested files, SHA-256 `{a['sha256']}`.")
    lines+=["","| Archive path | Bytes | SHA-256 |","| --- | ---: | --- |"]
    lines+=[f"| `{n}` | {len(data)} | `{dig(data)}` |" for n,data in expected.items()]
    fmanifest.write_text("\n".join(lines)+"\n",encoding="utf-8")
    expected[fmanifest.name]=fmanifest.read_bytes()
    out=ROOT/"IRON_Research_Checkpoint_F.zip"
    temp=out.with_suffix(".tmp.zip")
    with ZipFile(temp,"w",ZIP_DEFLATED,compresslevel=8) as z:
        for n in sorted(expected): z.write(ROOT/n,n)
    archive_verify(temp,expected)
    temp.replace(out)
    checksum=dig(out.read_bytes())
    out.with_suffix(".zip.sha256").write_text(f"{checksum}  {out.name}\n",encoding="ascii")
    index(prior,out,checksum,len(expected))
    print(json.dumps({"archive":str(out),"bytes":out.stat().st_size,"members":len(expected),"sha256":checksum,**receipt}))

if __name__=="__main__":
    main()

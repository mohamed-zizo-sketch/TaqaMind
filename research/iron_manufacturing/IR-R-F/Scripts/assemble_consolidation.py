"""Reconcile immutable A/B feature records with the D acquisition dictionary."""
from collections import Counter
from pathlib import Path
import csv
import json

ROOT=Path(__file__).resolve().parents[1]
P=ROOT.parent
A=P/"IR-R-A"/"Iron_Manufacturing_Data_Research"
B=P/"IR-R-B"
C=P/"IR-R-C"
D=P/"IR-R-D"
def load(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))
def psv(path,n):
    data=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"): continue
        row=line.split("|")
        assert len(row)==n,(path.name,row)
        data.append(row)
    return data
def dump(name,cols,rows):
    with (ROOT/"Results"/name).open("w",encoding="utf-8",newline="") as stream:
        out=csv.writer(stream);out.writerow(cols);out.writerows(rows)
def sh(name,title,cols,rows,width):
    assert len(cols)==len(width) and all(len(r)==len(cols) for r in rows),name
    return dict(name=name,title=title,headers=cols,rows=rows,widths=width)

tasks=psv(D/"Scripts"/"task_specifications.psv",12)
byname={t[1]:t for t in tasks}
names={t[0]:t[1] for t in tasks}
normalize=lambda name:name.replace("Scrap Waste","Scrap Yard Waste").replace("Scrap Energy","Scrap Yard Energy")
accepted_a=load(A/"03_Feature_Evidence"/"IR_Feature_Evidence_Rows.csv")
accepted_b=load(B/"Matrices"/"IR_Feature_Evidence_Change_Log.csv")
accepted_d=load(D/"Results"/"Field_Dictionary.csv")
a={(normalize(x["Task"]),x["Feature"]):x for x in accepted_a}
b={(normalize(x["Task"]),x["Field"]):x for x in accepted_b}
d={(x["Task"],x["Field"]):x for x in accepted_d}
assert len(a)==len(b)==122 and a.keys()==b.keys() and len(d)==199
assert (len(a.keys() & d.keys()),len(a.keys()-d.keys()),len(d.keys()-a.keys()))==(97,25,102)
expected_counts={"ESSENTIAL_PREDICTOR":24,"CONDITIONAL_PREDICTOR":51,"OPTIONAL_PREDICTOR":1,
"REQUIRED_FOR_TARGET_VALIDITY":73,"GROUPING_OR_IDENTITY":31,"ACTUAL_OUTCOME":6,
"POST_PRODUCTION_ANALYTICS_ONLY":10,"SCIENTIFICALLY_UNRESOLVED":3}
assert Counter(x["Scientific class"] for x in accepted_d)==expected_counts
assert Counter(x["Updated grade"] for x in accepted_b)=={"B":45,"C":51,"D":24,"Identity":2}
snap=json.loads((A/"01_Contract_Inventory"/"contract_snapshot.json").read_text(encoding="utf-8"))
assert snap["commit"]=="ed695e04336cbccdaef822e29a670ea9217214d1"
pinned={}
for t,payload in zip(tasks,[t for p in snap["domain"]["processes"] for t in p["tasks"]],strict=True):
    ds=payload["dataset_contract"]
    pinned[t[1]]=ds
facts={code:row for row in psv(ROOT/"Scripts"/"task_findings.psv",9) for code in [row[0]]}
min_review={(names[c],field):(verdict,note) for c,field,verdict,note in psv(ROOT/"Scripts"/"minimal_review.psv",4)}
d_only={
"planned_charge_fe_fraction":("C","C04, C05","Same-basis elemental Fe fraction changes the predicted Fe available to partition or lose. Prior-lot assay is conditional."),
"planned_charge_temperature_c":("C","C04, C06","Initial sensible heat changes net furnace heat requirement. A precharge probe/estimate must be representative."),
"planned_cut_section_m2":("C","C07, C11","The cut-station area multiplies trim length and density to give planned crop mass."),
"planned_crop_geometry_mass_kg":("C","C07, C11","The deterministic ρAℓ transformation estimates scheduled recoverable crop under explicit geometry and density assumptions."),
"steel_grade_code":("C","C07, C08","Planned grade informs possible flow-stress and rolling schedule differences. Vendor grade code alone does not measure work."),
"net_payload_at_entry_kg":("C","B08, B11–B13","Positive compatible gross minus already-available tare measures exposure. The reported ALCHIMIA Weight does not verify it."),
"planned_operation_mode":("C","B07, C10","Active/duty mix changes handling loads. Logistics-crane results are an analogue and yard scope is unverified."),
"planned_cycles":("C","C10, C11","More productive cycles can change runtime and lifting work at fixed asset scope; grouped active-meter evidence is missing."),
"planned_lift_height_m":("C","C10, C11","Vertical displacement scales minimum gravitational work. Height alone does not establish electrical input.")
}
related=[
["EW","last_closed_heat_heel_estimate_t","planned_hot_heel_mass_t","Potential overlap; require release and opening-scope validation."],
["EW","slag_fe_reconciliation_kg","slag_metallic_fe_kg; slag_oxidized_fe_kg","One concept split into distinct phase components; do not join as equivalent names."],
["EW","actual_tap_mass_and_temperature","tapped_steel_mass_kg","D captures only one related quantity in this task; terms not equivalent."],
["EE","actual_tap_mass_and_temperature","actual_tap_temperature_c","D captures temperature separately; mass and timing require distinct trace."],
["EE","planned_charge_initial_temp_c","planned_charge_temperature_c","Conceptual alias candidate with different field names; confirm material and time basis."],
["RW","weighed_crop_cobble_reject_scale","crop_scrap_kg; cobble_scrap_kg; quality_reject_kg; reconciled_scale_kg","Four independent measured components. A multi-stream concept is not a standalone predictor."],
["SE","planned_lifts_and_lift_height","planned_cycles; planned_lift_height_m","Separate cycle and height units. A general productive cycle is not necessarily a lift."],
["SE","planned_equipment_mix_and_sorting_intensity","equipment_id; planned_operation_mode","Partial correspondence, no quantitative sorting-intensity equivalence."]
]
cls_predictors={"ESSENTIAL_PREDICTOR","CONDITIONAL_PREDICTOR","OPTIONAL_PREDICTOR"}
keys=list(d)+[x for x in a if x not in d]
evidence=[]; details=[]; links=[]; minimum=[]; gate_rows=[]
for k in keys:
    task,field=k
    drow=d.get(k,{})
    brow=b.get(k,{})
    arow=a.get(k,{})
    exact=next((f for f in pinned[task]["features"]+[pinned[task]["target"]["feature"]] if f["name"]==field),None)
    cls=drow.get("Scientific class","No D acquisition row")
    origin=(exact.get("origin","") if exact else "").lower()
    transform="Pinned deterministic derived field" if origin=="derived" else "Raw or source input" if exact else "Research input or control"
    if field in {"planned_crop_geometry_mass_kg","net_payload_at_entry_kg"}:
        transform="Research deterministic transform, conditional on eligible inputs"
    proc_role=exact.get("role","—") if exact else "—"
    proposal=cls in cls_predictors or arow.get("Role") in {"predictor","candidate predictor"}
    if cls in {"REQUIRED_FOR_TARGET_VALIDITY","ACTUAL_OUTCOME","GROUPING_OR_IDENTITY","POST_PRODUCTION_ANALYTICS_ONLY"}:
        proposal=False
    if not proposal and cls in {"REQUIRED_FOR_TARGET_VALIDITY","ACTUAL_OUTCOME","POST_PRODUCTION_ANALYTICS_ONLY","GROUPING_OR_IDENTITY"}:
        disp="ANALYTICS_ONLY"
        use={"REQUIRED_FOR_TARGET_VALIDITY":"Eligibility/verifier only","ACTUAL_OUTCOME":"Outcome only","POST_PRODUCTION_ANALYTICS_ONLY":"Post-production analytics only","GROUPING_OR_IDENTITY":"Group, identity or audit only"}[cls]
    elif cls=="SCIENTIFICALLY_UNRESOLVED":
        disp,use="RESEARCH_REQUIRED","Held pending scientific definition"
    elif proposal and not drow:
        disp,use="RESEARCH_REQUIRED","Evidence-only research lead; absent from D"
    elif proposal:
        disp="RETAIN_CONDITIONALLY" if exact else "PROPOSE_ADDITION"
        use="Prospective pre-cutoff predictor only"
        if field in {"gross_delivery_mass_kg","planned_utilization_pct","expected_scrap_contaminant_pct"}:
            disp,use="RESEARCH_REQUIRED","Hold unverified scientific assumptions"
    else:
        disp,use="ANALYTICS_ONLY","Outcome, validation or operational context only"
    if k in min_review and min_review[k][0]=="HOLD_UNRESOLVED":
        disp,use="PROPOSE_REDEFINITION","Held pending approved physical basis"
    prior=brow.get("Updated grade","")
    new=prior or (d_only.get(field,("D","",""))[0] if proposal else "Not graded · acquisition only")
    refs=brow.get("New evidence IDs","")
    mechanics=arow.get("Mechanism","") or drow.get("Definition","")
    empirical=brow.get("Empirical finding","No task-compatible paired physical outcomes available.")
    if proposal and not brow and field in d_only:
        _,refs,mechanics=d_only[field]
    if not refs:
        refs="D protocols and field dictionary"
    stage=drow.get("Stage",arow.get("Stage",""))
    availability=drow.get("Field availability",arow.get("Availability condition",""))
    method=drow.get("Measurement method",arow.get("Source or method","Not established"))
    unit=drow.get("Unit",arow.get("Unit",""))
    dependence=arow.get("Factory dependence","Confirm site scope, method and codebooks before transfer.")
    leakage=arow.get("Leakage risk / measurement issue","No late readings, revisions or outcome-derived fields in the forecast snapshot.")
    if cls=="POST_PRODUCTION_ANALYTICS_ONLY" or stage in {"POST","DUR","post_production"}:
        leakage="Outcome/diagnostic only. Exclude from pre-cutoff predictors. "+leakage
    missing=drow.get("Missing consequence","No D intake specification. Do not assume predictor can be acquired.")
    status="A/B and D exact match" if arow and drow else "A/B feature only" if arow else "D acquisition only"
    research_review=min_review.get(k,("",""))[0]
    evidence.append([task,field,status,proc_role,cls,use,transform,unit,prior,new,refs,disp,stage,research_review])
    details.append([task,field,mechanics,empirical,method,availability,dependence,leakage,missing,
                    brow.get("Remaining uncertainty",drow.get("Validation and uncertainty","Unverified at plant level.")),arow.get("Source anchor","")])
    if drow:
        links.append([task,field,stage,cls,drow["Acquisition tier"],drow["Contract mapping"],proc_role,transform,
                      "Yes" if arow else "No",use,disp,research_review,unit,drow["Suggested source"],drow["Responsible role"]])
        if drow["Acquisition tier"]=="Minimal":
            pick,why=min_review.get(k,("",
              "Obtain this verification, identity or outcome component under the selected protocol. Local audited equivalent evidence can replace a collection method, not the requirement."
              if cls not in cls_predictors else "Requires a qualified pre-cutoff field and local relevance audit."))
            purpose=pick or ("OUTCOME" if cls=="ACTUAL_OUTCOME" else "IDENTITY_OR_METADATA" if cls=="GROUPING_OR_IDENTITY"
               else "TARGET_VERIFICATION" if cls=="REQUIRED_FOR_TARGET_VALIDITY" else "HOLD_UNRESOLVED")
            if task=="EAF Waste" and field in {"other_unrecovered_fe_kg","dust_fe_kg","external_recovered_skull_fe_kg"}:
                why="Method-dependent stream: document independently verified absence or qualified alternative; unknown is never zero."
            minimum.append([task,field,stage,cls,purpose,why,method,unit,missing])
    if k in min_review:
        pick,why=min_review[k]
        gate_rows.append([task,field,pick,why,stage,unit,disp,availability])
assert len(evidence)==224 and len(links)==199 and len(minimum)==130
assert len(gate_rows)==len(min_review)
evcols=["Task","Field","Crosswalk","Pinned role","D acquisition class","Final research role","Transform type","Unit","Accepted B grade",
        "F evidence grade","Source IDs","Disposition","Intended stage","Minimal predictor review"]
detailcols=["Task","Field","Measurement or mechanism","Empirical evidence","Method","Availability proof","Factory dependency","Leakage","Missing implication","Uncertainty","Source anchor"]
linkcols=["Task","D field","Stage","D class","D tier","D-to-contract mapping","Pinned role","Transform type","A/B exact record","Use","Disposition","Minimum predictor review","Unit","Potential source","Reviewer role"]
mincols=["Task","Field","Stage","D class","Final requirement","Necessity or qualified equivalent","Collection method","Unit","Missing implication"]
counts=[]
for t in tasks:
    task=t[1]
    rows=[r for r in minimum if r[0]==task]
    assert int(len(rows))=={"EW":25,"EE":19,"RW":23,"RE":22,"SW":23,"SE":18}[t[0]]
    counts.append([task,len(rows),sum(r[4]=="CORE_IF_VERIFIED" for r in rows),
                   sum(r[4] in {"TARGET_VERIFICATION","OUTCOME"} for r in rows),sum(r[4]=="IDENTITY_OR_METADATA" for r in rows),
                   t[9],t[10],t[6]])
overview=["Task","D initial acquisition fields","F core candidate fields (conditional on verification)","Target/verification rows","Identity/metadata rows","Initial acquisition profile","Extended profile","Prediction cutoff"]
provspec=json.loads((D/"Scripts"/"workbook_inputs.json").read_text(encoding="utf-8"))
ptab=next(s for p,tabs in provspec for s in tabs if s["name"]=="Provenance")
controls=[]
for p in ptab["headers"]:
    role="Evidence capture; excluded from predictors"
    purpose=("Replay observed, recorded and first release times with version." if p.endswith("_at") else
     "Preserve stable factory-local join keys and vintages." if p.endswith("_id") or "version" in p else
     "Capture field-level source, scope and quality evidence.")
    controls.append([p,role,purpose])
books=[
["Matrices/IR_Final_Scientific_Feature_Evidence_Matrix.xlsx",[
 sh("Evidence","Consolidated scientific evidence and role decisions",evcols,evidence,[24,43,24,15,33,41,39,15,17,24,26,28,24,27]),
 sh("Mechanism and Timing","Feature mechanisms, measurements and timing",detailcols,details,[22,44,62,59,55,58,47,61,57,56,55]),
 sh("Coverage","Source record counts and interpretation",["Evidence group","Count","Meaning"],
    [["A/B records",122,"Preserved accepted evidence grading. Equality is exact task and field name after task-label normalization."],
     ["D acquisition rows",199,"Independent evidence collection scope. Includes outcomes, validity and group metadata."],
     ["Exact matches",97,"No semantic equivalence is inferred from the join."],
     ["Evidence-only",25,"Retained hypotheses and field concepts without exact D match."],
     ["Acquisition-only",102,"New D requirements, mostly operational or measurement evidence."],
     ["Consolidated union",224,"Source-preserving crosswalk. No Grade A promotions."],["D-only candidate assessments",9,"Provisional mechanism-based C, with no new paired physical observations."]],
    [29,15,100])]],
["Matrices/IR_Acquisition_to_Predictor_Mapping.xlsx",[
 sh("D Acquisitions","199 acquisition fields and permitted scientific roles",linkcols,links,[22,43,15,31,19,38,15,31,15,41,30,28,17,36,34]),
 sh("Related Concepts","Nonexact proposed relationships, not synonym merges",["Task","A/B field","D field or fields","Decision"],
    [[names[r[0]],*r[1:]] for r in related],[22,51,63,80]),
 sh("Provenance Controls","Template provenance fields outside the 199-field count",["Control field","Forecaster role","Evidence purpose"],controls,[38,49,82])]],
["Matrices/IR_Final_Minimal_Predictor_Sets.xlsx",[
 sh("Six Task Summary","Minimum acquisition scope and narrower predictor review",overview,counts,[24,24,30,26,25,56,55,64]),
 sh("Acquisition Minimum","Why each of the 130 acquisition fields is requested",mincols,minimum,[22,40,14,32,31,77,62,17,52]),
 sh("Predictor Decision","Core, route, method and site conditional predictors",["Task","Field","Review","Rationale","Stage","Unit","Disposition","Cutoff evidence"],gate_rows,[22,43,29,76,15,17,29,58])]]
]
dump("Consolidated_Feature_Evidence.csv",evcols,evidence)
dump("Acquisition_Predictor_Crosswalk.csv",linkcols,links)
dump("Minimal_Acquisition_Review.csv",mincols,minimum)

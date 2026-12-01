"""Compile task specifications, field dictionaries, collection tabs and readiness gates."""
import csv
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/"Scripts"
PARENT=ROOT.parent
A=PARENT/"IR-R-A"/"Iron_Manufacturing_Data_Research"
snapshot=json.loads((A/"01_Contract_Inventory"/"contract_snapshot.json").read_text(encoding="utf-8"))
assert snapshot["commit"]=="ed695e04336cbccdaef822e29a670ea9217214d1"
def rows(name,width):
    for line in (SCRIPTS/name).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        r=line.split("|")
        assert len(r)==width,(name,len(r),r)
        yield r

tasks={r[0]:r for r in rows("task_specifications.psv",12)}
classes={
"V":"REQUIRED_FOR_TARGET_VALIDITY","P":"ESSENTIAL_PREDICTOR","C":"CONDITIONAL_PREDICTOR",
"O":"OPTIONAL_PREDICTOR","G":"GROUPING_OR_IDENTITY","Y":"ACTUAL_OUTCOME",
"A":"POST_PRODUCTION_ANALYTICS_ONLY","U":"SCIENTIFICALLY_UNRESOLVED"}
efforts={"R":"Routinely available","X":"Available through system export","S":"Requires manual recording",
"M":"Requires additional measurement","L":"Requires laboratory analysis","I":"Requires new instrumentation",
"C":"Requires scientific clarification","U":"Unknown"}
importance={"V":"Essential","P":"Essential","C":"Conditional","O":"Optional",
"G":"Essential","Y":"Essential","A":"Research-only","U":"High-value"}
fields=[]
for name in ["eaf_fields.psv","rebar_fields.psv","scrap_fields.psv"]:
    fields+=list(rows(name,14))

production={}
contracts=[t["dataset_contract"] for process in snapshot["domain"]["processes"] for t in process["tasks"]]
for code,contract in zip(tasks,contracts,strict=True):
    all_fields=contract["features"]+[contract["target"]["feature"]]
    production[code]={f["name"]:f for f in all_fields}

for code,t in tasks.items():
    event,group,asset=t[2:5]
    shared=[
      ["factory_id","pseudonym","text","G","X","Stable factory-local namespace","Assign approved outbound pseudonym; store reversible map only at owner","Factory data governance","Data steward","Never reuse across factories or include actual company ID in share","Cannot isolate sites"],
      [event,"pseudonym","text","G","X","Unique task event identifier at approved grain","Issue stable factory-local event key, preserving legitimate detail multiplicity","Event/MES or ticket ledger","Process data steward","Composite key includes factory and event; check siblings and revision policy","Cannot link event or evaluate independent groups"],
      [group,"pseudonym","text","G","X","Primary operational grouping key","Export plant-local group key and written grouping semantics","MES, order or supplier master","Process data steward","Preserve group across time; add hierarchy via Detail Records where needed","Grouped validation not possible"],
      [asset,"pseudonym","text","G","X","Equipment or collection boundary identifier","Export versioned pseudonym from asset register","Asset or yard master","Asset steward","Use stable ID and add detailed point tags through Detail Records","Equipment scope and transfer unclear"],
      ["prediction_cutoff_at","ISO 8601 with offset","datetime","V","S","Exact frozen prediction cutoff","Record witnessed process instant and written rule","Time-synchronized event ledger","Process authority","Offset required. Document accepted event clock, clock error and revision","Cannot prove pre-outcome availability"],
      ["plan_snapshot_id","pseudonym","text","V","X","Version of approved plan or entry receipt as of cutoff","Record immutable source version and availability evidence","Plan revision or ticket ledger","Planning or intake owner","No latest-only mutable exports","Cannot replay the forecast view"],
    ]
    if code=="SW":
        shared.append(["vehicle_or_shipment_id","pseudonym","text","G","X","Plant-local vehicle or shipment key","Create stable pseudonym, distinguish loaded receipt from shipment lines","Weighbridge and manifest","Weighbridge supervisor","Record relation cardinality, prevent raw plate exposure","Tare and repeated lines cannot be audited"])
    for field,unit,dtype,cls,eff,definition,method,source,owner,valid,missing in shared:
        fields.append([code,"PRE",field,unit,dtype,cls,"M",eff,definition,method,source,owner,valid,missing])
    fields.append([code,"POST","outcome_first_available_at","ISO 8601 with offset","datetime","V","M","X",
      "First release time of the approved outcome","Retain earlier available version and later correction publication times",
      "Released target audit ledger","QA release owner","Not a substitute for observation time. Historical feature eligibility requires a strictly earlier release.","No safe historical feature or split replay"])
    fields.append([code,"POST","target_scope_method_version","code","text","V","M","S",
      "Approved target units, boundary and release method version","Reference signed measurement SOP and allocation or disposition rules",
      "Process owner method register","Method owner","Require scope, named owner, edit history and accepted uncertainty","Comparability not established"])

keys={(r[0],r[2]) for r in fields}
assert len(keys)==len(fields)
for code, pfields in production.items():
    for name,f in pfields.items():
        if (code,name) in keys:
            continue
        timing=f["availability"]
        stage="POST" if timing=="post_production" else "DUR" if timing in {"during_production","in_production"} else "PRE"
        origin=f["origin"]
        role=f["role"]
        cls="G" if role in {"identifier","timestamp","metadata"} else "A" if stage!="PRE" else "C"
        if stage=="PRE" and name in {"expected_scrap_contaminant_pct","planned_utilization_pct"}:
            cls="U"
        deriv=f.get("derived_from",[])
        eff="C" if deriv or cls=="U" else "X" if role in {"timestamp","identifier","metadata"} else "U"
        method=("Recompute from frozen original-unit dependencies: "+", ".join(deriv)+". Copy exact pinned transform only after source audit." if deriv
                else "Retrieve the original version from the pinned source system or confirm a qualified local equivalent.")
        dtype={"float":"decimal","integer":"integer","datetime":"datetime","boolean":"boolean"}.get(f["data_type"],"text")
        fields.append([code,stage,name,f["unit"] or "code",dtype,cls,"E",eff,f["description"],method,
         f.get("source_system") or ("Derived Research View" if deriv else "Confirm the plant source"),tasks[code][-1],
         "Scientific inclusion is conditional. Check bounds, version, units and released availability. No post-event updates in PRE.",
         "Audit this contract mapping separately; do not impute missing evidence."])

def stage_label(stage):
    return {"PRE":"Frozen before or at cutoff","DUR":"During event. Analysis only until release.","POST":"Observed or released after cutoff"}[stage]
def importance_of(code,stage,name,cls):
    if cls=="G" and name in {tasks[code][2],tasks[code][3],"factory_id","plan_snapshot_id",tasks[code][4]}:
        return "Essential"
    if stage=="PRE" and name in {"planned_utilization_pct","planned_billet_entry_temp_c","verified_tare_known_at_entry_kg","planned_charge_fe_fraction"}:
        return "High-value"
    return importance[cls]
def pmap(code,name):
    hit=production[code].get(name)
    if not hit: return "Proposed research addition"
    if name=="gross_delivery_mass_kg" or name=="metallic_waste_loss_t":
        return "Exact pinned field; semantics unresolved"
    return "Exact pinned field"

fields.sort(key=lambda r:(list(tasks).index(r[0]),["PRE","DUR","POST"].index(r[1]),r[6]!="M"))
columns=["Task","Stage","Field","Unit","Data type","Scientific class","Acquisition tier","Effort","Scientific importance","Contract mapping",
         "Definition","Measurement method","Suggested source","Responsible role","Validation and uncertainty","Missing consequence","Field availability"]
def row_view(r):
    code,stage,name,unit,dtype,cls,tier,eff,definition,method,source,owner,valid,missing=r
    eligibility=("Capture source item, observed_at and first_available_at. Eligible only when observed and available by the frozen cutoff."
                 if stage=="PRE" else "Capture event observation and first verified release clocks. Outcome or diagnostic only.")
    return [tasks[code][1],stage,name,unit,dtype,classes[cls],"Minimal" if tier=="M" else "Extended",efforts[eff],
            importance_of(code,stage,name,cls),pmap(code,name),definition,method,source,owner,valid,missing,eligibility]
dictionary=[row_view(r) for r in fields]
assert len(set((r[0],r[2]) for r in dictionary))==len(dictionary)
width=[21,11,43,24,15,32,16,31,20,32,52,58,38,33,60,48,52]
def sheet(name,title,headers,data,widths,**extra):
    assert len(headers)==len(widths) and all(len(r)==len(headers) for r in data),name
    return {"name":name,"title":title,"headers":headers,"rows":data,"widths":widths,**extra}
def export_csv(name,headers,data):
    with (ROOT/"Results"/name).open("w",encoding="utf-8",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(headers)
        writer.writerows(data)
export_csv("Field_Dictionary.csv",columns,dictionary)
task_headers=["Task","Event grain","Prediction cutoff","Physical target scope","Canonical research target","Initial tranche","Subsequent tranche","Approval owner"]
overview_rows=[[t[1],*t[5:]] for t in tasks.values()]
overview=sheet("Task Guide","Event boundaries and acquisition sequence",task_headers,overview_rows,[22,50,66,66,36,55,55,38])
meta=[
["Purpose","Blank event/stage acquisition templates and linked measurement/provenance tables. No factory observations are supplied."],
["Start","Review Task Guide and the corresponding field dictionary. Complete minimal rows first. Store extended fields only when available and justified."],
["Join","One event-wide row per stage, keyed by factory plus event ID. Repeated items, meter intervals, register identifiers and assays belong in Detail Records."],
["Codes","Store factory-local steel grades, supplier groups and equipment codes as text. No universal lists or forced numeric coding."],
["Timestamps","Store ISO 8601 text with offset, for example 2025-01-15T08:00:00+02:00. Preserve observed time and first approved availability independently."],
["Blank versus zero","Blank means missing or unaudited. A true zero requires appropriate inspection, scope and method evidence. Below detection and commercial deduction require explicit method flags."],
["Units","Use the dictionary unit in each named column. Preserve source units, observed value and any normalized conversion provenance. Reject ambiguous conversions."],
["Raw observations","Capture field-level metadata in Provenance and all repeated measurement, clock, version and uncertainty detail in Detail Records. Stage tabs remain unfilled on delivery."],
["Sample rows","The Illustrative Examples tab uses placeholders only. Exclude it from any intake or experiment."],
["Research versus contract","A research field may have a different boundary or unit. Confirm approved mapping before attempting import into the pinned contract."],
["Controls","Keep original source immutable. Gate release of target or predictor on independent review. These templates do not approve training."],
]
guidance=sheet("Readme","Instructions for factory collection",["Topic","Instructions"],meta,[25,112])
def schema_book(path,minimal):
    tabs=[guidance,overview]
    for code,t in tasks.items():
        subset=[row_view(r) for r in fields if r[0]==code and (not minimal or r[6]=="M")]
        tabs.append(sheet(code+" Fields",t[1]+" field dictionary",columns,subset,width))
    return [path,tabs]
minimal=schema_book("Matrices/IR_Six_Task_Minimal_Training_Schemas.xlsx",True)
extended=schema_book("Matrices/IR_Six_Task_Extended_Training_Schemas.xlsx",False)
priority_rows=[]
for row in dictionary:
    effort=row[7]
    tranche="Initial" if row[6]=="Minimal" else "Subsequent"
    cost="Existing export or record" if effort in {"Routinely available","Available through system export"} else "Site-dependent incremental effort"
    if effort=="Requires scientific clarification": cost="Resolve before funding new capture"
    priority_rows.append([row[0],row[2],row[1],row[8],effort,tranche,cost,row[12],row[13],row[14],row[15]])
priority=["Matrices/IR_Field_Acquisition_Priority_Matrix.xlsx",[overview,sheet("Acquisition Priority","Field-level collection effort and scientific importance",
  ["Task","Field","Stage","Importance","Effort","Tranche","Cost posture","Factory source","Owner","Measurement gate","If absent"],
  priority_rows,[23,43,14,23,32,15,40,38,34,61,50])]]
def raw(name,title,head,types,wide=None):
    return sheet(name,title,head,[],wide or [24 if i<2 else 27 for i in range(len(head))],kind="entry",types=types)
templates=[guidance,overview]
for code,t in tasks.items():
    for stage in ["PRE","DUR","POST"]:
        records=[r for r in fields if r[0]==code and r[1]==stage and r[2] not in {"factory_id",t[2]}]
        headers=["factory_id",t[2]]+[r[2] for r in records]
        formats=["text","text"]+[r[4] for r in records]
        templates.append(raw(code+" "+stage,t[1]+" — "+stage_label(stage),headers,formats))
provenance=["factory_id","task_code","event_id","stage","field_name","source_item_id","value_version","source_system","source_unit","observed_at",
            "recorded_at","first_available_at","release_at","measurement_method_version","device_or_scale_id","calibration_ref","quality_state",
            "uncertainty_value","uncertainty_unit","uncertainty_basis","approval_ref","revision_reason"]
templates.append(raw("Provenance","Field provenance and availability record",provenance,
                     ["decimal" if n=="uncertainty_value" else "text" for n in provenance]))
detail=["factory_id","task_code","event_id","detail_id","detail_kind","stream_or_meter_role","asset_or_stream_id","interval_start_iso",
        "interval_end_iso","field_name","measured_or_planned_value","unit","quality_state","moisture_or_chemistry_basis","source_item_id",
        "allocation_fraction","unallocated_residual","approval_ref","notes"]
templates.append(raw("Detail Records","Repeated streams, inspection lines and meter intervals",detail,
                     ["decimal" if n in {"measured_or_planned_value","allocation_fraction","unallocated_residual"} else "text" for n in detail]))
example_rows=[
["ILLUSTRATIVE PLACEHOLDER ONLY",code,phase,"DEMO_EVENT_"+code,example,"<value from approved source>","Example identifies where to record the field. No measured example supplied."]
for code,pre,post in [("EW","planned_scrap_mass_t","unrecovered_elemental_fe_kg"),("EE","target_tap_temp_c","total_electrical_energy_kwh"),
  ("RW","planned_crop_length_mm","total_rolling_waste_kg"),("RE","planned_reduction_and_pass_schedule","total_electrical_energy_kwh"),
  ("SW","scrap_grade_code","total_contaminant_kg"),("SE","planned_cycles","total_electrical_energy_kwh")]
for phase,example in [("PRE",pre),("POST",post)]]
templates.append(sheet("Illustrative Examples","Examples excluded from all observation intake",["Label","Task","Stage","Fictional key","Field","Placeholder","Note"],
                       example_rows,[36,16,15,25,40,39,65]))
for code,t in tasks.items():
    subset=[row_view(r) for r in fields if r[0]==code]
    templates.append(sheet(code+" Dictionary",t[1]+" collection field reference",columns,subset,width))
collection=["Matrices/IR_Industrial_Data_Collection_Templates.xlsx",templates]
readiness=[
["EW","Conditional engineering Fe closure","Approved Fe/recovery basis with paired charge, tap, slag/dust and heel records; signed nonmetal separation","Before charge plus frozen approved recipe and prior heel release","Independent heats and furnace/grade/charge regimes; related heats grouped","Matched assays, scale calibration, signed closure residual and release timestamps"],
["EE","Conditional engineering thermal envelope","Active transformer and authorized dedusting scope verified with heat window","Before first charge, frozen plan with clock and units","Independent furnace/heat campaigns, different mixes and fan regimes","Active registers, multiplier, synchronization, coverage and approved overlap allocation"],
["RW","Conditional planned crop estimation","Separate actual crop, cobble, rejects, scale and authorized returns by lot","Before first billet enters reheating, inputs and pass/cut plan frozen","Independent orders/lots and line, grade and product regimes","Qualified component scales, scale wet/dry evidence, WIP and exclusive paths"],
["RE","Conditional drive engineering estimate","Measured active drive, reheat auxiliaries and pump electricity aligned per lot","Before charging, immutable lot, pass and workload plan","Independent campaign blocks, assets and duty regimes","Shared meter allocation, idle/export handling and full energy coverage"],
["SW","Descriptive recorded proxy only","Weight/tare semantics and physical independent components confirmed, no commercial label substitution","After verified entry, before unload/inspect, stable declared field vintage","Independent receipt grain and supplier/mode blocks with B multiplicity formally resolved if B used","Inspection methods, zero reason, release clock, site namespace and physical weight trace"],
["SE","Conditional lift/duty engineering estimate","Approved lot-attributed active electricity for included operating assets","Before first included task, frozen lot asset plan","Independent processing lots, asset and job regimes plus overlap evidence","Productive/idle interval coverage, meter topology and allocation closure"],
]
gates=[]
for code,mode,target,cutoff,cov,measure in readiness:
    for goal,status,evidence in [
        ("Descriptive analysis","Conditional; approved observations only",f"{measure}. Preserve unknown states, distinct groups and source units."),
        ("Engineering estimation","Conditional" if code!="SW" else "Measurement bookkeeping only",f"{mode}. Require input provenance and uncertainty and disclose assumptions."),
        ("Limited research feasibility experiment","Not ready for training",f"{target}. Cutoff proof: {cutoff}. Coverage: {cov}."),
        ("Protected evaluation","Unavailable until independent review",f"{cov}. Verify eligible labels, signed release times, local permissions, factory/time isolation, frozen selection and predeclared metrics and safe fallback."),
        ("Current training decision","Not ready for training",f"{measure}. Do not infer readiness from completion of the template.")
     ]:
        gates.append([tasks[code][1],goal,status,evidence,measure,tasks[code][-1],"Signed semantic, metrology, data-use and evaluation approval for this task"])
exit_book=["Matrices/IR_Collection_Mode_Exit_Criteria.xlsx",[sheet("Readiness Gates","Collection-mode exit gates by task",["Task","Decision level","Current status","Proof required","Measurement gate","Decision owner","Release record"],gates,[24,33,34,82,66,42,45])]]
spec=[minimal,extended,collection,priority,exit_book]
(SCRIPTS/"workbook_inputs.json").write_text(json.dumps(spec,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
print(f"{len(tasks)} tasks, {len(fields)} dictionary fields, {sum(r[6]=='M' for r in fields)} minimal fields, {sum(s.get('kind')=='entry' for s in templates)} blank entry sheets")

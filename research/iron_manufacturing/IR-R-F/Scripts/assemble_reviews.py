"""Generate the contract-review, roadmap and categorical readiness tables."""
from assemble_consolidation import ROOT, tasks, names, psv, sh, dump, pinned, facts, gate_rows, minimum, books, byname
import json

contract_records=psv(ROOT/"Scripts"/"contract_recommendations.psv",16)
rootpath="src/taqamind/domains/iron_manufacturing/"
old_url="https://github.com/mohamed-zizo-sketch/TaqaMind/blob/ed695e04336cbccdaef822e29a670ea9217214d1/"
source_rows=[]; impact_rows=[]; mapped=[]
for r in contract_records:
    ident,scope,cls,path,field,existing,proposed,proof,uncert,units,measure,migrate,val,featurefit,regression,phase=r
    codes=scope.split()
    tasknames=" / ".join(names[c] for c in codes)
    cutoffs=" ".join(f"{c}: {byname[names[c]][6]}" for c in codes)
    source_rows.append([ident,tasknames,cls,field,existing,proposed,units,cutoffs,measure,proof,uncert,old_url+rootpath+path])
    impact_rows.append([ident,tasknames,migrate,val,featurefit,featurefit if ident in {"CR01","CR02","CR05","CR06","CR11"} else
                        "No new family. Revalidate scoped preprocessor and pinned artifact eligibility if semantics change.",regression,phase])
    typ="Evidence, acquisition or policy gate" if cls!="NO_CHANGE_REQUIRED" else "Preserve existing semantics"
    mapped.append([ident,tasknames,phase,typ,"Deferred under current authorization","Collect and review evidence. Do not mutate a pinned scope or compatible behavior.",proof])
books.append(["Matrices/IR_Proposed_Contract_Changes.xlsx",[
 sh("Scientific Proposals","Pinned contract observations and proposed research changes",
    ["ID","Affected task","Classification","Exact pinned field or concept","Existing semantics","Proposed semantics","Units",
     "Prediction cutoff","Measurement requirement","Evidence","Uncertainty","Source anchor"],source_rows,[15,38,36,50,62,68,25,88,61,33,53,58]),
 sh("Validation and Migration","Compatibility, migration and regression requirements",
    ["ID","Affected task","Compatibility and migration","Validation impact","Feature engineering","Model and preprocessing review","Required regression coverage","Recommended phase"],
    impact_rows,[15,39,71,66,65,60,73,48])]])
core=[
["CIR-IRON-001","EW RW EE RE SE","WP10 mandatory sector integration","Published feature engineering still blocks absent dependencies; conditional for partial schema.","Only approved optional dependencies may yield explicit nullable output/skip and audited warning. Required absence stays blocking.","WP07 feature_engineer.py:425; CIR record"],
["CIR-IRON-002","EW EE RW RE SW SE","WP10 mandatory sector integration","Cross-dimensional unit gap is nonblocking if approved Iron mapper remains; mapper retirement is blocked.","Keep strict sector conversion while validating explicit alias support. Never coerce time/power/apparent power to active energy or unknown ton to metric.","WP07 UnitConverter; CIR record"],
["CIR-IRON-003","SW plus long paths","WP10 mandatory sector integration","Default long-path environment remains a software issue, separate from scientific readiness.","Coordinate Windows atomic storage regression. Short scratch paths are engineering workaround only.","WP07 _json_store.py:63 and CIR repro"],
["CIR-IRON-004","EE RE SE; SW advisory","WP12 Energy scientific requirement","Energy WP05 callback refusal remains documented. Coalescing and local timezone are scientific choices before shared implementation.","Preserve callback refusal. Defer replacement pending SDR-IRON-01; local hour stays separate and versioned if SDR-IRON-02 approved.","WP07 row_local.py; IR-R04; SDR-IRON-01/02"],
["CIR-IRON-005","EW EE RW RE SW SE","WP10 mandatory sector integration","WP07 now exposes authoritative active comparison. Lifecycle enforcement and sector wiring are still gates.","Require WP08 current authority/idempotent transition and WP10 adapter. No caller-supplied comparison or protected reread.","WP07 Active comparison and lifecycle boundary"],
["RF-N01","EW EE RW RE SW SE","Factory-specific configuration","Stage enum, target confirmation, manifests, protected proof and coverage already exist.","Use existing capabilities. Keep uncertainty, method and first release timestamp in reviewed sidecars. No duplicate CIR.","WP07 and D protocols"],
["RF-N02","SW","Deferred scientific research","Row-local declarations are insufficient for history across rows, and site timing remains unverified.","Validate sector-side approved event/release joins first. Evaluate shared proposal only with confirmed reuse and independently reviewed gap.","B18 and D as-of protocol"],
["RF-N03","EW EE RW RE SW SE","Data acquisition dependency","No paired scientifically approved outcome and pre-cutoff features. Software results cannot remove this gate.","Provenance-led collection, signed local scope and permissions, no automatic readiness uplift.","A through D evidence"],
["RF-N04","EW EE RW RE SW SE","Future Business Analytics","Candidate KPI semantics, denominators and aggregation must be governed.","Document definitions and required signs/coverage. Keep metrics descriptive under approved scope.","F KPI catalog"],
["RF-N05","EW EE RW RE SW SE","Future Operations Research","Decision variables and feasible envelopes need site/safety sign-off.","Document feasible constraints and validated objective only. Associations are hypothesis inputs.","F OR principles"],
["RF-N06","EW EE RW RE SW SE","Deferred scientific research","IR-R-E deferred. Neither accepted labels nor approved independent split exists.","Keep fitted experiments and any plant claims parked until separately authorized.","F conditional feasibility plan"],
]
for i,scope,phase,issue,gate,source in core:
    mapped.append([i,scope,phase,issue,"Planning only in F",gate,source])
books.append(["Matrices/IR_WP10_WP11_WP12_Integration_Matrix.xlsx",[
 sh("Roadmap Mapping","Separate engineering and scientific ownership gates",
    ["ID","Task scope","Primary integration slot","Blocker type or current state","Current authorization","Required action and gate","Evidence"],
    mapped,[17,42,52,69,31,75,52])]])
base_bycode={
"EW":("TARGET_REDEFINITION_REVIEW","MECHANISM_SUPPORTED_LOCAL_DATA_ABSENT","ILLUSTRATIVE_FE_BALANCE","No signed Fe/recovery target or matched heat records.","Paired elemental balances and independent closure/recovery audit."),
"EE":("DEFINED_SCOPE_UNCONFIRMED","MECHANISM_SUPPORTED_LOCAL_DATA_ABSENT","CONDITIONAL_THERMAL_ESTIMATE","No synchronized combined transformer and dedusting observations.","Clocked frozen plan plus aligned feeder logs and approved allocation."),
"RW":("COMPONENT_METHOD_UNCONFIRMED","LAB_AND_INDUSTRIAL_ANALOGUES","PLANNED_CROP_COMPONENT_ONLY","No approved mass, dry/wet scale and independent lots.","Independent weighed streams, WIP/recovery and frozen cut plan."),
"RE":("DEFINED_SCOPE_UNCONFIRMED","ANALOGUE_AND_SUBPROCESS_EVIDENCE","CONDITIONAL_DRIVE_COMPONENT_ONLY","No lot-attributed drive, reheat auxiliaries and pumps data.","Aligned meter, pass and lot plan with idle/export policy."),
"SW":("TARGET_SEMANTICS_UNRESOLVED","DESCRIPTIVE_PROXY_ASSOCIATIONS_ONLY","MEASUREMENT_RECONCILIATION_ONLY","Unknown Weight, method, release and effective independent receipt grain.","Author clarification plus consented local receipt with scale/tare/QC trace."),
"SE":("DEFINED_SCOPE_UNCONFIRMED","EQUIPMENT_ANALOGUE_ONLY","LIFT_BOUND_AND_DUTY_ESTIMATE_ONLY","No tagged processing lots with actual attributed meter energy.","Matched dispatch/meter windows, duty, overlap and shared load closure.")}
read=[]; summary=[]
for code,task,*_ in tasks:
    target,feature,physics,why,remove=base_bycode[code]
    sw="ENGINEERING_ACCEPTED_WP10_NOT_INTEGRATED" if code in {"EW","RW","SW"} else "CONTRACT_PRESENT_WP05_RUNTIME_CALLBACK_BLOCKED"
    measures=[
      ("Software readiness",sw,"Engineering evidence is accepted at the pinned scope. Authority and callback limitations remain.","Coordinate authorized WP10 through Core lifecycle and all relevant regression gates."),
      ("Target definition confidence",target,why,remove),
      ("Feature evidence confidence",feature,"Only mechanism, analogous studies or proxy evidence supports hypotheses.","Collect local scoped, released inputs and paired valid outcomes."),
      ("Measurement readiness","PROTOCOL_DRAFT_NO_LOCAL_VALIDATION",why,remove),
      ("Dataset compatibility","CONDITIONAL_RECORDED_PROXY_ONLY" if code=="SW" else "NO_COMPATIBLE_MEASURED_DATASET",why,remove),
      ("Predictor availability","PRE_CUTOFF_POLICY_NO_LOCAL_PROOF","Factory time/version replay is missing.","Verify observed and first available time, original unit and frozen vintage for each predictor."),
      ("Physical modeling feasibility",physics,"Scenarios or a component only, without local predictive validation.",remove),
      ("Supervised experimental eligibility","DEFERRED_NOT_ELIGIBLE",why,"Meet task scientific gates, independent group and rights coverage, and obtain separate IR-R-E authorization."),
      ("Protected evaluation eligibility","NOT_ELIGIBLE_NO_AUTHORIZED_EXPERIMENT","No validated and frozen candidate or eligible independent partition.","Authorized held scope, validation-only selection and Core protected scope with frozen evidence."),
      ("Industrial deployment readiness","COLLECTION_MODE_ONLY","No validated accuracy, scientific approval or release authority.","Independent scientific, engineering and lifecycle review after protected evidence and authorized acceptance."),
    ]
    read.extend([task,*m] for m in measures)
    summary.append([task,sw,target,feature,measures[3][1],measures[4][1],measures[5][1],physics,measures[7][1],measures[8][1],measures[9][1],why,remove])
books.append(["Matrices/IR_Final_Scientific_Readiness_Matrix.xlsx",[
 sh("Six Decisions","Categorical readiness across ten distinct axes",
    ["Task","Software","Target","Features","Measurement","Dataset","Predictor availability","Physical feasibility","Supervised","Protected evaluation","Deployment","Main blocker","Required evidence"],
    summary,[23,47,40,44,40,42,40,44,38,42,30,66,70]),
 sh("Evidence Gates","Blockers and evidence by readiness axis",["Task","Axis","Status","Current blocker or evidence","Condition to advance"],read,[23,34,51,70,85])]])
assert len(books)==6 and len(read)==60
dump("Readiness_Gates.csv",["Task","Axis","Status","Blocker","Condition to advance"],read)
dump("Roadmap_Mapping.csv",["ID","Task","Slot","State","Authorization","Gate","Evidence"],mapped)
(ROOT/"Scripts"/"workbook_inputs.json").write_text(json.dumps(books,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def write_science():
    output=["# Final six-task scientific specifications",
     "Accepted software behavior, observational findings and scientific proposals are kept distinct. Exact existing definitions below are read from Checkpoint A's audited contract snapshot at the pinned production reference. All six targets remain **unconfirmed**.",
     "The [feature evidence matrix](../Matrices/IR_Final_Scientific_Feature_Evidence_Matrix.xlsx) supplies mechanism, method, units, timing, confounding and source mappings for potential individual predictors. The [minimal sets workbook](../Matrices/IR_Final_Minimal_Predictor_Sets.xlsx) distinguishes the core comparison design from accepted acquisition controls."]
    for code,task,event,group,asset,grain,cutoff,bound,target,first,ext,owner in tasks:
        ds=pinned[task]
        d=ds["target"]
        prior=d["feature"]
        definition=d["definition"]
        rec=facts[code]
        review=[r for r in gate_rows if r[0]==task]
        essential=[r[1] for r in review if r[2]=="CORE_IF_VERIFIED"]
        condition=[f"`{r[1]}` ({r[2].lower().replace('_',' ')})" for r in review if r[2]!="CORE_IF_VERIFIED"]
        technical=[f["name"] for f in ds["features"] if f.get("origin")=="derived"]
        data_num=sum(r[0]==task for r in minimum)
        output.extend([f"## {task}",
         rec[1],
         f"**Existing target.** `{prior['name']}` in `{prior['unit']}`. {definition['definition']} Included items are {', '.join(definition['included_components'])}. Exclusions are {', '.join(definition['excluded_components'])}. Factory confirmation remains `{d['confirmation']['status']}`.",
         f"**Proposed target and boundary.** `{target}`. {bound}",
         f"**Grain and cutoff.** {grain}. {cutoff}",
         f"**Pre-event comparison design.** Core candidates pending validation are {', '.join('`'+x+'`' for x in essential)}. Additional review decisions are {', '.join(condition) or 'documented in the mapping'}. {rec[7]}",
         f"**Acquisition and identity.** {data_num} fields in the accepted acquisition minimum. Preserve factory-local `{event}`, `{group}`, `{asset}`, source timing and immutable plan versions. D identifiers may be proposed control fields rather than exact production features. {first}. {ext}. Responsible review includes {owner}.",
         f"**Measured outcome and derived fields.** Use independently scoped, measured and released outcomes. Pinned derived predictors are {', '.join(technical) or 'none'}. Do not substitute their estimates for labels. {rec[2]}",
         f"**Empirical evidence and unresolved assumptions.** {rec[3]} {rec[4]}",
         f"**Baseline, selection and evaluation.** {rec[5]} {rec[6]} Apply train-only preprocessing, validation-only ranking and frozen evaluation.",
         f"**Readiness and practical first action.** Collection mode only, with IR-R-E deferred. {rec[8]}"])
    (ROOT/"Reports"/"IR_Final_Six_Task_Scientific_Specifications.md").write_text("\n\n".join(output)+"\n",encoding="utf-8")
write_science()
print("Six matrix workbooks", [len(tabs) for _,tabs in books], "scientific readiness axes",len(read))

"""Build the auditable row tables underlying the three Checkpoint B workbooks."""
from pathlib import Path
import pandas as pd
import json

from alchimia_analysis import ROOT,A
old=pd.read_csv(A/"03_Feature_Evidence"/"IR_Feature_Evidence_Rows.csv",dtype=str,keep_default_na=False)
assert len(old)==122 and not old.duplicated(["Task","Feature"]).any()
lit={
"EAF Waste":"B01, B09, B19","EAF Energy":"B02, B03, B16, B19","Rebar Waste":"B04, B05, B20",
"Rebar Energy":"B05, B06, B20","Scrap Waste":"B08, B11–B13, B18","Scrap Energy":"B07, B16"}
direct={
"scrap_delivery_id":("A/B/C ID. A/C unique in export. B has 1,241 repeat-excess rows.","Keep as source identifier. Independent observation count is unknown."),
"supplier_group_id":("A/B/C Supplier. Counts 37/296/130. Codes are plant-local.","Group metadata only. Verify coding stability and independent groups."),
"entry_ts":("EntryDate exists in A and C. B only has ExitDate.","Parse local source time only. Verify event vs administrative clock and timezone."),
"supplier_code":("A/B/C Supplier. Within-plant prevalence and supplier × grade profiles vary.","Coded proxies differ in mix and inspection. Group association is descriptive."),
"scrap_grade_code":("A/B/C ScrapType. Counts 11/12/15, plant-local. B varies within some IDs.","Pre-inspection declaration vs post-inspection regrade unresolved."),
"gross_delivery_mass_kg":("A/B/C Weight in kg. Truck Pearson B 0.169 and C 0.176. C rail −0.248.","Gross, tare, net, deduction adjustment and posting time are unknown."),
"warehouse_zone":("Warehouse in A and B only. C has no such column.","Final routing may reflect inspection. Retrieve immutable pre-inspection assignment."),
"transport_mode":("Transport in B (Boat/Truck) and C (Rail car/Truck) only. A has no mode.","Declared route may be eligible. Mode-specific grain and scales need verification."),
"delivery_mass_metric_ton":("A/B/C Weight divided by 1,000 is a mathematical identity.","Underlying weight basis remains UNKNOWN."),
"entry_hour_of_day":("Computed descriptively on EntryDate in A/C only; B has no entry hour.","Source zone and clock definition unconfirmed. Use no UTC or local-shift inference."),
"total_contaminant_kg":("A/B/C Soil + Water + Other in kg as recorded component sum. Zero shares 26.32%, 8.77%, 1.78%.","Outcome mapping remains conditional on method, moisture, zeros and settlement."),
"verified_tare_known_at_entry_kg":("No independent tare field in any deposit.","Only immutable tare observations known at cutoff may be used."),
"prior_supplier_grade_contaminant_ratio":("No result-available timestamp in any deposit. No valid feature built.","Require strictly earlier first-available outcome and approved denominator, with corrections replayed as-of."),
"pre_unload_visual_quality":("D2.1 reports differing inspection protocols; export lacks a validated pre-unload score.","Record when available and keep source inspection outcome separate."),
}
essential={
"EAF Waste":{"furnace_id","steel_grade_code","planned_scrap_mass_t","planned_dri_mass_t","planned_tap_mass_t","planned_charge_mix_mass_by_grade"},
"EAF Energy":{"furnace_id","steel_grade_code","planned_scrap_mass_t","planned_dri_mass_t","target_tap_temp_c","planned_duration_hr","planned_charge_mix_mass_by_grade"},
"Rebar Waste":{"mill_line_id","steel_grade_code","rebar_diameter_mm","planned_input_billet_mass_t","planned_billet_count","planned_billet_geometry","planned_crop_length_mm"},
"Rebar Energy":{"mill_line_id","planned_billet_mass_t","target_rebar_diameter_mm","planned_duration_hr","planned_reduction_and_pass_schedule"},
"Scrap Waste":{"supplier_code","scrap_grade_code","gross_delivery_mass_kg"},
"Scrap Energy":{"planned_scrap_mass_t","planned_equipment_mix_and_sorting_intensity","planned_duration_hr"},
}
outcomes=[
("EAF Waste","actual_input_Fe_by_stream","kg Fe","Matched charge scale and lab Fe fraction","Metallurgy and LIMS","High","Required actual outcome"),
("EAF Waste","opening_closing_heel_Fe","kg Fe","Inventory protocol, starting and closing heat","Metallurgy and MES","High","Required actual outcome"),
("EAF Waste","slag_dust_Fe_and_recovered_skull","kg Fe","Weigh streams and assay Fe by component","LIMS and waste ledger","High","Required actual outcome"),
("Rebar Waste","weighed_scale_dry_and_wet","kg","Verified bins and moisture basis with lot linkage","QA and scale ledger","High","Required actual outcome"),
("Rebar Waste","crop_cobble_reject_and_return_masses","kg","Separately weigh tagged streams, verify no overlap","Scale ledger and MES","Medium","Required actual outcome"),
("EAF Energy","transformer_and_dedusting_active_kWh","kWh","Two synchronized meters over tap-to-tap heat","Electrical historian","High","Required actual outcome"),
("Rebar Energy","drives_aux_pumps_active_kWh","kWh","Synchronized active submetering and explicit allocations","Electrical historian","High","Required actual outcome"),
("Scrap Energy","crane_shear_baler_active_kWh","kWh","Meter or approved allocation by yard batch","Electrical historian and dispatch","High","Required actual outcome"),
("Scrap Waste","raw_Weight_tare_and_final_adjusted_mass","kg","Preserve entry weighing, timestamped tare and final settlement separately","Weighbridge and settlement ledger","Medium","Scientifically unresolved field"),
("Scrap Waste","soil_water_other_method_and_masses","kg + category","Independent component receipt and method code, record inspected status","Inspection system","High","Required actual outcome"),
("Scrap Waste","outcome_first_available_at","timestamp","Append-only post-inspection and correction publication times","Inspection audit log","Medium","Grouping or identity field"),
]
change=[]; full=[]; collect=[]
for _, row in old.iterrows():
    t,f,role,grade=row[["Task","Feature","Role","Evidence grade"]]
    evidence=lit[t]
    current=grade
    empirical="No directly inspected task-compatible paired industrial outcomes."
    uncertainty=row["Measurement uncertainty"]
    reason="Retained pending direct site validation and cutoff evidence."
    disposition=row.Disposition
    support=row["Dataset support"]
    if f in direct and t=="Scrap Waste":
        support,uncertainty=direct[f]
        empirical=support
        reason="Reconciled to individual source schemas, timing and descriptive strata."
        if f=="scrap_grade_code":
            current="C"
            reason="Downgraded from B because recorded grade may be a later regrade and codebooks are plant-local."
        if f=="entry_hour_of_day":
            disposition="RESEARCH_FURTHER"
        if role not in {"identifier","metadata","timestamp","target"} and f not in {"delivery_mass_metric_ton","entry_hour_of_day"}:
            disposition="RETAIN_CONDITIONALLY" if row.Status=="Existing" else disposition
    if role in {"identifier","metadata","timestamp"}:
        disposition="IDENTITY_OR_GROUP_ONLY"
        reason+=" Keep out of predictor rankings."
    if grade=="Identity":
        evidence="B17, "+evidence
        reason="Deterministic dimensional identity. Kept outside empirical grades."
    if "post_production" in row.Stage and role!="target":
        disposition="POST_PRODUCTION_ANALYTICS_ONLY"
    if f in {"planned_billet_geometry","planned_crop_length_mm","rebar_diameter_mm","planned_reduction_and_pass_schedule",
             "finishing_roll_groove_tonnage_age_t","planned_mill_speed_mps"} and t.startswith("Rebar"):
        evidence="B05, B20"+(", B06" if t=="Rebar Energy" else "")
    if f in {"target_reheat_temp_c","planned_reheat_residence_min","planned_billet_entry_temp_c"}:
        evidence="B04, B05, B20"
    if f in {"planned_hot_heel_mass_t","last_closed_heat_heel_estimate_t","slag_fe_reconciliation_kg"}:
        evidence="B01, B19"
    if t=="Scrap Energy" and f in {"planned_lifts_and_lift_height","planned_handling_route_length_m"}:
        evidence="B07, B17"
    if f in {"rated_kw","planned_utilization_pct","theoretical_nameplate_energy_kwh"}:
        evidence="B17, "+evidence
        uncertainty+=" Nameplate × duration × factor is an engineering envelope."
    if role in {"identifier","metadata","timestamp"}:
        category="Grouping or identity field"
    elif role=="target":
        category="Required actual outcome"
    elif disposition=="POST_PRODUCTION_ANALYTICS_ONLY":
        category="Post-production analytics-only field"
    elif f in essential[t] and f!="gross_delivery_mass_kg":
        category="Essential predictor"
    elif f=="gross_delivery_mass_kg" or current=="D":
        category="Scientifically unresolved field"
    elif current in ("B","C","Identity"):
        category="Conditional predictor" if current not in ("Identity",) else "Optional predictor"
    else:
        category="Optional predictor"
    missing={
      "Essential predictor":"Core mechanism or scope missing. Document alternatives and do not assert minimum readiness.",
      "Required actual outcome":"Target cannot be verified for this event.",
      "Grouping or identity field":"Event linkage, split integrity or cutoff auditing may fail.",
      "Scientifically unresolved field":"Hold or redefine field after measurement and availability audit.",
      "Conditional predictor":"Omit pending timing or method verification and document resulting coverage.",
      "Optional predictor":"Omit from minimum set.",
      "Post-production analytics-only field":"Less reconciliation detail. Keep as an outcome-only gap.",
    }[category]
    effort="High" if role in {"target","validation"} or row.Stage=="post_production" or any(x in f for x in ["tare","moisture","heel","scale"]) else "Medium" if role in {"predictor","candidate predictor"} else "Low to medium"
    collect.append([t,f,category,row.Definition,row.Unit,row.Stage,row["Source or method"],row["Source or method"],
                    effort,row.Mechanism,missing,"Minimum" if category in {"Essential predictor","Required actual outcome","Grouping or identity field"} or f=="gross_delivery_mass_kg" else "Extended/conditional",
                    "Capture actual availability and original version alongside event time."])
    change.append([t,f,row.Status,role,grade,current,reason,evidence,empirical,uncertainty,row.Disposition,disposition])
    full.append([t,f,row.Target,row.Status,role,row.Definition,row.Unit,row.Stage,row.Required,row["Missing policy"],row.Dependencies,
                 row.Mechanism,row.Controllability,row["Availability condition"],row["Source or method"],row["Expected direction"],
                 row["Nonlinearity and interactions"],row.Confounders,row["Leakage risk / measurement issue"],row["Factory dependence"],support])
for task,f,u,method,system,effort,category in outcomes:
    outcome_timing="After event closure" if category!="Scientifically unresolved field" else "Entry through settlement, separate vintages"
    collect.append([task,f,category,method,u,outcome_timing,method,system,effort,"Protect target boundary or historical availability.",
                    "Target or timing cannot be reconciled without it.","Minimum","Record source and independent calibration."])

change_headers=["Task","Field","Status","Role","Previous grade","Updated grade","Reason","New evidence IDs","Empirical finding","Remaining uncertainty","Previous disposition","Updated disposition"]
pd.DataFrame(change,columns=change_headers).to_csv(ROOT/"Matrices"/"IR_Feature_Evidence_Change_Log.csv",index=False)
pd.DataFrame(collect,columns=["Task","Field","Category","Physical definition","Unit","Availability","Measurement method","Factory source",
                            "Collection difficulty","Scientific justification","Consequence if unavailable","Tier","Collection instruction"]).to_csv(ROOT/"Results"/"Factory_Requirements_Rows.csv",index=False)
cutoff=[
["Before arrival","Supplier, declared grade or declared mode","from ASN/versioned manifest","conditional","Use only if event join and original publication timestamp precede cutoff."],
["At entry","ID","A/B/C ID","group only","Verify receipt identity and line multiplicity. Exclude as a predictor."],
["At entry","Supplier","A/B/C Supplier","conditional","Identity may proxy mix. Split by intended supplier generalization and avoid future-known codes."],
["At entry","EntryDate","A/C only","conditional","Use true entry event and publication times. No timezone mapping assumed."],
["At entry","Weight","A/B/C Weight","unresolved","Prove mass basis and that the exact value precedes inspection and cutoff."],
["At entry","ScrapType","A/B/C ScrapType","unresolved","Only declared grade visible before cutoff. Final regrade is an outcome."],
["At entry","Transport","B/C only","conditional","Use declared mode when frozen. Verify mode-specific grain. Plant A unavailable."],
["Before unloading","Warehouse","A/B only","conditional","Only immutable planned assignment can enter. Outcome-informed routing leaks."],
["Before unloading","Historical supplier quality","Not buildable from deposits","conditional","Earlier outcome with observed posted and quality-approved time strictly before cutoff."],
["Before inspection","Contaminants previous reports","None per current receipt","exclude","Current receipt components are unavailable and are terms of the target proxy."],
["After inspection","Soil, Water, Other","A/B/C","outcome only","Record component method flags, dry/wet basis and publication timestamp."],
["After inspection","Recorded component sum or ratio","Derived","outcome only","Target terms and ratio would leak. Ratio requires strictly positive and verified weight basis."],
["At exit","ExitDate or Difference","Exit A/B/C; Difference A/C","exclude","Use process audit only. Exit-derived duration is future at proposed cutoff."],
["At exit","Tare measured on exit","No distinct tare column","exclude","Allow only a separately verified, already available pre-cutoff tare estimate with flagged method."],
["After settlement","Commercial adjustment or revised mass","Unresolved","exclude","Retain separate ledger and version history. Never substitute this for an entry predictor."],
]
def sh(name,title,headers,rows,widths):
    assert all(len(r)==len(headers) for r in rows),name
    return dict(name=name,title=title,headers=headers,rows=rows,widths=widths)
overview=[
["Data scope","Independent descriptive exploration; all grade assignments remain provisional."],
["Grade A","Strong mechanism and relevant empirical evidence. No grade A assigned."],
["Grade B","Credible mechanism with partial empirical evidence."],
["Grade C","Literature-backed or exploratory hypothesis requiring field verification."],
["Grade D","Unverified engineering assumption, proxy or non-predictive field."],
["Identity","Deterministic calculation tracked outside empirical grades."],
["Sources","Evidence IDs resolve in IR_Literature_Evidence_Traceability.csv. Draft proposals leave the pinned contracts intact."],
]
coverage=[
["EAF Waste","Heat/asset/charge, grade, campaigns, normal and upset operation","Reconcile heel, slag/dust and recovery flags"],
["EAF Energy","Feeder, operating and maintenance contexts, season, grade and furnace","Resolve overlapping extraction attribution and interval clocks"],
["Rebar Waste","Product size, steel grade, billet geometry, line and campaign","Retain separate waste categories and zero causes"],
["Rebar Energy","Lane and grade, drive/auxiliary/pump and concurrently running lots","Confirm meter tags and work-in-process boundary"],
["Scrap Waste","Plant-local supplier and grade, mode, turnover, inspection method and period","Hold out time and relevant supplier/transport strata. Track independent lot coverage"],
["Scrap Energy","Equipment deployment, routing, mass, idle and active duty, overlapping batches","Require synchronized event and feeder logs"],
]
orders=[
["Matrices/IR_Prediction_Cutoff_and_Leakage_Matrix.xlsx",
 [sh("Field Timing","Scrap Waste forecast cutoff and leakage",["Stage","Field","Source presence","Use status","Scientific gate"],cutoff,[23,37,33,20,78]),
  sh("As Of Rule","Historical supplier quality eligibility",["Condition","Rule"],[
      ["Cutoff","Freeze just after verified entry registration and available weighing and before unloading or inspection."],
      ["Strict time","prior_event_time < cutoff AND first_available_at < cutoff. Record timezones and event ordering."],
      ["Versioned outcomes","Use only the latest approved version published before cutoff, never a later correction."],
      ["Entity isolation","Plant-local supplier and grade namespace. Exclude current receipt and all related lines/IDs."],
      ["Window and rate","Only prior eligible outcomes, positive comparable denominator, and documented history coverage."],
      ["Unavailable","Leave absent. Do not substitute ExitDate, use unknown times, or use entry ordering as proof of availability."]
  ],[24,105])]],
["Matrices/IR_Scientific_Feature_Evidence_Matrix_V2.xlsx",
 [sh("Evidence Review","Scientific feature evidence changes",change_headers,change,[18,42,14,20,17,17,61,24,60,62,28,30]),
  sh("Field Detail","Feature definitions and boundaries",["Task","Field","Contract target","Status","Role","Definition","Unit","Stage","Required","Missing policy","Dependencies","Mechanism","Controllability","Availability","Source or method","Expected direction","Interactions","Confounders","Leakage","Factory dependence","Dataset support"],full,[18,41,40,16,18,48,16,23,13,22,40,47,23,46,32,43,42,42,44,40,51]),
  sh("Criteria","Review and grade interpretation",["Term","Meaning"],overview,[25,100])]],
["Matrices/IR_Preliminary_Factory_Training_Data_Requirements.xlsx",
 [sh("Field Requirements","Preliminary six-task factory collection specification",["Task","Field","Class","Physical definition","Unit","Stage","Measurement protocol","Factory source","Collection difficulty","Scientific justification","Consequence if unavailable","Tier","Collection instruction"],collect,[18,42,31,49,16,28,44,37,22,47,48,24,58]),
  sh("Coverage","Coverage required for future factory studies",["Task","Coverage across contexts","Verification priority"],coverage,[21,64,71])]],
]
(ROOT/"Scripts"/"workbook_inputs.json").write_text(json.dumps(orders,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
print("Matrix rows",len(change),"Factory fields",len(collect), "Grades",pd.Series([row[5] for row in change]).value_counts().to_dict())

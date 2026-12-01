"""Assemble inventory, catalog, diagnostics and workbook input from checkpoint evidence."""
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMIT_URL = "https://github.com/mohamed-zizo-sketch/TaqaMind/blob/"
def read(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8-sig"))
def put(rel, text):
    (ROOT / rel).write_text(text.rstrip() + "\n", encoding="utf-8")
def csv_write(rel, headers, data):
    with (ROOT / rel).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        writer.writerows(data)
def safe(x):
    return str(x if x not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")
def table(headers, table_rows):
    return "| " + " | ".join(headers) + " |\n|" + " --- |" * len(headers) + "\n" + "\n".join(
        "| " + " | ".join(map(safe, row)) + " |" for row in table_rows)
def join(items):
    return ", ".join(items) if items else "—"
def constraint(f):
    return ", ".join(f"{key}={value}" for key, value in (f.get("constraints") or {}).items() if value is not None and
                     (not key.endswith("_inclusive") or (f["constraints"][key.replace("_inclusive","")] is not None))) or "—"

snapshot = read("01_Contract_Inventory/contract_snapshot.json")
profile = read("08_EDA/profile_results.json")
archives = read("08_EDA/depi_archive_audit.json")
review = read("03_Feature_Evidence/evidence_assessments.json")
catalog = read("07_Dataset_Manifests/catalog_assessments.json")
with (ROOT / "05_Literature/IR_Literature_References.csv").open(encoding="utf-8", newline="") as stream:
    literature = list(csv.reader(stream))[1:]
with (ROOT / "08_EDA/IR_Data_Quality_Metrics.csv").open(encoding="utf-8", newline="") as stream:
    metrics = list(csv.DictReader(stream))

TASK_LABELS = ["EAF Waste", "EAF Energy", "Rebar Waste", "Rebar Energy", "Scrap Waste", "Scrap Energy"]
task_pairs = [(p, t) for p in snapshot["domain"]["processes"] for t in p["tasks"]]
task_by_label = dict(zip(TASK_LABELS, task_pairs))
assert len(task_pairs) == 6
LIT = {"EAF Waste":"L01, L05, L16","EAF Energy":"L01–L04, L06, L07",
       "Rebar Waste":"L09, L10, L15","Rebar Energy":"L08, L09, L14, L15",
       "Scrap Waste":"L11, L12 and ALCHIMIA A/B/C records","Scrap Energy":"L13, L14"}
SOURCE = "src/taqamind/domains/iron_manufacturing/"
PATHS = {"EAF Waste":"processes/eaf_meltshop.py","Rebar Waste":"processes/rebar_hot_rolling.py",
         "Scrap Waste":"processes/scrap_yard_reception.py"}
CLASSES = {
    "A": "Strong physical mechanism and relevant empirical evidence",
    "B": "Credible industrial mechanism with partial empirical evidence",
    "C": "Literature-supported hypothesis requiring industrial clarification",
    "D": "Unverified engineering or proxy assumption",
    "E": "Scientifically unsuitable at the prediction cutoff"
}
redundant = {"planned_input_billet_mass_kg", "delivery_mass_metric_ton", "is_multi_slit_flag", "planned_total_metallic_charge_t"}
leakage = {"warehouse_zone","gross_delivery_mass_kg","expected_scrap_contaminant_pct","planned_tap_mass_t",
           "planned_utilization_pct","planned_duration_hr","entry_hour_of_day","scrap_grade_code"}
target_mechanisms = {
    "EAF Waste": "Measure net metallic loss by reconciling Fe-bearing inputs, tapped steel, inventories and recoverability.",
    "EAF Energy": "Integrate transformer and dedicated extraction active kWh across the same heat.",
    "Rebar Waste": "Aggregate independently captured crop, cobble, reject and reconciled scale masses per campaign lot.",
    "Rebar Energy": "Integrate drives, furnace electrical auxiliaries and cooling pumps on the same lot boundary.",
    "Scrap Waste": "Record separately measured or estimated soil, water and other kg at unloading.",
    "Scrap Energy": "Allocate active kWh from included yard equipment to the processing batch."
}
target_checks = {
    "EAF Waste":"Gross charge-to-tap difference confounds Fe loss with nonmetal, heel and slag/dust composition.",
    "EAF Energy":"Synchronize heat/feeder boundaries. Combined feeder kWh was unavailable in acquired data.",
    "Rebar Waste":"Moisture, work in process, recovery classification and overlapping bins need reconciliation.",
    "Rebar Energy":"Document pump and auxiliary point list, shared loads, idle electricity and lot allocations.",
    "Scrap Waste":"Physical weighing and commercial deductions need distinct flags and methods.",
    "Scrap Energy":"Confirm site equipment scope and concurrent-batch allocation before aggregating."
}
candidate_actions = {
    "EAF Waste":"Confirm Fe balance and heel/skull credits with metallurgy.",
    "EAF Energy":"Request aligned transformer and dedusting kWh plus frozen heat plans.",
    "Rebar Waste":"Reconcile separately weighed waste streams and saleable returns by lot.",
    "Rebar Energy":"Audit feeder topology and request synchronized mill meter and lot plans.",
    "Scrap Waste":"Clarify Plant A/C labels and weighbridge sequence with publishers.",
    "Scrap Energy":"Confirm feeder allocation and yard equipment dispatch logs."
}
map_scrap = {
    "scrap_delivery_id":("ID","Conditional unique delivery grain"),
    "supplier_group_id":("Supplier","Pseudonyms group within the source plant only"),
    "entry_ts":("EntryDate","Timezone and entry completeness must be confirmed"),
    "supplier_code":("Supplier","Verify identifier contract and anonymous code stability"),
    "scrap_grade_code":("ScrapType","Verify pre-inspection declaration and grade dictionary"),
    "gross_delivery_mass_kg":("Weight","Requires proof of entry-available gross/tare meaning"),
    "warehouse_zone":("Warehouse","Use only if assigned before inspection"),
    "transport_mode":("Transport","Truck subset for C. Verify mode of A"),
    "delivery_mass_metric_ton":("Weight","Derive after Weight verification by kg / 1000"),
    "entry_hour_of_day":("EntryDate","Derive UTC hour after confirming timezone"),
    "total_contaminant_kg":("Soil + Water + Other","Post-inspection label. Ask how components were measured or estimated"),
}
feature_rows, task_rows, proposed_rows, current_counts = [], [], [], {}
inventory = ["# Iron contract and feature inventory",
    f"Source commit `{snapshot['commit']}`. The [runtime snapshot](contract_snapshot.json) records complete contract definitions, all aliases, feature constraints, source-system metadata, declared versions and unit conversions. It was generated from the six in-memory contracts with default target confirmation.",
    "Waste entry points are `pipeline.py`, `services/training_service.py` and `services/prediction_service.py`. The service prepares registered inputs, compares permitted candidates on validation, evaluates the selected candidate and predicts at the contract cutoff. Iron promotion remains gated by authorized Core comparison. Energy uses `IronEnergyPipelineService.ingest_and_prepare`, `train_and_evaluate` and `predict`. Shared Core owns data registry, split and model lifecycle services.",
    "Declared business, grouping and time fields are preserved below. Both pipelines default to group-temporal when they have time and groups. Treat campaign/order or supplier grouping as deployment-specific. Interleaved groups can fail strict chronology even when valid industrial events exist. The Waste model catalog contains dummy median, Historical Rate, Ridge, Elastic Net, Random Forest, HistGradientBoosting and optional XGBoost, with a gated zero-heavy candidate when configured. Energy defaults to dummy, Historical Rate, Ridge and HistGradientBoosting. This checkpoint assessed evidence and ran no training.",
    "The Historical Rate model uses the ratio of measured target sums to eligible positive denominator sums, then applies the rate to the prediction-time denominator. The contract's separately declared rate unit/multiplier is listed for each task. Verify denominator timing and positivity before comparing deployments. For Energy the common denominator is the nameplate envelope, not measured throughput or thermal energy. The current fallback uses 100% utilization when missing, with the WP05 unverified-callback blocker retained as an engineering limitation.",
    "Per-process engineering constraints are collected below. Waste validators also check the positive planned EAF scrap plus DRI mass, rebar waste versus converted input mass and scrap contaminant mass versus delivery mass. Current EAF 115% and rebar 100% checks act as sanity guards under their implemented conditions. Field constraints and validators do not establish industrial safety or acceptance thresholds.",
    "The scientific registers track heel/crediting, mill scale and recovered products, entry/tare, Cairo time, group-temporal concurrency, utilization and industrial sanity thresholds in ASM-IRON-01–10. SDR-IRON-01 covers the utilization fallback and SDR-IRON-02 covers UTC vs plant-local shift. CIR-IRON-001–005 document optional derived dependencies, industrial units, Windows paths, coalescing/timezone and promotion authority."]
feature_headers = ["Task","Target","Feature","Status","Definition","Unit","Role","Stage","Required","Missing policy",
                   "Dependencies","Mechanism","Controllability","Availability condition","Source or method","Literature",
                   "Dataset support","Expected direction","Nonlinearity and interactions","Confounders","Leakage risk / measurement issue",
                   "Measurement uncertainty","Factory dependence","Evidence grade","Classification","Disposition","Source anchor"]
for label, (process, task) in task_by_label.items():
    ds = task["dataset_contract"]
    target = ds["target"]
    tf = target["feature"]
    df = target["definition"]
    rate = target["derived_rate"]
    energy = "Energy" in label
    file = PATHS.get(label, "energy_contracts.py")
    url = COMMIT_URL + snapshot["commit"] + "/" + SOURCE + file
    available = [f for f in ds["features"] if f["role"] == "predictor"]
    current_counts[label] = len(available)
    required = sum(f["required"] and f["origin"] != "derived" for f in available)
    optional = sum(not f["required"] and f["origin"] != "derived" for f in available)
    derived = sum(f["origin"] == "derived" for f in available)
    task_rows.append([label, tf["name"], tf["unit"], df["granularity"], target["confirmation"]["status"],
                      required, optional, derived, rate["denominator"],
                      join(ds["business_keys"]), join(ds["grouping_columns"]), ds["time_column"], candidate_actions[label]])
    inventory.append(f"## {label}")
    inventory.append(f"**Task** `{task['task_id']}` and **dataset** `{ds['dataset_id']}` v{ds['version']}. "
                     f"**Target** `{tf['name']}`, {tf['unit']}, {target['confirmation']['status']}. "
                     f"**Observation grain** `{df['granularity']}`. **Cutoff** {ds['prediction_context']['description']} [Pinned source]({url})")
    inventory.append(f"{df['definition']} Measurement method is {df['measurement_method']} "
                     f"Included components are {join(df['included_components'])}. Excluded components are {join(df['excluded_components'])}. "
                     f"Target field validation is {constraint(tf)}. Confirmation note is {target['confirmation']['notes'] or 'factory evidence pending'}.")
    inventory.append(f"Business key `{join(ds['business_keys'])}`, grouping `{join(ds['grouping_columns'])}`, "
                     f"timestamp `{ds['time_column']}`. Historical denominator `{rate['denominator']}`. "
                     f"Derived rate `{rate['name']}` reports {rate['output_unit']} with multiplier {rate['multiplier']:g}.")
    inventory.append(table(["Field", "Description", "Type / unit", "Role / stage", "Origin", "Required / nullable", "Missing policy", "Dependencies", "Field bounds"],
        [[f["name"],f["description"],f['data_type'] + " / " + (f['unit'] or "—"), f['role'] + " / " + f['availability'],
          f["origin"],str(f["required"]) + " / " + str(f["nullable"]), f["missing_policy"], join(f["derived_from"]), constraint(f)]
          for f in ds["features"]]))
    for f in [*ds["features"], tf]:
        name, role = f["name"], f["role"]
        anchor = next((x for x in snapshot["anchors"].get(name, []) if x.startswith(SOURCE + file)), None)
        anchor = (COMMIT_URL + snapshot["commit"] + "/" + anchor) if anchor else url
        dataset_evidence = "No verified directly compatible rows"
        if label == "Scrap Waste" and name in map_scrap:
            raw, caution = map_scrap[name]
            dataset_evidence = f"ALCHIMIA A/C, conditional mapping to {raw}. {caution}."
        if label == "EAF Energy" and name in {"heat_id","target_tap_temp_c","planned_duration_hr","total_electrical_energy_kwh"}:
            dataset_evidence = "DEPI-ARC contains keys and actual process signals. Planned values and combined metered target are absent."
        if role == "predictor":
            key = "planned_scrap_mass_t__yard" if name == "planned_scrap_mass_t" and label == "Scrap Energy" else name
            e = review["current"][key]
            grade = e["grade"]; identity = grade == "A"
            classification = "Scientifically supported accounting identity" if identity else CLASSES[grade]
            if name in redundant:
                classification += ". Potentially redundant"
            if name in leakage:
                classification += ". Possible leakage or measurement problem"
            decision = "RETAIN" if grade == "A" else "RETAIN_CONDITIONALLY" if grade in ("B", "C") else "RESEARCH_FURTHER"
            mechanism, confounders, direction = e["mechanism"], e["interactions"], e["direction"]
            risk = e["risk"]
            when = "Known only when timestamped source value precedes cutoff. " + (risk if name in leakage else "")
            uncertainty = risk
            controls = "Planned operational setting" if name.startswith(("planned_","target_")) and f["origin"] != "derived" else "Derived or contextual"
        elif role == "target":
            grade, classification, decision = "C", "Unconfirmed label with physical mechanism", "RESEARCH_FURTHER"
            mechanism, confounders, risk = target_mechanisms[label], target_checks[label], "Outcome leakage if used as predictor"
            direction, when, uncertainty, controls = "Outcome", "Observed after event closure", target_checks[label], "Outcome"
        else:
            grade, classification, decision = "D", "Operational identifier or split field", "RETAIN_CONDITIONALLY"
            mechanism, confounders, risk = "Supports event linkage, chronological audit or group separation.", "Site namespace and late revisions.", "Exclude from predictor set. Validate uniqueness, chronology and provenance."
            direction, when, uncertainty, controls = "No physical direction", "Key or timestamp available by event cutoff", "Verify timestamp zone, duplicate correction and ID stability.", "Context only"
        feature_rows.append([label, tf["name"], name, "Existing", f["description"], f["unit"], role,
                             f["availability"], "Yes" if f["required"] else "No", f["missing_policy"], join(f["derived_from"]),
                             mechanism, controls, when, f["source_system"] or ("Derived from declared dependencies" if f["origin"] == "derived" else "Factory source to confirm"),
                             LIT[label], dataset_evidence, direction, "Possible under " + confounders[0].lower() + confounders[1:], confounders, risk,
                             uncertainty, "Site measurement and process practices need validation" if grade != "A" else "Arithmetic identity after unit confirmation",
                             ("Identity" if role == "predictor" and grade == "A" else grade), classification, decision, anchor])
for scope, name, unit, source, grade, mechanism in review["proposed"]:
    labels = [s for s in TASK_LABELS if s.startswith(scope[:-5])] if scope.endswith(" both") else [scope]
    for label in labels:
        tf = task_by_label[label][1]["dataset_contract"]["target"]["feature"]
        post = "POST_PRODUCTION_ANALYTICS_ONLY" in mechanism
        mechanism = mechanism.replace(" POST_PRODUCTION_ANALYTICS_ONLY.", "")
        direction = ("Greater planned lift work at fixed system efficiency" if "lifts" in name else
                     "Direction depends on mechanism and controls" if not post else "Outcome reconciliation")
        proposed_rows.append([label, tf["name"], name, "Proposed", mechanism, unit, "validation" if post else "candidate predictor",
                "post_production" if post else "conditional pre_production", "Research", "Missingness to assess", "Factory protocol",
                mechanism, "Context or controlled plan" if not post else "Outcome measurement",
                "Post-event only" if post else "Eligible after source timestamps and as-of-cutoff availability are verified", source, LIT[label],
                "No verified direct paired dataset", direction, mechanism,
                "Check grade, site, equipment and schedule jointly with the field", "Outcome timing" if post else "Revisions, late measurement and label overlap",
                "Confirm resolution, method, repeatability and synchronization", "Verify at each site",
                grade, CLASSES[grade], "POST_PRODUCTION_ANALYTICS_ONLY" if post else "PROPOSE_NEW_FEATURE", ""])
inventory.append("## Local verified unit conversion map")
inventory.append(table(["From", "To", "Factor"], [[x["from"],x["to"],x["factor"]] for x in snapshot["supported_conversions"]]))
inventory.append("These are Iron adapter conversions in the pinned source. The separate Core alias gap remains tracked under CIR-IRON-002. Full spellings and exact target bounds are in the snapshot.")
put("01_Contract_Inventory/IR_Contract_Feature_Inventory.md", "\n\n".join(inventory))

catalog_headers = ["Dataset ID","Title","Source URL","DOI","Authors","Publisher or institution","Year","Country","Process","Measurement origin",
                   "Observation grain","License","Lead disposition","Availability","Acquisition","Inspection","Compatibility","Relevant tasks",
                   "Target availability and meaning","Predictors and units","Limitations"]
aux_files = {a["dataset"]:a for a in archives}
raw_entries = profile["files"] + [{k:v for k,v in a.items() if k != "selected_tables"} for a in archives]
eda_files = {}
for x in profile["tables"]: eda_files.setdefault(x["dataset"], []).append(x)
date_by_id = {}
for row in metrics:
    if row["date_start"] and row["date_start"] != "NaT":
        date_by_id.setdefault(row["dataset"],[]).extend([row["date_start"],row["date_end"]])
license_link = "https://creativecommons.org/licenses/by/4.0/"
file_licenses = {row[0]:row[11] for row in catalog}
origin_kind = {
    "ALCHIMIA-A":"Real plant records", "ALCHIMIA-B":"Real plant records", "ALCHIMIA-C":"Real plant records",
    "UCI-851":"Real plant records", "DEPI-ARC":"Industrial-style, source provenance unverified",
    "DEPI-BLEND":"Literature parameters, limited chemistry reference and simulations", "DEPI-FLEX":"Synthetic simulation",
    "DOES":"Publisher-described scrap-sample measurements", "STEELDS":"Recorded images in simulated handling",
}
ids = {row[0]:row for row in catalog}
publisher_md5 = {"ALCHIMIA-A":"96eb5785844cbe7e99a77d11115edf57","ALCHIMIA-B":"f80f6526de5036f46bfca6d8f26ea933",
                 "ALCHIMIA-C":"5b0012cc053d117fcc55743d6a4c5980"}
for entry in raw_entries:
    dataset = entry["dataset"]
    entry["source"] = ids[dataset][2]
    entry["license"] = file_licenses[dataset]
    entry["acquisition_date_cairo"] = "2026-12-01" if ids[dataset][14] == "DOWNLOADED" else None
    entry["include_original_in_archive"] = ids[dataset][14] == "DOWNLOADED"
    if dataset in publisher_md5:
        path = ROOT / "06_Datasets_Raw" / dataset / entry["name"]
        observed = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
        assert observed == publisher_md5[dataset]
        entry["publisher_md5"] = observed
    if entry["include_original_in_archive"]:
        entry["license_url"] = license_link
        entry["archive_path"] = "06_Datasets_Raw/" + dataset + "/" + entry["name"]
    else:
        entry["archive_path"] = None
        entry["held_at"] = "Original file in separately supplied DEPI project"
distinct_rows = sum(row[13] in {"PUBLIC","PUBLIC_MIRROR"} and row[0] != "Z-UCI" for row in catalog)
stats = {
    "verified_publications_and_official_reports":len(literature),
    "verified_discovery_records":sum(row[12] != "INVALID_OR_UNAVAILABLE" for row in catalog),
    "verified_dataset_leads_excluding_article_only_and_probable_duplicate":sum(row[13] in {"PUBLIC","PUBLIC_MIRROR"} and row[0] != "Z-UCI" for row in catalog),
    "accessible_distinct_dataset_candidates_at_listing_or_mirror":distinct_rows,
    "acquired_this_checkpoint":sum(row[14] == "DOWNLOADED" for row in catalog),
    "inspected_including_preexisting":sum(row[15] in {"PROFILED","SELECTED_TABLES"} for row in catalog),
    "direct":sum(row[16] == "DIRECT" for row in catalog),
    "conditional":sum(row[16] == "CONDITIONAL" for row in catalog),
    "auxiliary_inspected":sum(row[16] == "AUXILIARY" for row in catalog),
    "current_predictors_by_task":current_counts,
}
catalog_rows = []
for row in catalog:
    dataset = row[0]
    obs = eda_files.get(dataset, [])
    files = [f for f in raw_entries if f["dataset"] == dataset]
    dates = date_by_id.get(dataset, [])
    if dataset == "UCI-851":
        dates = [m[k] for m in metrics if m["dataset"] == dataset and m["column"] == "date" for k in ("date_start","date_end")]
    if dataset.startswith("ALCHIMIA"):
        keys = "No plant ID field. A/B/C are separately deposited records. ID is a load key. Supplier codes are plant-local."
    elif dataset == "DEPI-ARC":
        keys = "key joins the seven tables at heat grain. Plant, furnace and production-order identifiers are unverified."
    else:
        keys = "No task-level grouping identifiers verified"
    rows_description = join([f"{x['file']}: {x['rows']} × {x['columns']}" for x in obs])
    if dataset in aux_files:
        rows_description = join([f"{Path(x['member']).name}: {x['rows']} × {len(x['columns'])}" for x in aux_files[dataset]["selected_tables"]
                                  if "/_internal_code/" not in x["member"]])
    catalog_rows.append(row + [origin_kind.get(dataset,"Unverified at row level"),
        rows_description if rows_description != "—" else "UNKNOWN",
        f"{min(dates)} to {max(dates)}" if dates else "UNKNOWN",
        keys, join([f"{f['name']} ({f['bytes']} bytes)" for f in files]) if files else "UNKNOWN",
        "Original included under CC BY 4.0" if row[14] == "DOWNLOADED" else "Original withheld from packet"])
csv_write("07_Dataset_Manifests/IR_Dataset_Catalog.csv", catalog_headers + ["Origin classification","Inspected observation and feature counts",
          "Observed time bounds","Factory/heat/batch/machine identifier coverage","File format and bytes","Redistribution treatment"], catalog_rows)
put("07_Dataset_Manifests/IR_Dataset_Manifest.json", json.dumps({
    "checkpoint":"IR-R-A", "date_cairo":"2026-12-01","pinned_sector_commit":snapshot["commit"],
    "approved_parent":snapshot["parent"],"wp05":"27cce635d6d7cf371c9bbb86ebe37f8153c8c913",
    "approved_patch_sha256":"cecceffaebd2c472f524ed739d9fcdd8786d283dc0416a58d2948427100f7a93",
    "counts":stats,
    "counting_rules":{"discovery_records":"Includes paper-only records and probable repackaging. Excludes unresolved IEEE record.",
          "accessible":"Public record or mirror exists, excluding probable repackaging. Uninspected files are explicitly labeled.",
          "acquired":"Original publisher bytes downloaded in this checkpoint. Pre-existing DEPI datasets counted only under inspected.",
          "inspection":"File content structurally profiled or selected ZIP member tables parsed. Metadata-only records excluded.",
          "candidates":"Direct and conditional are contract-grain assessments. Auxiliary count is limited to inspected datasets."},
    "files":raw_entries, "license_evidence":[{"id":r[0],"record":r[2],"license":r[11],"inspection":r[15]} for r in catalog]
},indent=2,ensure_ascii=False))

map_rows = []
for lead in ("ALCHIMIA-A", "ALCHIMIA-B", "ALCHIMIA-C"):
    columns = {r["column"] for r in metrics if r["dataset"] == lead}
    for name, (raw, condition) in map_scrap.items():
        status = "Potential transformation" if name in {"delivery_mass_metric_ton","entry_hour_of_day","total_contaminant_kg"} else "Conditional"
        if any(x not in columns for x in raw.split(" + ")):
            status = "Missing"
        map_rows.append([lead,"Scrap Waste",name,raw,status,condition])
map_rows.extend([
    ["UCI-851","All Energy","total_electrical_energy_kwh","Usage_kWh","Boundary mismatch","Facility 15-minute meter cannot be attributed to task events"],
    ["UCI-851","All Energy","planned_start_ts","date","Grain mismatch","Meter interval time cannot stand for a process plan"],
    ["DEPI-ARC","EAF Energy","heat_id","key","Conditional","Relational key, original producer and event semantics unverified"],
    ["DEPI-ARC","EAF Energy","total_electrical_energy_kwh","Active power; Arc heating start/end","Absent","Unknown units and meter coverage. Integration would be an assumption-dependent proxy"],
    ["DEPI-ARC","EAF Energy","target_tap_temp_c","Temperature","Leakage risk","Measured temperature differs from the scheduled recipe"],
    ["DEPI-ARC","EAF Waste","metallic_waste_loss_t","No paired input/output balance","Missing","Additives and temperature do not identify reconciled Fe loss"],
    ["DEPI-BLEND","EAF Waste","metallic_waste_loss_t","Materials yield parameters","Boundary mismatch","Scenario parameters cannot establish measured per-heat loss"],
    ["DEPI-FLEX","EAF Energy","total_electrical_energy_kwh","Synthetic baseline profile","Boundary mismatch","Computational reference values lack required factory meter provenance"],
])
status_by_task = {
    "EAF Waste":("TARGET_CONFIRMATION_REQUIRED","No measured reconciled Fe-loss label","DEPI-BLEND and literature","Heat balance and independent assays"),
    "EAF Energy":("DATA_COLLECTION_REQUIRED","No event-matched combined metering plus pre-event plans","DEPI-ARC, DEPI-FLEX, UCI and EAF publications","Per-heat meter boundaries and timing"),
    "Rebar Waste":("FEATURE_RESEARCH_REQUIRED","No measured lot waste stream components","Lab oxidation and hot rolling reference literature","Weighed categories, scale accounting and lot plans"),
    "Rebar Energy":("DATA_COLLECTION_REQUIRED","No lot-aligned rebar meter extract","Plate electricity and commercial roll-force studies","Main drives, auxiliary and pump kWh"),
    "Scrap Waste":("CONDITIONALLY_SUPPORTED","Weight, deduction and timestamp provenance remains open","ALCHIMIA A/C conditional and B auxiliary","Entry timestamp and method verification"),
    "Scrap Energy":("AUXILIARY_RESEARCH_ONLY","No metered handling-batch data or allocated feeder loads","Crane-cycle research and UCI context","Equipment dispatch and event meter tests"),
}
decision_rows = [[label, t["dataset_contract"]["target"]["feature"]["name"], *status_by_task[label], candidate_actions[label]]
                 for label,(p,t) in task_by_label.items()]

def sheet(name,title,headers,rows,widths):
    return {"name":name,"title":title,"headers":headers,"rows":rows,"widths":widths}
notes = [[k,v] for k,v in CLASSES.items()]
notes.extend([[ "Unit conversion identities", "Exact conversions are supported accounting identities with no separate predictive evidence grade."],
              ["C method", "Mechanism plausible or literature supported. Direct evidence, transfer and timing need verification."],
              ["Predictor counts", "Only role=predictor rows. Identifiers, metadata, timestamps and targets appear in the field review."],
              ["Evidence references", "Literature IDs resolve to the literature register in the evidence archive. Source anchors identify lines in the pinned implementation."]])
widths = [18,33,34,14,47,17,17,25,12,18,34,46,24,42,35,22,42,28,38,44,45,44,28,15,36,30,48]
def slim(rows, positions):
    return [[r[i] for i in positions] for r in rows]
focus = [0,1,2,3,6,7,23,24,25,11,20,16]
tech = [0,2,4,5,8,9,10,12,13,14,15,17,18,19,21,22,26]
workbooks = [
    ["03_Feature_Evidence/IR_Initial_Scientific_Feature_Evidence_Matrix.xlsx", [
      sheet("Six Tasks","Six contract targets and predictor coverage",
            ["Task","Target","Unit","Observation grain","Default confirmation","Required raw predictors","Optional raw predictors","Derived predictors",
             "Historical denominator","Business key","Group","Timestamp","Scientific next action"],task_rows,[16,32,15,27,18,18,18,16,31,24,24,24,43]),
      sheet("Field Review","Current field evidence", [feature_headers[i] for i in focus],slim(feature_rows,focus),[widths[i] for i in focus]),
      sheet("Field Details","Current field definitions and measurement", [feature_headers[i] for i in tech],slim(feature_rows,tech),[widths[i] for i in tech]),
      sheet("Research Candidates","Proposed fields for review",[feature_headers[i] for i in focus],slim(proposed_rows,focus),[widths[i] for i in focus]),
      sheet("Candidate Details","Measurement and provenance of proposed fields",[feature_headers[i] for i in tech],slim(proposed_rows,tech),[widths[i] for i in tech]),
      sheet("Evidence Criteria","Evidence grading and decision vocabulary",["Grade or term","Meaning"],notes,[26,86]),
    ]],
    ["09_Compatibility_Assessment/IR_Initial_Compatibility_Matrix.xlsx", [
      sheet("Task Decisions","Six-task compatibility decisions",
            ["Task","Contract target","Status","Critical evidence gap","Closest evidence","Industrial verification","Action for review"],
            decision_rows,[18,32,30,42,43,40,43]),
      sheet("Dataset Screen","Verified dataset leads and fit",
            ["Dataset","Task relevance","Observation grain","Origin","Inspection","Fit","Target or signal","Key barrier","Original record"],
            [[r[i] for i in [0,17,10,9,15,16,18,20,2]] for r in catalog],[20,26,28,47,22,20,41,53,44]),
      sheet("Field Mapping","Task-field mapping for useful dataset overlaps",
            ["Dataset","Task","Contract field","Source field","Mapping status","Condition"],
            map_rows,[20,20,36,34,26,62]),
    ]],
]
put("Reproducibility/workbook_inputs.json",json.dumps(workbooks,indent=2,ensure_ascii=False))
csv_write("03_Feature_Evidence/IR_Feature_Evidence_Rows.csv",feature_headers,feature_rows+proposed_rows)
put("Reproducibility/checkpoint_counts.json",json.dumps(stats,indent=2))
print(json.dumps(stats))

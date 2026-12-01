"""Verify accepted bytes and evaluate dimensioned illustrative formulas. No estimator is fit."""
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile
import csv
import json
import math
import re

ROOT=Path(__file__).resolve().parents[1]
PARENT=ROOT.parent
A=PARENT/"IR-R-A"
B=PARENT/"IR-R-B"
AREF="a214da994f1de13ff6c6d3aad9b0a326557a5eec53ece36313c3e5856f559ff5"
BREF="4ee25897d408f21cbf0305e5409641f5e3916d2812c14aafa269b38ce012aac5"
PRODUCTION="ed695e04336cbccdaef822e29a670ea9217214d1"
def hash_bytes(blob):
    return sha256(blob).hexdigest()

def verify_archive(path, loose, expected_bytes, checksum, members, manifest_name):
    blob=path.read_bytes()
    assert (len(blob),hash_bytes(blob))==(expected_bytes,checksum)
    with ZipFile(path) as z:
        assert len(z.namelist())==members and z.testzip() is None
        manifest=z.read(manifest_name)
        rows=re.findall(r"^\| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|$", "\n".join(manifest.decode().splitlines()),re.M)
        assert len(rows)==members-1 and set(z.namelist())=={n for n,_,_ in rows}|{manifest_name}
        for name,length,check in rows:
            data=z.read(name)
            assert (len(data),hash_bytes(data))==(int(length),check) and (loose/name).read_bytes()==data, name
        assert (loose/manifest_name).read_bytes()==manifest
        codes=outputs=errors=0
        notebook_count=0
        for name in z.namelist():
            if not name.endswith(".ipynb"):
                continue
            notebook_count+=1
            nb=json.loads(z.read(name))
            for cell in nb["cells"]:
                if cell["cell_type"]=="code" and cell.get("execution_count") is not None:
                    codes+=1
                    outputs+=len(cell["outputs"])
                    errors+=sum(o["output_type"]=="error" for o in cell["outputs"])
    return {"archive":path.relative_to(PARENT).as_posix(),"sha256":checksum,"bytes":len(blob),
            "members":members,"verified_manifest_entries":len(rows),"loose_copies_verified":len(rows)+1,
            "notebooks":notebook_count,"executed_code_cells":codes,"saved_outputs":outputs,"saved_error_outputs":errors}

def verify_baseline():
    a=verify_archive(A/"IRON_Research_Checkpoint_A.zip",A/"Iron_Manufacturing_Data_Research",1329117,AREF,38,"IR_R_A_Evidence_Manifest.md")
    b=verify_archive(B/"IRON_Research_Checkpoint_B.zip",B,518340,BREF,51,"IR_R_B_Evidence_Manifest.md")
    assert b["notebooks"]==5 and b["executed_code_cells"]==12 and b["saved_error_outputs"]==0
    return {"production":PRODUCTION,"checkpoint_A":a,"checkpoint_B":b,"baseline_notebooks_reexecuted":False}

def load_contract_denominators():
    src=A/"Iron_Manufacturing_Data_Research"/"01_Contract_Inventory"/"contract_snapshot.json"
    data=json.loads(src.read_text(encoding="utf-8"))
    assert data["commit"]==PRODUCTION
    result=[]
    for process in data["domain"]["processes"]:
        for task in process["tasks"]:
            contract=task["dataset_contract"]
            rate=contract["target"]["derived_rate"]
            field=next(f for f in contract["features"] if f["name"]==rate["denominator"])
            result.append({"task":task["task_id"],"denominator":field["name"],"unit":field["unit"],
                           "dependency":field["derived_from"],"availability":field["availability"],
                           "reporting_multiplier":rate["multiplier"]})
    assert len(result)==6
    return result

def require_finite(**values):
    for name,value in values.items():
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")

def iron_mass_kg(gross_mass_kg, fe_mass_fraction):
    require_finite(gross_mass_kg=gross_mass_kg,fe_mass_fraction=fe_mass_fraction)
    if gross_mass_kg<0 or not 0<=fe_mass_fraction<=1:
        raise ValueError("Expected nonnegative mass and Fe fraction between 0 and 1")
    return gross_mass_kg*fe_mass_fraction

def electrical_scenario_kwh(net_thermal_mj, coupling_efficiency, extraction_kwh=0):
    require_finite(net_thermal_mj=net_thermal_mj,coupling_efficiency=coupling_efficiency,extraction_kwh=extraction_kwh)
    if net_thermal_mj<0 or not 0<coupling_efficiency<=1 or extraction_kwh<0:
        raise ValueError("Positive efficiency and nonnegative energy terms required")
    return net_thermal_mj/(3.6*coupling_efficiency)+extraction_kwh

def crop_mass_kg(density_kg_m3, cross_section_m2, total_crop_m):
    require_finite(density=density_kg_m3,area=cross_section_m2,length=total_crop_m)
    if density_kg_m3<=0 or cross_section_m2<=0 or total_crop_m<0:
        raise ValueError("Positive density and section and nonnegative length required")
    return density_kg_m3*cross_section_m2*total_crop_m

def rotation_electrical_kwh(torque_nm, angle_rad, drive_efficiency):
    require_finite(torque=torque_nm,angle=angle_rad,efficiency=drive_efficiency)
    if torque_nm<0 or angle_rad<0 or not 0<drive_efficiency<=1:
        raise ValueError("This scenario assumes positive work with no regenerative operation")
    return torque_nm*angle_rad/(3.6e6*drive_efficiency)

def lift_minimum_kwh(mass_kg,height_m):
    require_finite(mass=mass_kg,height=height_m)
    if mass_kg<0 or height_m<0:
        raise ValueError("Lift model requires nonnegative mass and height")
    return mass_kg*9.80665*height_m/3.6e6

def nameplate_envelope_kwh(power_kw,hours,load_fraction):
    require_finite(power=power_kw,time=hours,fraction=load_fraction)
    if power_kw<0 or hours<0 or not 0<=load_fraction<=1:
        raise ValueError("The load factor must be explicitly given in [0,1]")
    return power_kw*hours*load_fraction

def scenario_rows():
    rows=[]
    def add(task,quantity,parameter,fixed,seq,fn,unit,derivation):
        for x in seq:
            rows.append({"task":task,"quantity":quantity,"varied_parameter":parameter,"scenario_value":x,
                         "fixed_illustrative_inputs":fixed,"result":round(fn(x),8),"unit":unit,
                         "evidence":"Illustrative engineering scenario only. No measured event or forecast.",
                         "derivation":derivation})
    add("EAF Waste","Fe content of one stream","Fe mass fraction","1,000 kg isolated stream",[.30,.40,.50],
        lambda x:iron_mass_kg(1000,x),"kg Fe","kg stream × kg Fe/kg stream")
    add("EAF Energy","Electrical scenario including extraction","Coupling efficiency","3,600 MJ positive net requirement; 50 kWh extraction",[.60,.75,.90],
        lambda x:electrical_scenario_kwh(3600,x,50),"kWh","MJ / ((3.6 MJ/kWh) × efficiency) + extraction kWh")
    add("Rebar Waste","Single-section planned crop mass","Total crop length (m)","7,850 kg/m3 illustrative density; 0.01 m2 area",[.1,.2,.3],
        lambda x:crop_mass_kg(7850,.01,x),"kg","kg/m3 × m2 × m")
    add("Rebar Energy","Single-drive positive-work electrical estimate","Drive efficiency","10,000 N m torque; 1,000 radians; auxiliaries excluded",[.75,.85,.95],
        lambda x:rotation_electrical_kwh(10000,1000,x),"kWh","N m × rad / (3.6e6 J/kWh × efficiency)")
    add("Scrap Energy","Minimum payload lift work","Vertical lift (m)","2,000 kg payload; standard gravity 9.80665 m/s2",[2,4,6],
        lambda x:lift_minimum_kwh(2000,x),"kWh equivalent","kg × m/s2 × m / (3.6e6 J/kWh)")
    add("Scrap Energy","Nameplate scenario","Assumed load fraction","100 kW input rating; 1 h booked duration",[.25,.50,.75,1.0],
        lambda x:nameplate_envelope_kwh(100,1,x),"kWh","kW × h × fraction")
    case_references = {
        "Fe content of one stream": ("A1", "C04, C05, C11"),
        "Electrical scenario including extraction": ("A2", "C04, C06, C11"),
        "Single-section planned crop mass": ("A3", "C07, C11"),
        "Single-drive positive-work electrical estimate": ("A4", "C07, C08, C11"),
        "Minimum payload lift work": ("A5", "C10, C11"),
        "Nameplate scenario": ("A6", "C03, C10, C11"),
    }
    for row in rows:
        row["case_id"], row["source_reference_ids"] = case_references[row["quantity"]]
    return rows

def domain_checks():
    assert math.isclose(iron_mass_kg(1000,.4),400)
    assert math.isclose(electrical_scenario_kwh(3600,.75,50),1383.3333333333333)
    assert math.isclose(crop_mass_kg(7850,.01,.2),15.7)
    assert math.isclose(lift_minimum_kwh(2000,4),.021792555555555552)
    assert math.isclose(nameplate_envelope_kwh(100,1,.5),50)
    invalid=[(iron_mass_kg,(-1,.4)),(electrical_scenario_kwh,(1,0)),(crop_mass_kg,(1000,-1,1)),
             (rotation_electrical_kwh,(100,10,1.1)),(lift_minimum_kwh,(10,-1)),
             (nameplate_envelope_kwh,(100,1,float("nan")))]
    for fn,args in invalid:
        try: fn(*args)
        except ValueError: continue
        raise AssertionError(fn.__name__)
    return "Five numerical identities and six invalid-input checks passed."

def main():
    receipt=verify_baseline()
    paths={"Provenance/Accepted_Baseline_Verification.json":receipt,"Results/Pinned_Historical_Denominators.json":load_contract_denominators(),
           "Results/Dimension_and_Domain_Checks.json":{"outcome":domain_checks(),"factory_observations_added":0,"fitted_estimators":0}}
    for name,data in paths.items():
        (ROOT/name).write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    rows=scenario_rows()
    with (ROOT/"Results"/"Illustrative_Sensitivity_Scenarios.csv").open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,list(rows[0])); writer.writeheader(); writer.writerows(rows)
    print(receipt,domain_checks())

if __name__=="__main__":
    main()

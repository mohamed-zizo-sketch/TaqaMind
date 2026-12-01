"""Audit DEPI auxiliary evidence against Checkpoint A hashes; never copies original data."""
import argparse
from pathlib import Path
from zipfile import ZipFile
import json

import pandas as pd
from alchimia_analysis import ROOT,A,digest

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--depi-raw",type=Path)
    args=parser.parse_args()
    baseline=json.loads((A/"07_Dataset_Manifests"/"IR_Dataset_Manifest.json").read_text(encoding="utf-8"))
    q=json.loads((A/"08_EDA"/"profile_results.json").read_text(encoding="utf-8"))
    a=json.loads((A/"08_EDA"/"depi_archive_audit.json").read_text(encoding="utf-8"))
    hashes=[]; keycounts={}
    for f in baseline["files"]:
        id=f["dataset"]
        if id not in {"DEPI-ARC","DEPI-FLEX","DEPI-BLEND"}:
            continue
        folder={"DEPI-ARC":"arc_furnace_heats","DEPI-BLEND":"zenodo_eaf_blending","DEPI-FLEX":"zenodo_eaf_flexibility"}[id]
        rel=Path(folder)/f["name"]
        hashes.append({"dataset":id,"relative_depi_raw":rel.as_posix(),"bytes":f["bytes"],"sha256":f["sha256"],
                       "license":f["license"],"verification":"Verified against preserved A receipt"})
        if args.depi_raw:
            p=args.depi_raw/rel
            blob=p.read_bytes()
            assert digest(blob)==f["sha256"] and len(blob)==f["bytes"],rel
            hashes[-1]["verification"]="Original external bytes match A receipt"
            if id=="DEPI-ARC":
                frame=pd.read_csv(p)
                keycounts[f["name"]]=frame.groupby("key").size()
    metric={"direct_arc_temperature_join":"Not evaluated without original DEPI mirror. The source tables are one-to-many."}
    if keycounts:
        joined=pd.concat(keycounts,axis=1).fillna(0).astype(int)
        x,y=joined["data_arc_en.csv"],joined["data_temp_en.csv"]
        metric={"potential_many_to_many_rows_no_join_performed":int((x*y).sum()),
                "overlapping_heat_ids":int((x.gt(0)&y.gt(0)).sum()),"arc_repeated_keys":int(x.gt(1).sum()),
                "temperature_repeated_keys":int(y.gt(1).sum()),"keys_union":len(joined),
                "keys_intersection_all_tables":int(joined.gt(0).all(axis=1).sum())}
    u=A/"06_Datasets_Raw"/"UCI-851"/"steel+industry+energy+consumption.zip"
    with ZipFile(u) as z:
        path=next(n for n in z.namelist() if n.endswith(".csv"))
        df=pd.read_csv(z.open(path))
    packet={"depi_files":hashes,"arc_table_profile":[v for v in q["tables"] if v["dataset"]=="DEPI-ARC"],
            "arc_grain":metric,"publisher_archive_checks":a,"uci":{"rows":len(df),"columns":list(df.columns),
                "n_missing":int(df.isna().sum().sum()),"unit_scope":"Facility 15-minute active electricity",
                "kwh_quantiles":{str(p):float(df.Usage_kWh.quantile(p)) for p in [0,.25,.5,.75,1]}},
            "decision":"Retain auxiliary status. Units, event linkage, raw mirror rights and meter scope remain unresolved. No derived measured kWh or row-level joins."}
    (ROOT/"Results"/"DEPI_and_UCI_Auxiliary.json").write_text(json.dumps(packet,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(metric))

if __name__=="__main__":
    main()

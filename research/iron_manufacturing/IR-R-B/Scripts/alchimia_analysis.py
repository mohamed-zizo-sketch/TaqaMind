"""Describe ALCHIMIA's recorded components without fitting a model."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import json
import re

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT.parent / "IR-R-A"
A = BASE / "Iron_Manufacturing_Data_Research"
RAW = A / "06_Datasets_Raw"
RESULTS = ROOT / "Results"
PROXY = "Recorded_component_sum_kg"
RATIO = "Component_sum_over_positive_reported_Weight_pct"
COMPONENTS = ["Soil", "Water", "Other"]
ANALYSIS_FIELDS = ["Weight", *COMPONENTS, PROXY, RATIO]
A_SHA = "a214da994f1de13ff6c6d3aad9b0a326557a5eec53ece36313c3e5856f559ff5"
def digest(data):
    return sha256(data).hexdigest()

def verify_a():
    archive = BASE / "IRON_Research_Checkpoint_A.zip"
    blob = archive.read_bytes()
    assert len(blob) == 1329117 and digest(blob) == A_SHA
    manifest_name = "IR_R_A_Evidence_Manifest.md"
    with ZipFile(archive) as z:
        assert len(z.namelist()) == 38 and z.testzip() is None
        manifest = z.read(manifest_name).decode("utf-8")
        expected = re.findall(r"^\| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|$", "\n".join(manifest.splitlines()), re.M)
        assert len(expected) == 37
        assert set(z.namelist()) == {row[0] for row in expected} | {manifest_name}
        for rel, size, checksum in expected:
            value = z.read(rel)
            assert len(value) == int(size) and digest(value) == checksum and (A / rel).read_bytes() == value, rel
        assert (A / manifest_name).read_bytes() == z.read(manifest_name)
    keep = [rel for rel,_,_ in expected if rel.startswith("06_Datasets_Raw/") and not rel.endswith(".md")]
    return {"archive_relative": archive.relative_to(ROOT.parent).as_posix(), "archive_bytes":len(blob),
            "archive_sha256":A_SHA,"archive_members":38,"manifest_files_verified":37,"loose_files_matched":38,
            "raw":[{"relative_from_research_parent":(A / n).relative_to(ROOT.parent).as_posix(),
                    "bytes":(A / n).stat().st_size,"sha256":digest((A / n).read_bytes())} for n in keep]}

def load_plant(plant):
    path = RAW / f"ALCHIMIA-{plant}" / f"scrap_{plant}.csv"
    raw = pd.read_csv(path, dtype={"ID":"string","Supplier":"string","ScrapType":"string"})
    data = raw.copy()
    data[PROXY] = data[COMPONENTS].sum(axis=1,min_count=3)
    data[RATIO] = data[PROXY].div(data.Weight.where(data.Weight.gt(0))).mul(100)
    entry = "EntryDate" if "EntryDate" in data else "ExitDate"
    ts = pd.to_datetime(data[entry],format="mixed",errors="coerce")
    data["Month"] = ts.dt.strftime("%Y-%m")
    if entry == "EntryDate":
        data["RecordedEntryHour"] = ts.dt.hour.astype("Int64")
    return raw, data

def q(series):
    valid = series.dropna()
    result = {"n_valid":len(valid),"n_missing":int(series.isna().sum()),"zero_n":int(series.eq(0).sum()),
              "negative_n":int(series.lt(0).sum()),"mean":float(valid.mean()) if len(valid) else None}
    for label,p in (("min",0),("p01",.01),("p10",.1),("p25",.25),("p50",.5),("p75",.75),("p90",.9),("p95",.95),("p99",.99),("max",1)):
        result[label] = float(valid.quantile(p)) if len(valid) else None
    return result

def correlations(frame, field=PROXY):
    pairs = frame[["Weight",field]].dropna()
    n = len(pairs)
    if n < 3 or pairs.nunique().min() < 2:
        return n, None, None
    return n, float(pairs.iloc[:,0].corr(pairs.iloc[:,1])), float(pairs.iloc[:,0].rank().corr(pairs.iloc[:,1].rank()))

def summary(frame, correlate=True):
    target = frame[PROXY].dropna()
    positive = target[target.gt(0)]
    out = {"n":len(frame),"unique_ids":int(frame.ID.nunique()),"target_n":len(target),
           "zero_n":int(target.eq(0).sum()),"zero_pct":float(target.eq(0).mean()*100) if len(target) else None,
           "positive_n":len(positive),"median_proxy_kg":target.median(),"p25_proxy_kg":target.quantile(.25),
           "p75_proxy_kg":target.quantile(.75),"p90_proxy_kg":target.quantile(.9),"median_positive_kg":positive.median(),
           "median_weight_kg":frame.Weight.median(),"ratio_median_pct":frame[RATIO].median(),
           "ratio_n":int(frame[RATIO].notna().sum())}
    if correlate:
        out["pair_n"],out["pearson"],out["spearman"] = correlations(frame)
    return out

def grouping_tables(plant, df):
    kinds = [["Supplier"],["ScrapType"],["Transport"],["Warehouse"],["Month"],["RecordedEntryHour"],
             ["Supplier","ScrapType"],["Transport","ScrapType"],["Transport","Month"],
             ["WeightBand"],["Transport","WeightBand"]]
    rows = []
    work = df.copy()
    work["WeightBand"] = pd.cut(work.Weight.where(work.Weight.gt(0)),[0,5000,15000,25000,35000,60000,120000,1000000,float("inf")],
                                right=True).astype("string")
    for keys in kinds:
        if any(k not in work for k in keys):
            continue
        for key,group in work.groupby(keys,dropna=False,sort=False):
            label = key if isinstance(key,tuple) else (key,)
            rows.append({"plant":plant,"grouping":" × ".join(keys),"level":" | ".join(map(str,label)),**summary(group)})
    return rows

def repeated_groups(raw, data):
    columns = [col for col in raw if col != "ID"]
    repeated = raw[raw.ID.duplicated(keep=False)]
    audit, field_counts = [], Counter()
    for identifier, group in repeated.groupby("ID",sort=False):
        varied = [col for col in columns if group[col].nunique(dropna=False)>1]
        field_counts.update(varied)
        audit.append({"ID":identifier,"rows":len(group),"exact_dup_excess":int(group.duplicated().sum()),
                      "distinct_full_rows":len(group.drop_duplicates()),"varying_fields":"|".join(varied),
                      "constant_fields":"|".join(col for col in columns if col not in varied),
                      "modes":" | ".join(sorted(group.Transport.dropna().unique())) if "Transport" in group else "absent",
                      "min_Weight":float(group.Weight.min()),"max_Weight":float(group.Weight.max()),
                      "min_proxy":float(data.loc[group.index,PROXY].min()),"max_proxy":float(data.loc[group.index,PROXY].max())})
    return pd.DataFrame(audit), field_counts

def sensitivity(raw, df):
    positive = df.Weight.gt(0)
    duplicate = raw.duplicated()
    results = []
    schemes = [
        ("All source rows","Source frequencies",pd.Series(True,index=df.index)),
        ("Weight > 0","Domain for descriptive ratio only",positive),
        ("Drop later exact full-row copies","Sensitivity only; repetition could be legitimate",~duplicate),
        ("Weight > 0 and drop later exact copies","Combined descriptive sensitivity only",positive & ~duplicate),
        ("Only IDs appearing once","Sensitivity only; removes all rows for repeated IDs without aggregation",~raw.ID.duplicated(keep=False)),
        ("Proxy > 0","Positive component patterns; do not infer absence from zero",df[PROXY].gt(0)),
    ]
    for label, rationale, m in schemes:
        results.append({"scenario":label,"rationale":rationale,"source_n":len(df),"rows_removed":int((~m).sum()),
                        **summary(df.loc[m]),"remaining_caveat":"True delivery grain, timing and scale or deduction semantics unresolved"})
    return results

def digit_audit(series):
    numbers = series.dropna()
    positives = numbers[numbers.gt(0)]
    integer = np.isclose(positives,np.round(positives),rtol=0,atol=1e-8)
    integer_values = positives[integer].round().astype("int64")
    digits = (integer_values % 10).value_counts()
    return {"observed_n":len(numbers),"positive_n":len(positives),"integer_positive_n":len(integer_values),
            "multiple_5_positive_n":int(np.isclose(positives%5,0,rtol=0,atol=1e-8).sum()),
            "multiple_10_positive_n":int(np.isclose(positives%10,0,rtol=0,atol=1e-8).sum()),
            "multiple_100_positive_n":int(np.isclose(positives%100,0,rtol=0,atol=1e-8).sum()),
            **{f"last_digit_{i}":int(digits.get(i,0)) for i in range(10)}}

def plant_summary(plant, raw, df):
    stamp = "EntryDate" if "EntryDate" in raw else "ExitDate"
    timestamp = pd.to_datetime(raw[stamp],format="mixed",errors="coerce")
    output = {"plant":plant,"rows":len(raw),"columns":list(raw.columns),"exact_duplicate_rows":int(raw.duplicated().sum()),
               "repeated_ID_excess":int(raw.ID.notna().sum()-raw.ID.nunique()),"unique_ids":int(raw.ID.nunique()),
               "supplier_count":int(raw.Supplier.nunique()),"scrap_types":int(raw.ScrapType.nunique()),
               "nonpositive_Weight":int(raw.Weight.le(0).sum()),"missing":raw.isna().sum().to_dict(),
               "timestamp_field":stamp,"first":str(timestamp.min()),"last":str(timestamp.max()),
               "invalid_timestamps":int((raw[stamp].notna() & timestamp.isna()).sum()),
               "negative_component_rows":int(raw[COMPONENTS].lt(0).any(axis=1).sum()),
               "component_sum_exceeds_weight":int(df[PROXY].gt(df.Weight).sum()), **summary(df)}
    return output

def main():
    RESULTS.mkdir(exist_ok=True)
    receipt = verify_a()
    (ROOT / "Provenance" / "IR_R_A_Preservation.json").write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf-8")
    profiles, groups, distributions, quality, presence, digits, sensitivity_rows, correlations_rows = ([] for _ in range(8))
    for plant in "ABC":
        raw, df = load_plant(plant)
        profiles.append(plant_summary(plant,raw,df))
        quality.extend({"plant":plant,"field":col,"dtype":str(raw[col].dtype),"missing":int(raw[col].isna().sum()),
                        "distinct":int(raw[col].nunique())} for col in raw)
        groups += grouping_tables(plant,df)
        modes = [("All reported modes",df)] + list(df.groupby("Transport")) if "Transport" in df else [("Mode unavailable",df)]
        for mode, g in modes:
            distributions.extend({"plant":plant,"scope":mode,"field":field,**q(g[field]),
                                  "positive_p50":g.loc[g[field].gt(0),field].median()} for field in ANALYSIS_FIELDS)
            code = g[COMPONENTS].gt(0).astype("int64").dot([4,2,1])
            presence.extend({"plant":plant,"scope":mode,"pattern":f"{i:03b}","rows":int((code.eq(i)&g[PROXY].notna()).sum())}
                            for i in range(8))
            digits.extend({"plant":plant,"scope":mode,"field":field,**digit_audit(g[field])} for field in ANALYSIS_FIELDS[:-1])
            for field in COMPONENTS+[PROXY]:
                for subset, pairs in [("All source weights",g),("Positive weights",g[g.Weight.gt(0)]),
                                      ("Positive weights and positive selected field",g[g.Weight.gt(0)&g[field].gt(0)])]:
                    n,p,s = correlations(pairs,field)
                    correlations_rows.append({"plant":plant,"scope":mode,"field":field,"subset":subset,"n":n,"pearson":p,"spearman":s})
        sensitivity_rows.extend({"plant":plant,**row} for row in sensitivity(raw,df))
        if plant == "B":
            repeated, varied = repeated_groups(raw,df)
            repeated.to_csv(RESULTS/"Plant_B_Repeated_ID_Groups.csv",index=False)
            pd.DataFrame(varied.items(),columns=["field","groups_where_field_varies"]).sort_values("groups_where_field_varies",ascending=False).to_csv(RESULTS/"Plant_B_Varying_Fields.csv",index=False)
            same = repeated[repeated.distinct_full_rows.eq(1)]
            mixed = repeated[repeated.distinct_full_rows.gt(1)]
            examples = pd.concat([same.head(1),mixed[mixed.varying_fields.str.contains("ScrapType")].head(1),
                                  mixed[mixed.varying_fields.str.contains("Weight")].head(1),
                                  mixed[mixed.varying_fields.str.contains("ExitDate")].head(1),
                                  mixed.nlargest(1,"rows")]).drop_duplicates("ID")
            examples.to_csv(RESULTS/"Plant_B_Representative_Groups.csv",index=False)
    pd.DataFrame(profiles).to_json(RESULTS/"Plant_Profiles.json",orient="records",indent=2)
    for name, data in [("Group_Statistics",groups),("Distributions",distributions),("Quality",quality),("Component_Patterns",presence),
                       ("Digit_Preference",digits),("Sensitivity",sensitivity_rows),("Weight_Associations",correlations_rows)]:
        pd.DataFrame(data).to_csv(RESULTS/f"{name}.csv",index=False)
    print(pd.DataFrame(profiles)[["plant","rows","unique_ids","zero_n","zero_pct","pearson","spearman"]].to_string(index=False))

if __name__ == "__main__":
    main()

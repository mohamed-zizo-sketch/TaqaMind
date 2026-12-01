"""Profile the separately sourced Checkpoint A files. Never modifies inputs."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

KEYS = {"ALCHIMIA": ["ID"], "UCI-851": ["date"], "DEPI-ARC": ["key"]}
DATES = {"ALCHIMIA": ["EntryDate", "ExitDate"], "UCI-851": ["date"],
         "DEPI-ARC": ["Arc heating start", "Arc heating end", "Measurement time"]}
SOURCE_DIRS = {"arc_furnace_heats": "DEPI-ARC"}

def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def profile(frame, dataset, filename):
    family = dataset.split("-")[0] if dataset.startswith("ALCHIMIA-") else dataset
    numeric_types = (int, float)
    record = {"dataset": dataset, "file": filename, "rows": len(frame),
              "columns": len(frame.columns), "duplicate_rows": int(frame.duplicated().sum())}
    summary = []
    for col in frame:
        series = frame[col]
        item = {"column": col, "dtype": str(series.dtype), "missing": int(series.isna().sum()),
                "distinct": int(series.nunique())}
        values = pd.to_numeric(series, errors="coerce")
        if pd.api.types.is_numeric_dtype(series) and len(values.dropna()):
            item.update({name: float(value) for name, value in
                         zip(["min", "q1", "median", "q3", "max"], values.quantile([0,.25,.5,.75,1]))})
            item.update(negative=int((values < 0).sum()), zero=int((values == 0).sum()),
                        infinite=int(values.isin([float("inf"), float("-inf")]).sum()))
            iqr = item["q3"] - item["q1"]
            if iqr > 0:
                item["tukey_flags"] = int(((values < item["q1"] - 1.5 * iqr) |
                                           (values > item["q3"] + 1.5 * iqr)).sum())
        if col in KEYS.get(family, []):
            item["repeated_key_rows"] = int(series.notna().sum() - series.nunique())
        if (col in DATES.get(family, []) or
            (family == "DEPI-ARC" and "time" in filename and col != "key")):
            pars = pd.to_datetime(series, format="mixed", dayfirst=(family == "UCI-851"), errors="coerce")
            item.update(date_start=str(pars.min()), date_end=str(pars.max()),
                        date_parse_failures=int((series.notna() & pars.isna()).sum()))
            if family == "UCI-851":
                record["quarter_hour_steps"] = int((pars.sort_values().diff() == pd.Timedelta(minutes=15)).sum())
        summary.append(item)
    if family == "ALCHIMIA":
        parts = frame[["Soil", "Water", "Other"]].apply(pd.to_numeric, errors="coerce")
        total = parts.sum(axis=1, min_count=3)
        weight = pd.to_numeric(frame["Weight"], errors="coerce")
        record.update(component_totals_available=int(total.notna().sum()),
                      component_total_zero=int(total.eq(0).sum()),
                      component_total_exceeds_weight=int(total.gt(weight).sum()),
                      weight_nonpositive=int(weight.le(0).sum()),
                      component_negative_rows=int(parts.lt(0).any(axis=1).sum()))
        if {"EntryDate", "ExitDate"} <= set(frame):
            start, end = (pd.to_datetime(frame[c], format="mixed", errors="coerce") for c in ("EntryDate", "ExitDate"))
            record["exit_before_entry"] = int((end < start).sum())
        if "Transport" in frame:
            record["transport_counts"] = {str(k): int(v) for k, v in frame["Transport"].value_counts().items()}
    if filename == "data_arc_en.csv":
        start, end = (pd.to_datetime(frame[c], errors="coerce") for c in ("Arc heating start", "Arc heating end"))
        record["arc_end_before_start"] = int((end < start).sum())
    return record, summary

def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("raw", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--depi-raw", type=Path)
    args = cli.parse_args()
    sources = [(d.name, f) for d in sorted(args.raw.iterdir()) if d.is_dir()
               for f in sorted(d.iterdir()) if f.is_file() and f.suffix.lower() in {".csv", ".zip"}]
    if args.depi_raw:
        for folder, name in SOURCE_DIRS.items():
            sources.extend((name, f) for f in sorted((args.depi_raw / folder).glob("*.csv")))
    files, metrics, report, heat_keys = [], [], [], {}
    for dataset, path in sources:
        files.append({"dataset": dataset, "name": path.name, "bytes": path.stat().st_size, "sha256": sha256(path)})
        if path.suffix == ".zip":
            with ZipFile(path) as z:
                tables = [(name, pd.read_csv(z.open(name), low_memory=False)) for name in z.namelist() if name.lower().endswith(".csv")]
        else:
            tables = [(path.name, pd.read_csv(path, low_memory=False))]
        for name, table in tables:
            tab, columns = profile(table, dataset, name)
            report.append(tab)
            metrics.extend({"dataset": dataset, "file": name, **c} for c in columns)
            if dataset == "DEPI-ARC":
                heat_keys[name] = set(table["key"].dropna().unique())
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "profile_results.json").write_text(json.dumps(
        {"tables": report, "files": files,
         "arc_heat_keys": {"intersection_all_tables": len(set.intersection(*heat_keys.values())),
                           "union_all_tables": len(set.union(*heat_keys.values()))} if heat_keys else {}},
        indent=2) + "\n", encoding="utf-8")
    with (args.output / "IR_Data_Quality_Metrics.csv").open("w", encoding="utf-8", newline="") as f:
        keys = list(dict.fromkeys(k for item in metrics for k in item))
        writer = csv.DictWriter(f, keys)
        writer.writeheader()
        writer.writerows(metrics)

if __name__ == "__main__":
    main()

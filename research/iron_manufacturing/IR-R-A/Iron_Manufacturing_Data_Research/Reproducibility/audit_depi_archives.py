import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

cli = argparse.ArgumentParser(description="Audit two DEPI publisher archives in place.")
cli.add_argument("depi_raw", type=Path)
cli.add_argument("metadata", type=Path)
cli.add_argument("output", type=Path)
args = cli.parse_args()
selection = {
    "DEPI-BLEND": ("22162000", "zenodo_eaf_blending", "Complete_Synchronized_Full_Package.zip",
                   {"industrial_cho_samples.csv", "materials.csv", "product_quality_scenarios.csv", "source_registry.csv"}),
    "DEPI-FLEX": ("21447633", "zenodo_eaf_flexibility", "steel_vpp_reproducibility_v1.0.0.zip",
                  {"parameter_provenance.csv", "baseline_schedule.csv", "baseline_power_profile_15min.csv"}),
}
audit = []
for name, (recordid, folder, basename, selected) in selection.items():
    path = args.depi_raw / folder / basename
    metadata = json.loads((args.metadata / f"zenodo_{recordid}.json").read_text(encoding="utf-8-sig"))
    publisher_file = metadata["files"]
    payload = path.read_bytes()
    md5 = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    assert md5 == publisher_file["checksum"].split(":")[1]
    assert len(payload) == publisher_file["size"]
    with ZipFile(io.BytesIO(payload)) as archive:
        members = [i for i in archive.infolist() if not i.is_dir()]
        tables = []
        for member in members:
            if Path(member.filename).name not in selected:
                continue
            reader = csv.DictReader(io.TextIOWrapper(archive.open(member), encoding="utf-8-sig", newline=""))
            rows = list(reader)
            tables.append({"member": member.filename, "rows": len(rows), "columns": reader.fieldnames,
                           "blank_cells": sum(v in ("", None) for row in rows for v in row.values())})
    audit.append({"dataset": name, "name": basename, "bytes": len(payload),
                  "sha256": hashlib.sha256(payload).hexdigest(), "publisher_md5": md5,
                  "member_count": len(members), "selected_tables": tables, "doi": metadata["doi"]})
args.output.write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, is_zipfile

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
root, out = args.root, args.output
manifest = root / "IR_R_A_Evidence_Manifest.md"
source_manifest = json.loads((root / "07_Dataset_Manifests/IR_Dataset_Manifest.json").read_text(encoding="utf-8"))
allowed_raw = {row["archive_path"] for row in source_manifest["files"] if row["include_original_in_archive"]}
files = [p for p in sorted(root.rglob("*")) if p.is_file() and p != manifest and
         p.suffix in {".md",".csv",".json",".xlsx",".svg",".py",".mjs",".zip"}]
payload = {p.relative_to(root).as_posix(): p for p in files}
required = {
    "IR_R_A_Research_Report.md","IR_Contract_Feature_Inventory.md","IR_Initial_Process_and_Target_Assessment.md",
    "IR_Initial_Scientific_Feature_Evidence_Matrix.xlsx","IR_Dataset_Catalog.csv","IR_Dataset_Manifest.json",
    "IR_Search_History.csv","IR_Initial_Compatibility_Matrix.xlsx","IR_Initial_EDA_Summary.md","IR_Literature_References.csv",
}
if required - {p.name for p in files}:
    raise SystemExit(f"Missing required files: {required - {p.name for p in files}}")
for rel,p in payload.items():
    if rel.startswith("06_Datasets_Raw/") and rel not in allowed_raw and p.name != "ATTRIBUTION.md":
        raise SystemExit(f"Raw file lacks a redistribution record: {rel}")
    if p.suffix in {".xlsx",".zip"} and not is_zipfile(p):
        raise SystemExit(f"Unreadable archive or workbook: {p.name}")
digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
for item in source_manifest["files"]:
    if item["archive_path"]:
        assert digest(payload[item["archive_path"]]) == item["sha256"]
        assert payload[item["archive_path"]].stat().st_size == item["bytes"]
lines = [
    "# IR-R-A evidence manifest",
    "",
    "Evidence archive assembled on 2026-12-01 in the Africa/Cairo date context. Paths are relative to the archive root.",
    "The manifest omits its own digest to avoid a self-reference. The detached archive digest covers the manifest and every member.",
    "The four redistributed publisher originals have CC BY 4.0 attributions. Existing DEPI originals are outside the archive.",
    "",
    "| Archive path | Exact bytes | SHA-256 |",
    "| --- | ---: | --- |",
]
expected = {}
for rel,p in payload.items():
    expected[rel] = (p.stat().st_size, digest(p))
    lines.append(f"| `{rel}` | {expected[rel][0]} | `{expected[rel][1]}` |")
manifest.write_text("\n".join(lines)+"\n",encoding="utf-8")
payload[manifest.name] = manifest
expected[manifest.name] = (manifest.stat().st_size, digest(manifest))
tmp = out.with_suffix(".tmp.zip")
with ZipFile(tmp,"w",ZIP_DEFLATED,compresslevel=8) as z:
    for rel,p in sorted(payload.items()):
        z.write(p,rel)
with ZipFile(tmp) as z:
    assert z.testzip() is None
    assert len(z.namelist()) == len(expected)
    assert set(z.namelist()) == set(expected)
    for item in z.infolist():
        assert (item.file_size, hashlib.sha256(z.read(item)).hexdigest()) == expected[item.filename]
tmp.replace(out)
archive_hash = digest(out)
out.with_suffix(".zip.sha256").write_text(f"{archive_hash}  {out.name}\n",encoding="ascii")
print(json.dumps({"archive":str(out),"members":len(expected),"bytes":out.stat().st_size,"sha256":archive_hash}))

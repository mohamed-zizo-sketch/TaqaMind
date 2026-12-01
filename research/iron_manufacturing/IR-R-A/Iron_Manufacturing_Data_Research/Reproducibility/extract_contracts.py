import argparse
import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description="Read the six in-memory contracts at the audited commit.")
parser.add_argument("repo", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
repo = args.repo.resolve()
commit = "ed695e04336cbccdaef822e29a670ea9217214d1"
def git(*args):
    return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()
if git("rev-parse", "HEAD") != commit or git("status", "--porcelain", "--untracked-files=no"):
    raise SystemExit("Use the clean audited checkout.")
sys.dont_write_bytecode = True
sys.path.insert(0, str(repo / "src"))
from taqamind.domains.iron_manufacturing.domain import build_iron_manufacturing_domain
from taqamind.domains.iron_manufacturing.common.units import SUPPORTED_UNIT_CONVERSIONS, _UNIT_ALIASES

prefix = "src/taqamind/domains/iron_manufacturing/"
files = [p for p in git("ls-files", prefix, "docs/domains/iron_manufacturing/IRON_Scientific_Decisions.md", "docs/domains/iron_manufacturing/IRON_Core_Integration_Requests.md", "docs/domains/iron_manufacturing/v2-target-and-measurement-boundary.md").splitlines() if p.endswith((".py", ".md"))]
anchors = {}
for path in files:
    if not path.endswith(".py"):
        continue
    tree = ast.parse((repo / path).read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            for kw in n.keywords:
                if kw.arg in {"name", "feature_name", "output_name"} and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    anchors.setdefault(kw.value.value, []).append(f"{path}#L{n.lineno}")
doc = {
    "commit": commit,
    "parent": git("rev-parse", "HEAD^"),
    "tracked_sources": {path: git("rev-parse", f"{commit}:{path}") for path in files},
    "domain": build_iron_manufacturing_domain().model_dump(mode="json"),
    "anchors": anchors,
    "supported_conversions": [{"from": a, "to": b, "factor": factor} for (a, b), factor in SUPPORTED_UNIT_CONVERSIONS.items()],
    "unit_aliases": dict(_UNIT_ALIASES),
}
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

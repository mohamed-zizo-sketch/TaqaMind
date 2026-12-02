"""Replay pinned D and E in disposable directories. Never launch a native solver."""

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def invoke(directory, *args):
    proc = subprocess.run(
        [sys.executable, "-B", *args], cwd=directory, text=True, capture_output=True, check=False
    )
    record = {
        "command": ["python", "-B", *args],
        "exit": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }
    require(proc.returncode == 0, str(record))
    return record


def replay(repo):
    index = json.loads((BASE / "archives.json").read_text(encoding="utf-8-sig"))
    for item in index:
        path = repo / item["name"]
        require(
            path.stat().st_size == item["bytes"] and sha(path.read_bytes()) == item["sha256"],
            item["name"],
        )
        with ZipFile(path) as archive:
            require(archive.testzip() is None, "CRC " + item["name"])
    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with ZipFile(repo / index[5]["name"]) as closure:
            closure.extractall(work)
            original = closure.read("execution_grants.json")
        for phase in ("before", "after"):
            run = invoke(work, "verify_closure.py", phase, "--repo", str(repo))
            run["command"][-1] = "<archive-directory>"
            runs.append(run)
        require((work / "execution_grants.json").read_bytes() == original, "closure catalog")
        cases = json.loads((work / "after-results.json").read_text())
        successors = json.loads((work / "successor_index.json").read_text())
        require(
            len(successors) == 29
            and len(cases) == 56
            and all(x["observed"] == x["expected"] for x in cases),
            "D inventory",
        )
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with ZipFile(repo / index[6]["name"]) as e:
            e.extractall(work)
            require(
                e.read("final_runs/before.json") == e.read("final_runs/after.json"),
                "E repository record",
            )
        runs.append(invoke(work, "offline.py"))
        runs.append(invoke(work, "analysis.py", "final_runs"))
        rows = json.loads((work / "final_runs/attempts.json").read_text())
        receipts = [
            {
                "trial": row["trial"],
                **{
                    k: row["result"][k]
                    for k in (
                        "grant",
                        "receipt",
                        "candidate_digest",
                        "status",
                        "vector",
                        "independent",
                    )
                },
            }
            for row in rows
        ]
        require(
            len(receipts) == 31
            and Counter(r["status"] for r in receipts) == {"optimal": 28, "infeasible": 3},
            "E inventory",
        )
        analysis = json.loads((work / "final_runs/analysis.json").read_text())
        require(
            analysis["frontiers"]["allocation"]["frontier"] == [[7, 2], [16, 1]],
            "allocation frontier",
        )
        require(
            analysis["frontiers"]["rolling"]["frontier"] == [[1, 1], [2, 0]], "rolling frontier"
        )
        robust = analysis["robust_allocation"]
        require(
            min(robust, key=lambda r: r["worst_regret"])["candidate"] == [2, 2]
            and min(robust, key=lambda r: r["worst_cost"])["candidate"] == [0, 4],
            "robust decisions",
        )
    with ZipFile(repo / index[3]["name"]) as d:
        benchmark = list(
            csv.DictReader(io.StringIO(d.read("raw_benchmark_results.csv").decode("utf-8-sig")))
        )
    require(len(benchmark) == 163, "D attempts")
    return {
        "archive_index": index,
        "commands": runs,
        "D_checks": cases,
        "D_successors": successors,
        "D_historical_groups": dict(Counter(row["group"] for row in benchmark)),
        "D_historical_dispositions": dict(Counter(row["disposition"] for row in benchmark)),
        "E_receipts": receipts,
        "E_robust": robust,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archives", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = replay(args.archives.resolve())
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print("Verified seven archives, 29 D successors and 31 E reporting receipts.")

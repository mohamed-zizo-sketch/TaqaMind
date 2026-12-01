"""Deterministic contract extraction with Git/source safeguards (Final Publication Gate).

Enforces:
- Exact expected production Git commit (d912bfded3197d07ff0e0dcb7a07ee3654d13dcd)
- Clean relevant production source (src/taqamind/domains/food_beverage)
- Verified import origins inside the configured repository
- Configurable --repo-dir and --out-dir
- Semantic JSON identity excluding machine-local paths across 2 independent subprocesses
- Live DerivedFeatureSpec callback inspection & numerical verification (80.0 kWh, 100.0 kWh)
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

EXPECTED_COMMIT = "d912bfded3197d07ff0e0dcb7a07ee3654d13dcd"
DEFAULT_REPO_DIR = Path(r"C:\t\fb_wp10")
DEFAULT_OUT_DIR = Path(r"C:\t\Food_Beverage_Data_Research_Final_Publication_Gate\03_Contract_Verification")


def verify_git_and_source(repo_dir: Path) -> dict[str, str]:
    head = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
    if head != EXPECTED_COMMIT:
        raise RuntimeError(f"COMMIT_MISMATCH: {head} != {EXPECTED_COMMIT}")
    rel_status = subprocess.check_output(
        ["git", "-C", str(repo_dir), "status", "--porcelain", "--", "src/taqamind/domains/food_beverage"],
        text=True,
    ).strip()
    if rel_status:
        raise RuntimeError(f"DIRTY_RELEVANT_SOURCE:\n{rel_status}")
    return {"git_commit": head, "relevant_source_status": "CLEAN"}


def _serialize_value(val: Any, *, include_paths: bool) -> Any:
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, (list, tuple)):
        return [_serialize_value(v, include_paths=include_paths) for v in val]
    if isinstance(val, (set, frozenset)):
        return sorted(
            (_serialize_value(v, include_paths=include_paths) for v in val),
            key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False),
        )
    if isinstance(val, dict):
        out = {str(k): _serialize_value(v, include_paths=include_paths) for k, v in sorted(val.items(), key=lambda x: str(x[0]))}
        if "confirmed_at" in out and "synthetic" in str(out.get("confirmed_by", "")).lower():
            out["confirmed_at"] = "<runtime_utc_timestamp_normalized>"
        return out
    if dataclasses.is_dataclass(val):
        return _serialize_value(dataclasses.asdict(val), include_paths=include_paths)
    if callable(val):
        module = getattr(val, "__module__", None)
        qualname = getattr(val, "__qualname__", getattr(val, "__name__", repr(val)))
        src_file = inspect.getsourcefile(val)
        src_text = inspect.getsource(val).strip()
        res: dict[str, Any] = {
            "callable_module": module,
            "callable_qualname": qualname,
            "source_sha256": hashlib.sha256(src_text.encode("utf-8")).hexdigest(),
            "source": src_text,
        }
        if include_paths:
            res["source_file"] = src_file
        return res
    if hasattr(val, "__dict__"):
        return _serialize_value(vars(val), include_paths=include_paths)
    return repr(val)


def _assert_origin_inside(mod_or_fn: Any, expected_root: Path, label: str) -> str:
    src_file = inspect.getsourcefile(mod_or_fn)
    if not src_file:
        raise RuntimeError(f"MISSING_SOURCE_FILE: {label}")
    resolved = Path(src_file).resolve()
    try:
        resolved.relative_to(expected_root.resolve())
    except ValueError as exc:
        raise RuntimeError(f"ORIGIN_OUTSIDE_REPO: {label} resolved to {resolved}, expected under {expected_root}") from exc
    return str(resolved)


def extract_inventory(repo_dir: Path) -> dict[str, Any]:
    git_info = verify_git_and_source(repo_dir)
    repo_src = (repo_dir / "src").resolve()
    fb_root = repo_src / "taqamind" / "domains" / "food_beverage"
    if str(repo_src) not in sys.path:
        sys.path.insert(0, str(repo_src))

    import pandas as pd
    import taqamind.domains.food_beverage.domain as fb_domain
    import taqamind.domains.food_beverage.energy_contracts as fb_energy
    from taqamind.domains.food_beverage.processes import bakery, beverage, dairy

    origins = {
        "domain": _assert_origin_inside(fb_domain, fb_root, "domain"),
        "energy_contracts": _assert_origin_inside(fb_energy, fb_root, "energy_contracts"),
        "bakery": _assert_origin_inside(bakery, fb_root, "bakery"),
        "dairy": _assert_origin_inside(dairy, fb_root, "dairy"),
        "beverage": _assert_origin_inside(beverage, fb_root, "beverage"),
    }

    waste_confirm = fb_domain.make_synthetic_target_confirmation()
    energy_confirm = fb_energy.build_synthetic_energy_confirmation()

    raw_contracts = {
        "bakery_waste_v1": bakery.build_bakery_dataset_contract(confirmation=waste_confirm),
        "dairy_waste_v1": dairy.build_dairy_dataset_contract(confirmation=waste_confirm),
        "beverage_waste_v1": beverage.build_beverage_dataset_contract(confirmation=waste_confirm),
        "bakery_energy_v2": fb_energy.build_bakery_energy_dataset_contract(confirmation=energy_confirm),
        "dairy_energy_v2": fb_energy.build_dairy_energy_dataset_contract(confirmation=energy_confirm),
        "beverage_energy_v2": fb_energy.build_beverage_energy_dataset_contract(confirmation=energy_confirm),
    }

    derived_specs = fb_energy.build_energy_derived_specs()
    if not derived_specs:
        raise RuntimeError("build_energy_derived_specs() returned empty.")

    fn = fb_energy.compute_theoretical_nameplate_energy_kwh
    fn_origin_path = _assert_origin_inside(fn, fb_root, "compute_theoretical_nameplate_energy_kwh")
    val_80 = float(fn(pd.Series([50.0]), pd.Series([2.0]), pd.Series([80.0])).iloc[0])
    val_none = float(fn(pd.Series([50.0]), pd.Series([2.0]), None).iloc[0])
    assert abs(val_80 - 80.0) < 1e-9, f"Expected 80.0, got {val_80}"
    assert abs(val_none - 100.0) < 1e-9, f"Expected 100.0, got {val_none}"

    numerical_scenarios = [
        {"inputs": {"rated_power_kw": 50.0, "planned_duration_hr": 2.0, "planned_utilization_pct": 80.0}, "expected_kwh": 80.0, "actual_kwh": val_80, "passed": True},
        {"inputs": {"rated_power_kw": 50.0, "planned_duration_hr": 2.0, "planned_utilization_pct": None}, "expected_kwh": 100.0, "actual_kwh": val_none, "passed": True},
    ]

    def _inspect_derived(include_paths: bool) -> list[dict[str, Any]]:
        out = []
        for spec in derived_specs:
            attrs = {}
            if dataclasses.is_dataclass(spec):
                for f in dataclasses.fields(spec):
                    attrs[f.name] = _serialize_value(getattr(spec, f.name), include_paths=include_paths)
            else:
                for k, v in sorted(vars(spec).items()):
                    attrs[k] = _serialize_value(v, include_paths=include_paths)
            out.append(attrs)
        return out

    semantic_payload = {
        "git_commit": git_info["git_commit"],
        "relevant_source_status": git_info["relevant_source_status"],
        "contracts": {k: _serialize_value(v, include_paths=False) for k, v in raw_contracts.items()},
        "derived_feature_specs": _inspect_derived(include_paths=False),
        "theoretical_nameplate_energy_fn": {
            "module": getattr(fn, "__module__", None),
            "qualname": getattr(fn, "__qualname__", None),
            "source_sha256": hashlib.sha256(inspect.getsource(fn).strip().encode("utf-8")).hexdigest(),
            "source": inspect.getsource(fn).strip(),
        },
        "numerical_scenarios": numerical_scenarios,
    }

    return {
        "semantic_sha256": hashlib.sha256(json.dumps(semantic_payload, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest(),
        "machine_local_origins": {"repo_dir": str(repo_dir.resolve()), "module_origins": origins, "fn_origin_file": fn_origin_path},
        "semantic_payload": semantic_payload,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-dir", type=Path, default=DEFAULT_REPO_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--emit-json", action="store_true")
    args = parser.parse_args()

    if args.emit_json:
        inv = extract_inventory(args.repo_dir)
        sys.stdout.write(json.dumps(inv, indent=2, sort_keys=True, ensure_ascii=False))
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve()), "--repo-dir", str(args.repo_dir), "--emit-json"]

    e1, e2 = os.environ.copy(), os.environ.copy()
    e1["PYTHONHASHSEED"] = "101"
    e2["PYTHONHASHSEED"] = "202"

    r1 = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=e1, check=True)
    r2 = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=e2, check=True)

    d1, d2 = json.loads(r1.stdout), json.loads(r2.stdout)
    sem1, sem2 = d1["semantic_sha256"], d2["semantic_sha256"]
    if sem1 != sem2:
        raise RuntimeError(f"Non-deterministic semantic extraction: {sem1} != {sem2}")

    out_json = args.out_dir / "FB_Publication_Gate_Contract_Inventory.json"
    out_log = args.out_dir / "FB_Deterministic_Contract_Extraction_Gate.log"
    out_json.write_text(r1.stdout + "\n", encoding="utf-8")

    sp = d1["semantic_payload"]
    lines = [
        "Final Publication Gate Deterministic Contract Extraction Log",
        f"git_commit={sp['git_commit']}",
        f"relevant_source_status={sp['relevant_source_status']}",
        f"repo_dir={args.repo_dir.resolve()}",
        f"subprocess_1_hashseed=101 semantic_sha256={sem1}",
        f"subprocess_2_hashseed=202 semantic_sha256={sem2}",
        f"deterministic_semantic_match={sem1 == sem2}",
        f"contracts_extracted={len(sp['contracts'])} ({', '.join(sorted(sp['contracts'].keys()))})",
        f"derived_feature_specs_count={len(sp['derived_feature_specs'])}",
        f"fn_origin_verified_inside_repo={d1['machine_local_origins']['fn_origin_file']}",
    ]
    for sc in sp["numerical_scenarios"]:
        lines.append(f"scenario inputs={sc['inputs']} expected={sc['expected_kwh']} actual={sc['actual_kwh']} passed={sc['passed']}")
    lines.append(f"output_json={out_json}")
    lines.append("PUBLICATION_GATE_CONTRACT_EXTRACTION_OK")

    log_text = "\n".join(lines) + "\n"
    out_log.write_text(log_text, encoding="utf-8")
    sys.stdout.write(log_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

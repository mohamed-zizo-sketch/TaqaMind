"""Final Publication Gate Validator for Food & Beverage Research (FA-G01 through FA-G04)."""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl


class GateValidationError(ValueError):
    """Raised when a collection record, schema, revision, target, or linkage fails."""


TASK_SPECS: dict[str, dict[str, Any]] = {
    "bakery_waste_v1": {
        "kind_prefix": "waste",
        "target_col": "waste_quantity_kg",
        "target_unit": "kg",
        "required_inputs": ("factory_id", "batch_id", "production_line_id", "production_timestamp", "product_category", "planned_batch_quantity_kg", "planned_raw_material_kg", "planned_processing_temp_c", "planned_processing_duration_min", "record_revision"),
        "optional_inputs": ("planned_shift", "is_changeover_batch", "flour_moisture_pct"),
        "denom_col": "planned_batch_quantity_kg",
    },
    "dairy_waste_v1": {
        "kind_prefix": "waste",
        "target_col": "waste_quantity_kg",
        "target_unit": "kg",
        "required_inputs": ("factory_id", "batch_id", "production_line_id", "production_timestamp", "product_category", "planned_batch_quantity_kg", "planned_processing_temp_c", "planned_processing_duration_min", "record_revision"),
        "optional_inputs": ("cip_cycle_preceding", "raw_milk_total_solids_pct"),
        "denom_col": "planned_batch_quantity_kg",
    },
    "beverage_waste_v1": {
        "kind_prefix": "waste",
        "target_col": "waste_quantity_l",
        "target_unit": "L",
        "required_inputs": ("factory_id", "batch_id", "production_line_id", "production_timestamp", "product_category", "planned_batch_volume_l", "planned_processing_temp_c", "planned_processing_duration_min", "record_revision"),
        "optional_inputs": ("target_ph_level", "container_size_ml", "is_format_changeover"),
        "denom_col": "planned_batch_volume_l",
    },
    "bakery_energy_v2": {
        "kind_prefix": "energy",
        "target_col": "total_electrical_energy_kwh",
        "target_unit": "kWh",
        "required_inputs": ("factory_id", "batch_id", "production_line_id", "machine_id", "measurement_boundary_id", "production_timestamp", "product_category", "planned_batch_quantity_kg", "machine_rated_power_kw", "planned_operating_duration_hr", "oven_heating_type", "planned_processing_temp_c", "record_revision"),
        "optional_inputs": ("planned_utilization_pct", "ambient_temp_c", "planned_dough_mass_kg"),
        "allowed_categories": {"oven_heating_type": {"electric", "gas", "hybrid"}},
        "denom_col": "planned_batch_quantity_kg",
    },
    "dairy_energy_v2": {
        "kind_prefix": "energy",
        "target_col": "total_electrical_energy_kwh",
        "target_unit": "kWh",
        "required_inputs": ("factory_id", "batch_id", "production_line_id", "machine_id", "measurement_boundary_id", "production_timestamp", "product_category", "planned_batch_quantity_kg", "machine_rated_power_kw", "planned_operating_duration_hr", "chiller_stage_type", "planned_pasteurization_temp_c", "record_revision"),
        "optional_inputs": ("planned_utilization_pct", "ambient_temp_c", "chilled_storage_duration_hr"),
        "allowed_categories": {"chiller_stage_type": {"glycol", "direct", "co2", "ammonia"}},
        "denom_col": "planned_batch_quantity_kg",
    },
    "beverage_energy_v2": {
        "kind_prefix": "energy",
        "target_col": "total_electrical_energy_kwh",
        "target_unit": "kWh",
        "required_inputs": ("factory_id", "batch_id", "production_line_id", "machine_id", "measurement_boundary_id", "production_timestamp", "product_category", "planned_batch_quantity_kg", "machine_rated_power_kw", "planned_operating_duration_hr", "packaging_line_type", "planned_line_speed_bph", "record_revision"),
        "optional_inputs": ("planned_utilization_pct", "ambient_temp_c", "carbonation_co2_volumes"),
        "allowed_categories": {"packaging_line_type": {"pet", "glass", "can", "aseptic"}},
        "denom_col": "planned_batch_quantity_kg",
    },
}

ALL_TARGET_COLS = {"waste_quantity_kg", "waste_quantity_l", "total_electrical_energy_kwh"}
VALID_TARGET_STATUSES = {"UNCONFIRMED", "REQUIRES_CLARIFICATION", "CONFIRMED"}
VALID_VALIDITY_STATUSES = {"VALID", "SUPERSEDED", "INVALID"}
ALT_ENERGY_MEASUREMENT_METHODS = {"interval_meter_kwh", "calibrated_submeter_direct"}

POSITIVE_NUMERIC_FIELDS = (
    "planned_batch_quantity_kg",
    "planned_raw_material_kg",
    "planned_batch_volume_l",
    "machine_rated_power_kw",
    "planned_operating_duration_hr",
    "planned_processing_duration_min",
    "planned_line_speed_bph",
    "planned_dough_mass_kg",
    "chilled_storage_duration_hr",
    "container_size_ml",
    "carbonation_co2_volumes",
)
PCT_0_100_FIELDS = ("flour_moisture_pct", "raw_milk_total_solids_pct")
GENERAL_FINITE_NUMERIC_FIELDS = (
    "planned_processing_temp_c",
    "planned_pasteurization_temp_c",
    "ambient_temp_c",
    "target_ph_level",
)


def _parse_offset_aware_ts(val: Any, field: str) -> datetime:
    if not val or not isinstance(val, str):
        raise GateValidationError(f"MISSING_OR_INVALID_TIMESTAMP: {field}")
    try:
        dt = datetime.fromisoformat(val)
    except ValueError as exc:
        raise GateValidationError(f"MALFORMED_TIMESTAMP: {field}={val!r}") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise GateValidationError(f"NAIVE_TIMESTAMP_MISSING_OFFSET: {field}={val!r}")
    return dt


def _check_strict_revision(rec: dict[str, Any]) -> int:
    if "record_revision" not in rec or rec["record_revision"] is None:
        raise GateValidationError("MISSING_RECORD_REVISION")
    rev = rec["record_revision"]
    if isinstance(rev, bool) or not isinstance(rev, int):
        raise GateValidationError(f"INVALID_REVISION_TYPE: {rev!r}")
    if rev < 1:
        raise GateValidationError(f"NON_POSITIVE_REVISION: {rev}")
    return rev


def _check_finite_number(val: Any, field: str, *, allow_numeric_strings: bool = True) -> float:
    if isinstance(val, bool):
        raise GateValidationError(f"BOOLEAN_AS_NUMERIC: {field}")
    if isinstance(val, str):
        if not allow_numeric_strings:
            raise GateValidationError(f"STRING_NOT_ALLOWED_AS_NUMERIC: {field}={val!r}")
        stripped = val.strip()
        if not stripped:
            raise GateValidationError(f"EMPTY_NUMERIC_STRING: {field}")
        try:
            fval = float(stripped)
        except ValueError as exc:
            raise GateValidationError(f"INVALID_NUMERIC_STRING: {field}={val!r}") from exc
    elif isinstance(val, (int, float)):
        fval = float(val)
    else:
        raise GateValidationError(f"INVALID_NUMERIC_TYPE: {field}={val!r}")
    if not math.isfinite(fval):
        raise GateValidationError(f"NON_FINITE_NUMERIC: {field}={val!r}")
    return fval


def validate_record(
    rec: dict[str, Any],
    *,
    task_key: str | None,
    kind: str,
    require_training_eligible: bool = False,
    seen_keys: set[tuple[str, ...]] | None = None,
    allow_numeric_strings: bool = True,
) -> str:
    if not task_key or task_key not in TASK_SPECS:
        raise GateValidationError(f"MISSING_OR_UNKNOWN_TASK_KEY: {task_key!r}")
    spec = TASK_SPECS[task_key]

    if not kind.startswith(spec["kind_prefix"]):
        raise GateValidationError(f"TASK_KIND_MISMATCH: task={task_key}, kind={kind}")

    # Strict revision validation & correction_reason consistently across inputs and outcomes (FA-G02)
    rev = _check_strict_revision(rec)
    if rev > 1 and (not rec.get("correction_reason") or str(rec["correction_reason"]).strip() == ""):
        raise GateValidationError("MISSING_CORRECTION_REASON_FOR_REVISION")

    # Required identities
    for req_id in ("factory_id", "batch_id"):
        if not rec.get(req_id) or str(rec[req_id]).strip() == "":
            raise GateValidationError(f"MISSING_REQUIRED_IDENTITY: {req_id}")

    if kind.endswith("_inputs"):
        for k in rec:
            if k.startswith("actual_") or k.startswith("meter_") or k in ALL_TARGET_COLS:
                raise GateValidationError(f"POST_CUTOFF_FIELD_IN_INPUTS: {k}")

        for req in spec["required_inputs"]:
            if req not in rec or rec[req] is None or str(rec[req]).strip() == "":
                raise GateValidationError(f"MISSING_REQUIRED_INPUT: {req}")

        _parse_offset_aware_ts(rec["production_timestamp"], "production_timestamp")

        for cat_col, allowed in spec.get("allowed_categories", {}).items():
            if rec.get(cat_col) not in allowed:
                raise GateValidationError(f"INVALID_CATEGORY: {cat_col}={rec.get(cat_col)!r}")

        # Numeric checks across all task numeric fields (FA-G01)
        task_fields = set(spec["required_inputs"]) | set(spec["optional_inputs"])
        for num_f in POSITIVE_NUMERIC_FIELDS:
            if num_f in task_fields and rec.get(num_f) is not None and rec.get(num_f) != "":
                if _check_finite_number(rec[num_f], num_f, allow_numeric_strings=allow_numeric_strings) <= 0.0:
                    raise GateValidationError(f"NON_POSITIVE_NUMERIC: {num_f}={rec[num_f]}")

        for pct_f in PCT_0_100_FIELDS:
            if pct_f in task_fields and rec.get(pct_f) is not None and rec.get(pct_f) != "":
                p = _check_finite_number(rec[pct_f], pct_f, allow_numeric_strings=allow_numeric_strings)
                if p < 0.0 or p > 100.0:
                    raise GateValidationError(f"INVALID_PERCENTAGE: {pct_f}={p}")

        for gen_f in GENERAL_FINITE_NUMERIC_FIELDS:
            if gen_f in task_fields and rec.get(gen_f) is not None and rec.get(gen_f) != "":
                _check_finite_number(rec[gen_f], gen_f, allow_numeric_strings=allow_numeric_strings)

        if rec.get("planned_utilization_pct") is not None and rec.get("planned_utilization_pct") != "":
            u = _check_finite_number(rec["planned_utilization_pct"], "planned_utilization_pct", allow_numeric_strings=allow_numeric_strings)
            if u < 1.0 or u > 100.0:
                raise GateValidationError(f"INVALID_UTILIZATION: {u}")

        if rec.get("unit") is not None and rec["unit"] != spec["target_unit"]:
            raise GateValidationError(f"INCOMPATIBLE_UNIT: {rec['unit']} != {spec['target_unit']}")

    elif kind.endswith("_outcomes"):
        present_targets = [t for t in ALL_TARGET_COLS if t in rec and rec[t] is not None]
        if len(present_targets) > 1:
            raise GateValidationError(f"AMBIGUOUS_MULTIPLE_TARGETS: {present_targets}")
        expected_t = spec["target_col"]
        mismatched = [t for t in present_targets if t != expected_t]
        if mismatched:
            raise GateValidationError(f"MISMATCHED_TARGET_FOR_TASK: expected={expected_t}, got={mismatched}")
        if expected_t not in rec or rec[expected_t] is None or rec[expected_t] == "":
            raise GateValidationError(f"MISSING_MEASURED_TARGET: {expected_t}")
        tot = _check_finite_number(rec[expected_t], expected_t, allow_numeric_strings=allow_numeric_strings)
        if tot < 0.0:
            raise GateValidationError(f"NEGATIVE_TARGET: {expected_t}")

        if rec.get("target_unit") is not None and rec["target_unit"] != spec["target_unit"]:
            raise GateValidationError(f"INCOMPATIBLE_TARGET_UNIT: {rec['target_unit']} != {spec['target_unit']}")

        tstatus = rec.get("target_status")
        if tstatus not in VALID_TARGET_STATUSES:
            raise GateValidationError(f"INVALID_TARGET_STATUS: {tstatus!r}")

        if require_training_eligible:
            if "measurement_validity_status" not in rec or rec["measurement_validity_status"] is None:
                raise GateValidationError("MISSING_MEASUREMENT_VALIDITY_STATUS")
            vstatus = rec["measurement_validity_status"]
        else:
            vstatus = rec.get("measurement_validity_status", "VALID")
        if vstatus not in VALID_VALIDITY_STATUSES:
            raise GateValidationError(f"INVALID_MEASUREMENT_VALIDITY_STATUS: {vstatus!r}")

        if require_training_eligible:
            if tstatus != "CONFIRMED":
                raise GateValidationError(f"UNQUALIFIED_FOR_TRAINING_TARGET_STATUS: {tstatus}")
            if vstatus != "VALID":
                raise GateValidationError(f"UNQUALIFIED_FOR_TRAINING_VALIDITY: {vstatus}")

        if spec["kind_prefix"] == "energy":
            for req_energy_id in ("machine_id", "measurement_boundary_id"):
                if not rec.get(req_energy_id) or str(rec[req_energy_id]).strip() == "":
                    raise GateValidationError(f"MISSING_ENERGY_IDENTITY: {req_energy_id}")

            t_start = _parse_offset_aware_ts(rec.get("measurement_start_ts"), "measurement_start_ts")
            t_end = _parse_offset_aware_ts(rec.get("measurement_end_ts"), "measurement_end_ts")
            if t_end <= t_start:
                raise GateValidationError("INVALID_MEASUREMENT_PERIOD: end <= start")
            if rec.get("actual_outcome_availability_ts"):
                t_avail = _parse_offset_aware_ts(rec["actual_outcome_availability_ts"], "actual_outcome_availability_ts")
                if t_avail < t_end:
                    raise GateValidationError("AVAILABILITY_BEFORE_MEASUREMENT_END")

            method = rec.get("measurement_method")
            has_start = rec.get("meter_start_kwh") is not None and rec.get("meter_start_kwh") != ""
            has_end = rec.get("meter_end_kwh") is not None and rec.get("meter_end_kwh") != ""

            if method == "cumulative_register_diff" or has_start or has_end:
                if not (has_start and has_end):
                    raise GateValidationError("INCOMPLETE_CUMULATIVE_REGISTER_EVIDENCE")
                if not rec.get("meter_id") or str(rec["meter_id"]).strip() == "":
                    raise GateValidationError("MISSING_ENERGY_IDENTITY: meter_id")
                m0 = _check_finite_number(rec["meter_start_kwh"], "meter_start_kwh", allow_numeric_strings=allow_numeric_strings)
                m1 = _check_finite_number(rec["meter_end_kwh"], "meter_end_kwh", allow_numeric_strings=allow_numeric_strings)
                if m0 < 0.0 or m1 < 0.0:
                    raise GateValidationError("NEGATIVE_METER_REGISTER")
                if m1 >= m0:
                    reconstructed = m1 - m0
                    if abs(reconstructed - tot) > 1e-6:
                        raise GateValidationError(f"METER_RECONCILIATION_MISMATCH: diff={reconstructed} != target={tot}")
                else:
                    if rec.get("rollover_reconciled") is not True or rec.get("rollover_max_register_kwh") is None:
                        raise GateValidationError("METER_ROLLBACK_WITHOUT_RECONCILIATION_EVIDENCE")
                    max_reg = _check_finite_number(rec["rollover_max_register_kwh"], "rollover_max_register_kwh", allow_numeric_strings=allow_numeric_strings)
                    if max_reg <= 0.0 or m0 > max_reg or m1 > max_reg:
                        raise GateValidationError(f"INVALID_ROLLOVER_REGISTER_DOMAIN: max_reg={max_reg}, m0={m0}, m1={m1}")
                    reconstructed = (max_reg - m0) + m1
                    if not math.isfinite(reconstructed) or reconstructed < 0.0:
                        raise GateValidationError("NON_FINITE_RECONSTRUCTED_ENERGY")
                    if abs(reconstructed - tot) > 1e-6:
                        raise GateValidationError(f"ROLLOVER_RECONCILIATION_MISMATCH: reconstructed={reconstructed} != target={tot}")
            elif method in ALT_ENERGY_MEASUREMENT_METHODS:
                if require_training_eligible:
                    if not rec.get("meter_id") or str(rec["meter_id"]).strip() == "":
                        raise GateValidationError("MISSING_ENERGY_IDENTITY: meter_id")
                    if not rec.get("measurement_qualification_source") or str(rec["measurement_qualification_source"]).strip() == "":
                        raise GateValidationError("MISSING_QUALIFICATION_PROVENANCE: measurement_qualification_source")
            else:
                if require_training_eligible:
                    raise GateValidationError("MISSING_MEASUREMENT_QUALIFICATION_EVIDENCE")
        else:
            _parse_offset_aware_ts(rec.get("measurement_timestamp"), "measurement_timestamp")

    else:
        raise GateValidationError(f"UNKNOWN_KIND: {kind}")

    if seen_keys is not None:
        key = (str(rec["factory_id"]), str(rec["batch_id"]), str(rec.get("machine_id", "")), str(rec.get("measurement_boundary_id", "")), str(rev))
        if key in seen_keys:
            raise GateValidationError(f"DUPLICATE_OBSERVATION_IDENTITY: {key}")
        seen_keys.add(key)

    return "QUALIFIED_REFERENCE_RECORD" if (kind.endswith("_outcomes") and require_training_eligible) else "VALID_COLLECTION"


def link_and_verify_energy_topology(
    inp: dict[str, Any],
    outcomes: list[dict[str, Any]],
    *,
    meter_register: dict[str, dict[str, str | None]],
) -> list[dict[str, Any]]:
    """Bounded research linkage check for Energy V2: boundary->meter, pairwise interval overlap, and parent-child double count."""
    if any(o.get("factory_id") != inp.get("factory_id") for o in outcomes):
        raise GateValidationError("CROSS_FACTORY_JOIN_CONFLICT")
    if any(o.get("task_key") and inp.get("task_key") and o["task_key"] != inp["task_key"] for o in outcomes):
        raise GateValidationError("CROSS_TASK_JOIN_CONFLICT")

    matching = [
        o for o in outcomes
        if o.get("batch_id") == inp.get("batch_id")
        and o.get("machine_id") == inp.get("machine_id")
        and o.get("measurement_boundary_id") == inp.get("measurement_boundary_id")
    ]
    if not matching:
        raise GateValidationError("NO_MATCHING_ENERGY_OUTCOME")

    bnd = str(inp["measurement_boundary_id"])
    if bnd not in meter_register:
        raise GateValidationError(f"UNKNOWN_BOUNDARY: {bnd}")
    expected_meter = meter_register[bnd]["meter_id"]
    for o in matching:
        if o.get("meter_id") != expected_meter:
            raise GateValidationError(f"WRONG_METER_FOR_BOUNDARY: expected={expected_meter}, got={o.get('meter_id')}")

    valid_rows = [o for o in matching if o.get("measurement_validity_status") == "VALID"]
    auth_rows = [o for o in valid_rows if o.get("is_current_authoritative") is True]
    if not auth_rows:
        raise GateValidationError("NO_AUTHORITATIVE_OUTCOME")
    max_rev = max(int(o["record_revision"]) for o in valid_rows)
    if any(int(o["record_revision"]) != max_rev for o in auth_rows):
        raise GateValidationError("STALE_REVISION_MARKED_AUTHORITATIVE")

    intervals: list[tuple[datetime, datetime]] = []
    for o in auth_rows:
        t0 = datetime.fromisoformat(str(o["measurement_start_ts"]))
        t1 = datetime.fromisoformat(str(o["measurement_end_ts"]))
        for s0, s1 in intervals:
            if t0 < s1 and s0 < t1:
                raise GateValidationError("OVERLAPPING_OR_DUPLICATE_AUTHORITATIVE_INTERVAL")
        intervals.append((t0, t1))

    used_meters = {str(o.get("meter_id")) for o in outcomes if o.get("measurement_validity_status") == "VALID" and o.get("is_current_authoritative") is True}
    for m_info in meter_register.values():
        if m_info["meter_id"] in used_meters and m_info.get("parent_meter_id") in used_meters:
            raise GateValidationError(f"PARENT_CHILD_METER_DOUBLE_COUNTING: {m_info['meter_id']} & {m_info['parent_meter_id']}")

    return auth_rows


def _run_neg_case(cid: str, expected_err: str, fn, sink: list[list[str]]) -> None:
    try:
        obs = fn()
        sink.append([cid, "Behavioral_Negative", expected_err, f"UNEXPECTED_SUCCESS:{obs}", "FAIL"])
        raise AssertionError(f"{cid}: expected {expected_err}, got {obs}")
    except GateValidationError as exc:
        ok = expected_err in str(exc)
        sink.append([cid, "Behavioral_Negative", expected_err, str(exc), "PASS" if ok else "FAIL"])
        if not ok:
            raise AssertionError(f"{cid}: expected {expected_err}, got {exc}") from exc


def parse_args() -> argparse.Namespace:
    base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Execute Food & Beverage Final Publication Gate verification.")
    parser.add_argument("--base-dir", type=Path, default=base)
    parser.add_argument("--f-package-dir", type=Path, default=base.parent / "Food_Beverage_Data_Research_F" / "04_Corrected_Collection_Package")
    parser.add_argument("--f-dict-xlsx", type=Path, default=base.parent / "Food_Beverage_Data_Research_F" / "03_Final_Matrices_and_Readiness" / "FB_Final_Industrial_Field_Dictionary.xlsx")
    parser.add_argument("--mutate-broken", action="store_true", help="Intentionally use broken validator for mutation test.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    base = args.base_dir.resolve()
    out_dir = base / "02_Corrected_Validation"
    out_dir.mkdir(parents=True, exist_ok=True)

    def _broken_accept_all(*a, **kw) -> str:
        return "QUALIFIED_REFERENCE_RECORD" if (kw.get("kind", "").endswith("_outcomes") and kw.get("require_training_eligible")) else "VALID_COLLECTION"

    active_validator = _broken_accept_all if args.mutate_broken else validate_record

    structural_rows: list[list[str]] = []
    behavioral_rows: list[list[str]] = []
    meta_rows: list[list[str]] = []

    # 1. Structural & cross-artifact consistency checks (Checkpoint F empty templates + 62-field dictionary + TASK_SPECS parity)
    meta = json.loads((args.f_package_dir / "CSV" / "fb_csv_template_metadata.json").read_text(encoding="utf-8"))
    wb_d = openpyxl.load_workbook(args.f_dict_xlsx)
    ws_d = wb_d.active
    dhdr = [c.value for c in ws_d[1]]
    fn_idx = dhdr.index("field_name")
    dict_fields = {str(ws_d.cell(row=r, column=fn_idx + 1).value) for r in range(2, ws_d.max_row + 1)}

    for fname, cols in meta["templates"].items():
        rows = list(csv.reader((args.f_package_dir / "CSV" / fname).open(encoding="utf-8")))
        ok = len(rows) == 1 and rows[0] == cols and all(c in dict_fields for c in cols)
        structural_rows.append([f"STRUCT_CSV_{fname}", "Structural", "empty_headers_and_dict_coverage", f"rows={len(rows)}", "PASS" if ok else "FAIL"])

    for sub, wb_name in [("bakery", "FB_Bakery_Factory_Data_Collection.xlsx"), ("dairy", "FB_Dairy_Factory_Data_Collection.xlsx"), ("beverage", "FB_Beverage_Factory_Data_Collection.xlsx")]:
        wb = openpyxl.load_workbook(args.f_package_dir / "Excel" / wb_name)
        for sh, k in [("Waste_Inputs", "waste_inputs"), ("Waste_Actual_Outcomes", "waste_actual_outcomes"), ("Energy_Inputs", "energy_inputs"), ("Energy_Actual_Outcomes", "energy_actual_outcomes")]:
            ws = wb[sh]
            hdr = [c.value for c in ws[1]]
            ok = ws.max_row == 1 and hdr == meta["templates"][f"fb_{sub}_{k}_template.csv"]
            structural_rows.append([f"STRUCT_XLSX_{sub}_{sh}", "Structural", "empty_sheet_parity", f"max_row={ws.max_row}", "PASS" if ok else "FAIL"])

    # Cross-artifact TASK_SPECS vs CSV template header parity
    for task_key, spec in TASK_SPECS.items():
        sub, kind_p = task_key.split("_")[0], spec["kind_prefix"]
        csv_cols = set(meta["templates"][f"fb_{sub}_{kind_p}_inputs_template.csv"])
        spec_cols = set(spec["required_inputs"]) | set(spec["optional_inputs"])
        ok = spec_cols == csv_cols
        structural_rows.append([f"STRUCT_TASK_SPEC_PARITY_{task_key}", "Structural", "task_specs_match_csv_headers", f"match={ok}", "PASS" if ok else "FAIL"])

    def run_pos(cid: str, expected: str, fn) -> None:
        obs = fn()
        ok = str(obs) == expected
        behavioral_rows.append([cid, "Behavioral_Positive", expected, str(obs), "PASS" if ok else "FAIL"])
        if not ok:
            raise AssertionError(f"{cid}: expected {expected}, got {obs}")

    def run_neg(cid: str, expected_err: str, fn) -> None:
        _run_neg_case(cid, expected_err, fn, behavioral_rows)

    valid_win = {
        "factory_id": "F1", "batch_id": "B1", "production_line_id": "L1",
        "production_timestamp": "2026-12-01T06:00:00+02:00", "product_category": "bread",
        "planned_batch_quantity_kg": 100.0, "planned_raw_material_kg": 110.0,
        "planned_processing_temp_c": 220.0, "planned_processing_duration_min": 45.0,
        "record_revision": 1,
    }
    valid_wout = {
        "factory_id": "F1", "batch_id": "B1", "waste_quantity_kg": 4.2,
        "measurement_timestamp": "2026-12-01T08:00:00+02:00",
        "target_status": "CONFIRMED", "measurement_validity_status": "VALID",
        "is_current_authoritative": True, "record_revision": 1,
    }
    valid_ein = {
        "factory_id": "F1", "batch_id": "B1", "production_line_id": "L1",
        "machine_id": "M1", "measurement_boundary_id": "BND-1",
        "production_timestamp": "2026-12-01T06:00:00+02:00", "product_category": "bread",
        "planned_batch_quantity_kg": 100.0, "machine_rated_power_kw": 50.0,
        "planned_operating_duration_hr": 2.0, "oven_heating_type": "gas",
        "planned_processing_temp_c": 240.0, "record_revision": 1,
    }
    valid_eout = {
        "factory_id": "F1", "batch_id": "B1", "machine_id": "M1",
        "measurement_boundary_id": "BND-1", "meter_id": "MTR-1",
        "total_electrical_energy_kwh": 42.0, "meter_start_kwh": 100.0, "meter_end_kwh": 142.0,
        "measurement_start_ts": "2026-12-01T06:00:00+02:00", "measurement_end_ts": "2026-12-01T08:00:00+02:00",
        "actual_outcome_availability_ts": "2026-12-01T08:05:00+02:00",
        "target_status": "CONFIRMED", "measurement_validity_status": "VALID",
        "is_current_authoritative": True, "record_revision": 1,
    }

    # Positive cases
    run_pos("POS_BAKERY_WASTE_IN", "VALID_COLLECTION", lambda: active_validator(dict(valid_win), task_key="bakery_waste_v1", kind="waste_inputs"))
    run_pos("POS_CSV_NUMERIC_STRING_NORM", "VALID_COLLECTION", lambda: active_validator({**valid_win, "planned_processing_temp_c": " 240.5 "}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_pos("POS_INPUT_REV2_WITH_REASON", "VALID_COLLECTION", lambda: active_validator({**valid_win, "record_revision": 2, "correction_reason": "Corrected oven setpoint"}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_pos("POS_GENUINE_ZERO_WASTE_QUALIFIED", "QUALIFIED_REFERENCE_RECORD", lambda: active_validator({**valid_wout, "waste_quantity_kg": 0.0}, task_key="bakery_waste_v1", kind="waste_outcomes", require_training_eligible=True))
    run_pos("POS_UNCONFIRMED_COLLECTABLE", "VALID_COLLECTION", lambda: active_validator({**valid_wout, "target_status": "UNCONFIRMED"}, task_key="bakery_waste_v1", kind="waste_outcomes", require_training_eligible=False))
    run_pos("POS_DST_OFFSET_CAIRO_PLUS03", "QUALIFIED_REFERENCE_RECORD", lambda: active_validator({**valid_wout, "measurement_timestamp": "2026-07-01T10:00:00+03:00"}, task_key="bakery_waste_v1", kind="waste_outcomes", require_training_eligible=True))
    run_pos("POS_NORMAL_METER_INCREASE", "QUALIFIED_REFERENCE_RECORD", lambda: active_validator({**valid_eout, "meter_start_kwh": 100.0, "meter_end_kwh": 101.0, "total_electrical_energy_kwh": 1.0}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_pos("POS_MEASURED_ZERO_ENERGY", "QUALIFIED_REFERENCE_RECORD", lambda: active_validator({**valid_eout, "meter_start_kwh": 100.0, "meter_end_kwh": 100.0, "total_electrical_energy_kwh": 0.0}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_pos("POS_DOCUMENTED_ROLLOVER", "QUALIFIED_REFERENCE_RECORD", lambda: active_validator({**valid_eout, "meter_start_kwh": 9990.0, "meter_end_kwh": 32.0, "rollover_max_register_kwh": 10000.0, "rollover_reconciled": True}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_pos("POS_ALT_ENERGY_METHOD_INTERVAL", "QUALIFIED_REFERENCE_RECORD", lambda: active_validator({k: v for k, v in valid_eout.items() if k not in ("meter_start_kwh", "meter_end_kwh")} | {"measurement_method": "interval_meter_kwh", "measurement_qualification_source": "SCADA_INTERVAL_CERT_01"}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))

    # Prior & FA-G01..FA-G04 negative regression cases
    run_neg("NEG_FA02_MISSING_REQUIRED_INPUT", "MISSING_REQUIRED_INPUT", lambda: active_validator({"factory_id": "F1", "batch_id": "B1", "record_revision": 1}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA03_NEGATIVE_REVISION", "NON_POSITIVE_REVISION", lambda: active_validator({**valid_win, "record_revision": -1}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA03_BOOL_REVISION", "INVALID_REVISION_TYPE", lambda: active_validator({**valid_win, "record_revision": True}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA03_FLOAT_REVISION", "INVALID_REVISION_TYPE", lambda: active_validator({**valid_win, "record_revision": 1.5}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA03_REV2_NO_REASON", "MISSING_CORRECTION_REASON_FOR_REVISION", lambda: active_validator({**valid_wout, "record_revision": 2}, task_key="bakery_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_FA04_MALFORMED_TS", "MALFORMED_TIMESTAMP", lambda: active_validator({**valid_wout, "measurement_timestamp": "garbage"}, task_key="bakery_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_FA04_NAIVE_TS", "NAIVE_TIMESTAMP_MISSING_OFFSET", lambda: active_validator({**valid_wout, "measurement_timestamp": "2026-12-01T10:00:00"}, task_key="bakery_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_FA04_INVALID_TARGET_STATUS", "INVALID_TARGET_STATUS", lambda: active_validator({**valid_wout, "target_status": "INVALID"}, task_key="bakery_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_FA04_UNCONFIRMED_NOT_QUALIFIED", "UNQUALIFIED_FOR_TRAINING_TARGET_STATUS", lambda: active_validator({**valid_wout, "target_status": "UNCONFIRMED"}, task_key="bakery_waste_v1", kind="waste_outcomes", require_training_eligible=True))
    run_neg("NEG_FA05_WRONG_TARGET_FOR_WASTE", "MISMATCHED_TARGET_FOR_TASK", lambda: active_validator({**valid_wout, "waste_quantity_kg": None, "total_electrical_energy_kwh": 1.0}, task_key="bakery_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_FA05_BEVERAGE_WRONG_UNIT_TARGET", "MISMATCHED_TARGET_FOR_TASK", lambda: active_validator(dict(valid_wout), task_key="beverage_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_FA05_MISSING_TASK_KEY", "MISSING_OR_UNKNOWN_TASK_KEY", lambda: active_validator(dict(valid_wout), task_key=None, kind="waste_outcomes"))
    run_neg("NEG_FA05_AMBIGUOUS_TARGETS", "AMBIGUOUS_MULTIPLE_TARGETS", lambda: active_validator({**valid_wout, "total_electrical_energy_kwh": 10.0}, task_key="bakery_waste_v1", kind="waste_outcomes"))
    run_neg("NEG_NON_POSITIVE_DENOM", "NON_POSITIVE_NUMERIC", lambda: active_validator({**valid_win, "planned_batch_quantity_kg": 0.0}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_BOOL_AS_NUMERIC", "BOOLEAN_AS_NUMERIC", lambda: active_validator({**valid_ein, "planned_utilization_pct": True}, task_key="bakery_energy_v2", kind="energy_inputs"))
    run_neg("NEG_INVALID_UTILIZATION", "INVALID_UTILIZATION", lambda: active_validator({**valid_ein, "planned_utilization_pct": 120.0}, task_key="bakery_energy_v2", kind="energy_inputs"))
    run_neg("NEG_POST_CUTOFF_IN_INPUTS", "POST_CUTOFF_FIELD_IN_INPUTS", lambda: active_validator({**valid_win, "waste_quantity_kg": 5.0}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_METER_ROLLBACK_NO_EVIDENCE", "METER_ROLLBACK_WITHOUT_RECONCILIATION_EVIDENCE", lambda: active_validator({**valid_eout, "meter_start_kwh": 200.0, "meter_end_kwh": 150.0}, task_key="bakery_energy_v2", kind="energy_outcomes"))

    # FA-G01..FA-G04 targeted regressions
    run_neg("NEG_FA_G01_TEMP_GARBAGE", "INVALID_NUMERIC_STRING", lambda: active_validator({**valid_win, "planned_processing_temp_c": "garbage"}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA_G01_OPT_PCT_GARBAGE", "INVALID_NUMERIC_STRING", lambda: active_validator({**valid_win, "flour_moisture_pct": "garbage"}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA_G01_TEMP_BOOL", "BOOLEAN_AS_NUMERIC", lambda: active_validator({**valid_win, "planned_processing_temp_c": True}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA_G02_INPUT_REV2_NO_REASON", "MISSING_CORRECTION_REASON_FOR_REVISION", lambda: active_validator({**valid_win, "record_revision": 2}, task_key="bakery_waste_v1", kind="waste_inputs"))
    run_neg("NEG_FA_G03_ENERGY_MISMATCH", "METER_RECONCILIATION_MISMATCH", lambda: active_validator({**valid_eout, "total_electrical_energy_kwh": 999.0, "meter_start_kwh": 100.0, "meter_end_kwh": 101.0}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_neg("NEG_FA_G03_MISSING_ENERGY_ID", "MISSING_ENERGY_IDENTITY", lambda: active_validator({k: v for k, v in valid_eout.items() if k != "machine_id"}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_neg("NEG_FA_G03_MISSING_QUAL_STATUS", "MISSING_MEASUREMENT_VALIDITY_STATUS", lambda: active_validator({k: v for k, v in valid_eout.items() if k != "measurement_validity_status"}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_neg("NEG_FA_G03_MISSING_QUAL_EVIDENCE", "MISSING_MEASUREMENT_QUALIFICATION_EVIDENCE", lambda: active_validator({k: v for k, v in valid_eout.items() if k not in ("meter_start_kwh", "meter_end_kwh")}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_neg("NEG_FA_G04_NONFINITE_ROLLOVER_NAN", "NON_FINITE_NUMERIC", lambda: active_validator({**valid_eout, "meter_start_kwh": 100.0, "meter_end_kwh": 1.0, "rollover_max_register_kwh": float("nan"), "rollover_reconciled": True}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))
    run_neg("NEG_FA_G04_INVALID_ROLLOVER_DOMAIN", "INVALID_ROLLOVER_REGISTER_DOMAIN", lambda: active_validator({**valid_eout, "meter_start_kwh": 100.0, "meter_end_kwh": 1.0, "rollover_max_register_kwh": 50.0, "rollover_reconciled": True}, task_key="bakery_energy_v2", kind="energy_outcomes", require_training_eligible=True))

    # Topology & linkage tests (FA06 bounded demonstration)
    reg = {
        "BND-1": {"meter_id": "MTR-1", "parent_meter_id": "MTR-LINE"},
        "BND-LINE": {"meter_id": "MTR-LINE", "parent_meter_id": None},
    }
    non_ov_1 = {**valid_eout, "measurement_start_ts": "2026-12-01T06:00:00+02:00", "measurement_end_ts": "2026-12-01T07:00:00+02:00"}
    non_ov_2 = {**valid_eout, "measurement_start_ts": "2026-12-01T07:00:00+02:00", "measurement_end_ts": "2026-12-01T08:00:00+02:00"}
    run_pos("POS_NON_OVERLAPPING_INTERVALS", "2", lambda: len(link_and_verify_energy_topology(valid_ein, [non_ov_1, non_ov_2], meter_register=reg)))
    run_neg("NEG_WRONG_METER_FOR_BOUNDARY", "WRONG_METER_FOR_BOUNDARY", lambda: link_and_verify_energy_topology(valid_ein, [{**valid_eout, "meter_id": "MTR-WRONG"}], meter_register=reg))
    run_neg("NEG_OVERLAPPING_INTERVALS", "OVERLAPPING_OR_DUPLICATE_AUTHORITATIVE_INTERVAL", lambda: link_and_verify_energy_topology(valid_ein, [valid_eout, non_ov_1], meter_register=reg))
    run_neg("NEG_PARENT_CHILD_DOUBLE_COUNT", "PARENT_CHILD_METER_DOUBLE_COUNTING", lambda: link_and_verify_energy_topology(valid_ein, [valid_eout, {**valid_eout, "measurement_boundary_id": "BND-LINE", "meter_id": "MTR-LINE"}], meter_register=reg))
    run_neg("NEG_STALE_REV_AUTHORITATIVE", "STALE_REVISION_MARKED_AUTHORITATIVE", lambda: link_and_verify_energy_topology(valid_ein, [valid_eout, {**valid_eout, "record_revision": 2, "is_current_authoritative": False}], meter_register=reg))
    run_neg("NEG_CROSS_FACTORY_LINKAGE", "CROSS_FACTORY_JOIN_CONFLICT", lambda: link_and_verify_energy_topology(valid_ein, [{**valid_eout, "factory_id": "F2"}], meter_register=reg))

    # 3. Genuine Meta-Tests (invoking the actual negative-test runner & verifying exact subprocess mutation failure)
    if not args.mutate_broken:
        temp_sink: list[list[str]] = []
        inproc_obs = ""
        inproc_ok = False
        try:
            _run_neg_case(
                "NEG_FA_G01_TEMP_GARBAGE",
                "INVALID_NUMERIC_STRING",
                lambda: _broken_accept_all({**valid_win, "planned_processing_temp_c": "garbage"}, task_key="bakery_waste_v1", kind="waste_inputs"),
                temp_sink,
            )
        except AssertionError as exc:
            inproc_obs = str(exc)
            inproc_ok = "NEG_FA_G01_TEMP_GARBAGE: expected INVALID_NUMERIC_STRING, got VALID_COLLECTION" in inproc_obs
        meta_rows.append(["META_INPROC_RUNNER_MUTATION", "MetaVerification", "AssertionError_from_run_neg_case", inproc_obs, "PASS" if inproc_ok else "FAIL"])

        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--base-dir", str(base), "--f-package-dir", str(args.f_package_dir), "--f-dict-xlsx", str(args.f_dict_xlsx), "--mutate-broken"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        expected_diag = "NEG_FA02_MISSING_REQUIRED_INPUT: expected MISSING_REQUIRED_INPUT, got VALID_COLLECTION"
        sub_ok = proc.returncode != 0 and ("AssertionError" in combined) and (expected_diag in combined)
        obs_diag = f"rc={proc.returncode} | {expected_diag if expected_diag in combined else combined[-160:]}"
        meta_rows.append(["META_SUBPROCESS_MUTATION_DIAG", "MetaVerification", f"rc!=0 and {expected_diag}", obs_diag, "PASS" if sub_ok else "FAIL"])

        with open(out_dir / "FB_Final_Publication_Gate_Verification_Cases.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["check_id", "check_kind", "expected"])
            for r in structural_rows + behavioral_rows + meta_rows:
                w.writerow([r[0], r[1], r[2]])

        with open(out_dir / "FB_Final_Publication_Gate_Verification_Results.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["check_id", "check_kind", "expected", "observed", "status"])
            w.writerows(structural_rows + behavioral_rows + meta_rows)

    all_rows = structural_rows + behavioral_rows + meta_rows
    fails = sum(1 for r in all_rows if r[4] != "PASS")
    print(f"FINAL_PUBLICATION_GATE_VERIFICATION: structural={len(structural_rows)}, behavioral={len(behavioral_rows)}, meta={len(meta_rows)}, total={len(all_rows)}, fails={fails}")
    if fails > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

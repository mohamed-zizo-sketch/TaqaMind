"""Hardened research-stage Textile template validator (D-R01, D-R02, E-R01, F-R01).

Research-only factory acquisition specification validator — NOT a production
ingestion engine or authentication/authorization framework.

Explicitly separates:
  - Structural validation (PASS / FAIL / INCOMPLETE / QUARANTINED)
  - Claimed confirmation vs independently established authoritative approval
  - Observation-level validation vs dataset-level training qualification

NOTE ON METER DELTA TOLERANCE:
  RESEARCH_NOMINAL_METER_DELTA_TOLERANCE_KWH (0.05 kWh) is a research-only
  nominal check tolerance for synthetic dry-runs and specification testing.
  It is NOT a universal industrial measurement standard; actual production
  tolerance remains subject to meter resolution, calibration, measurement
  uncertainty, and domain-owner approval (D-TX-02).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import numpy as np

SUPPORTED_TEMPLATE_TYPES = {
    "weaving_waste_v1",
    "knitting_waste_v1",
    "weaving_energy_v2",
    "knitting_energy_v2",
}

SUPPORTED_METERING_BOUNDARIES = {
    "machine_drive_only",
    "drive_plus_auxiliary",
    "drive_plus_compressed_air",
    "sub_panel_group",
}

SUPPORTED_METER_TYPES = {
    "cumulative_unidirectional",
    "bidirectional_signed",
}

SUPPORTED_ZERO_VS_MISSING_FLAGS = {
    "MEASURED_ZERO",
    "POSITIVE",
    "MISSING",
}

SPREADSHEET_ERROR_TOKENS = {
    "#n/a",
    "#value!",
    "#ref!",
    "#div/0!",
    "#name?",
    "#num!",
    "#null!",
    "n/a",
    "na",
    "null",
    "none",
    "nan",
}

EXCEL_DATE_CORRUPTION_RE = re.compile(
    r"^(\d{1,2}[-/](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)|"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[-/]\d{1,2}|"
    r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?)$",
    re.IGNORECASE,
)

# Research-only nominal tolerance (NOT a universal production standard; see module docstring)
RESEARCH_NOMINAL_METER_DELTA_TOLERANCE_KWH = 0.05


def parse_strict_bool(value: Any) -> tuple[bool | None, bool]:
    """Explicit boolean normalization; never uses Python bool('false') == True."""
    if isinstance(value, bool):
        return value, True
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm == "true":
            return True, True
        if norm == "false":
            return False, True
    return None, False


def _is_missing_or_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and np.isnan(value):
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def _is_spreadsheet_error_token(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() in SPREADSHEET_ERROR_TOKENS


def parse_finite_float(value: Any) -> tuple[float | None, str]:
    """Return (float_or_None, status) in {'OK','MISSING','NONFINITE','INVALID'}."""
    if _is_missing_or_blank(value):
        return None, "MISSING"
    if isinstance(value, bool):
        return None, "INVALID"
    if _is_spreadsheet_error_token(value):
        return None, "INVALID"
    try:
        cleaned = value.replace(",", "").strip() if isinstance(value, str) else value
        fval = float(cleaned)
    except (TypeError, ValueError):
        return None, "INVALID"
    if not np.isfinite(fval):
        return None, "NONFINITE"
    return fval, "OK"


def parse_tz_timestamp(value: Any) -> tuple[datetime | None, str]:
    """Parse timezone-aware ISO-8601 timestamp without raising."""
    if _is_missing_or_blank(value):
        return None, "MISSING"
    if _is_spreadsheet_error_token(value) or not isinstance(value, str):
        return None, "INVALID"
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None, "INVALID"
    if dt.tzinfo is None:
        return None, "NAIVE_TZ"
    return dt, "OK"


def _reconcile_outcome_and_flag(
    value: float | None,
    status: str,
    raw_flag: Any,
    add_issue: Any,
) -> None:
    """Bidirectional reconciliation between numeric waste outcome and zero_vs_missing_flag."""
    if _is_missing_or_blank(raw_flag):
        return
    if _is_spreadsheet_error_token(raw_flag):
        add_issue("REJECT", "INVALID_ZERO_VS_MISSING_FLAG", f"Malformed flag: {raw_flag!r}.")
        return
    flag = str(raw_flag).strip().upper()
    if flag not in SUPPORTED_ZERO_VS_MISSING_FLAGS:
        add_issue(
            "REJECT",
            "INVALID_ZERO_VS_MISSING_FLAG",
            f"Unsupported zero_vs_missing_flag={raw_flag!r}; "
            f"expected one of {sorted(SUPPORTED_ZERO_VS_MISSING_FLAGS)}.",
        )
        return
    if status == "MISSING" and flag in {"MEASURED_ZERO", "POSITIVE"}:
        add_issue(
            "REJECT",
            "OUTCOME_VS_ZERO_MISSING_FLAG_CONFLICT",
            f"Missing numeric outcome conflicts with zero_vs_missing_flag={flag!r}.",
        )
    elif status == "OK" and value is not None:
        if value == 0.0 and flag in {"MISSING", "POSITIVE"}:
            add_issue(
                "REJECT",
                "OUTCOME_VS_ZERO_MISSING_FLAG_CONFLICT",
                f"Numeric outcome 0.0 conflicts with zero_vs_missing_flag={flag!r}.",
            )
        elif value > 0.0 and flag in {"MISSING", "MEASURED_ZERO"}:
            add_issue(
                "REJECT",
                "OUTCOME_VS_ZERO_MISSING_FLAG_CONFLICT",
                f"Positive numeric outcome {value} conflicts with zero_vs_missing_flag={flag!r}.",
            )


def validate_collection_record(
    record: dict[str, Any],
    *,
    template_type: str,
    record_stage: str = "completed",
    synthetic_approved_confirmation_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Bounded research template validator (D-R01, D-R02, E-R01, F-R01).

    Args:
        record: Single observation dictionary.
        template_type: One of SUPPORTED_TEMPLATE_TYPES.
        record_stage: 'completed' (default) or 'prospective_incomplete'.
        synthetic_approved_confirmation_ids: Optional RESEARCH-ONLY synthetic
            fixture set simulating externally verified owner approval IDs.
            An input record's self-claimed confirmation_status='APPROVED' alone
            NEVER establishes authoritative scientific qualification.
    """
    issues: list[dict[str, str]] = []

    def _add(disp: str, code: str, detail: str) -> None:
        issues.append({"disposition": disp, "code": code, "detail": detail})

    if template_type not in SUPPORTED_TEMPLATE_TYPES:
        _add(
            "REJECT",
            "UNSUPPORTED_TEMPLATE_TYPE",
            f"Unsupported template_type={template_type!r}; "
            f"expected one of {sorted(SUPPORTED_TEMPLATE_TYPES)}.",
        )
        return {
            "final_disposition": "REJECT",
            "structural_validation": "FAIL",
            "qualification_status": "REJECTED_STRUCTURAL",
            "issues": issues,
        }

    if record_stage not in {"completed", "prospective_incomplete"}:
        _add("REJECT", "UNSUPPORTED_RECORD_STAGE", f"Unsupported record_stage={record_stage!r}.")

    # 1. Explicit mandatory identifiers
    req_ids_map = {
        "weaving_waste_v1": ("factory_id", "machine_id", "batch_record_id"),
        "knitting_waste_v1": ("factory_id", "machine_id", "run_id"),
        "weaving_energy_v2": (
            "factory_id",
            "machine_id",
            "batch_record_id",
            "meter_id",
            "boundary_confirmation_id",
        ),
        "knitting_energy_v2": (
            "factory_id",
            "machine_id",
            "run_id",
            "meter_id",
            "boundary_confirmation_id",
        ),
    }
    for req_id in req_ids_map[template_type]:
        val = record.get(req_id)
        if req_id not in record or _is_missing_or_blank(val) or _is_spreadsheet_error_token(val):
            code = (
                "MISSING_BOUNDARY_CONFIRMATION_ID"
                if req_id == "boundary_confirmation_id"
                else "MISSING_OR_INVALID_REQUIRED_ID"
            )
            _add("REJECT", code, f"Mandatory identifier '{req_id}' is absent, blank, or invalid.")

    # Confirmation reference check (input claim != authoritative scientific approval)
    conf_field = (
        "boundary_confirmation_id"
        if template_type in {"weaving_energy_v2", "knitting_energy_v2"}
        else "target_confirmation_id"
    )
    conf_ref = str(record.get(conf_field, "") or "").strip()
    conf_ref_present = (
        conf_field in record
        and not _is_missing_or_blank(record.get(conf_field))
        and not _is_spreadsheet_error_token(record.get(conf_field))
    )
    if (
        template_type in {"weaving_waste_v1", "knitting_waste_v1"}
        and record_stage == "completed"
        and not conf_ref_present
    ):
        _add(
            "OWNER_CONFIRMATION",
            "MISSING_TARGET_CONFIRMATION_ID",
            "target_confirmation_id is required before scientific qualification.",
        )

    claimed_approved = (
        conf_ref_present
        and str(record.get("confirmation_status", "PENDING")).strip().upper() == "APPROVED"
    )
    synthetic_fixture_approved = (
        conf_ref_present
        and synthetic_approved_confirmation_ids is not None
        and conf_ref in synthetic_approved_confirmation_ids
    )

    # 2. Temporal availability check
    if "prediction_cutoff_utc" in record and "scheduled_start_utc" in record:
        cut_dt, cut_st = parse_tz_timestamp(record.get("prediction_cutoff_utc"))
        sch_dt, sch_st = parse_tz_timestamp(record.get("scheduled_start_utc"))
        if cut_st != "OK" or sch_st != "OK":
            _add(
                "REJECT",
                "INVALID_TEMPORAL_TIMESTAMP",
                f"Timestamps must be timezone-aware ISO-8601 (cutoff={cut_st}, sched={sch_st}).",
            )
        elif cut_dt is not None and sch_dt is not None and cut_dt > sch_dt:
            _add(
                "REJECT",
                "PREDICTION_CUTOFF_AFTER_SCHEDULED_START",
                "prediction_cutoff_utc exceeds scheduled_start_utc (temporal leakage risk).",
            )

    # 3. Weaving Waste V1 checks
    if template_type == "weaving_waste_v1":
        denom, d_st = parse_finite_float(record.get("planned_beam_length_yds"))
        waste, w_st = parse_finite_float(record.get("waste_length_yds"))

        if d_st != "OK" or denom is None or denom <= 0:
            _add(
                "REJECT",
                "INVALID_OR_NONPOSITIVE_DENOMINATOR",
                f"planned_beam_length_yds must be finite > 0 (status={d_st}, val={denom!r}).",
            )

        _reconcile_outcome_and_flag(waste, w_st, record.get("zero_vs_missing_flag"), _add)

        if w_st == "MISSING":
            _add(
                "INCOMPLETE_RECORD",
                "MISSING_MEASURED_WASTE_OUTCOME",
                "waste_length_yds is absent/null (incomplete record; never impute zero).",
            )
        elif w_st in {"NONFINITE", "INVALID"} or (waste is not None and waste < 0):
            _add(
                "REJECT",
                "INVALID_OR_NEGATIVE_WASTE",
                f"waste_length_yds must be finite >= 0 (status={w_st}, val={waste!r}).",
            )
        elif waste is not None and denom is not None and denom > 0 and waste / denom > 1.0:
            _add(
                "QUARANTINE",
                "EXTREME_WASTE_RATIO_GT_100PCT",
                f"waste_length_yds / planned_beam_length_yds = {waste / denom:.4f} > 1.0.",
            )

        if "target_unit" in record and not _is_missing_or_blank(record.get("target_unit")):
            tu = str(record["target_unit"]).strip().lower()
            if tu not in {"yd", "yds", "yards"}:
                _add(
                    "REJECT",
                    "UNIT_COLUMN_MISMATCH",
                    f"target_unit={tu!r} contradicts column 'waste_length_yds' (expected yd).",
                )

    # 4. Knitting Waste V1 checks
    elif template_type == "knitting_waste_v1":
        denom, d_st = parse_finite_float(record.get("planned_qty_kg"))
        waste, w_st = parse_finite_float(record.get("waste_qty_kg"))

        if d_st != "OK" or denom is None or denom <= 0:
            _add(
                "REJECT",
                "INVALID_OR_NONPOSITIVE_DENOMINATOR",
                f"planned_qty_kg must be finite > 0 (status={d_st}, val={denom!r}).",
            )

        _reconcile_outcome_and_flag(waste, w_st, record.get("zero_vs_missing_flag"), _add)

        if w_st == "MISSING":
            _add(
                "INCOMPLETE_RECORD",
                "MISSING_MEASURED_WASTE_OUTCOME",
                "waste_qty_kg is absent/null (incomplete record; never impute zero).",
            )
        elif w_st in {"NONFINITE", "INVALID"} or (waste is not None and waste < 0):
            _add(
                "REJECT",
                "INVALID_OR_NEGATIVE_WASTE",
                f"waste_qty_kg must be finite >= 0 (status={w_st}, val={waste!r}).",
            )
        elif waste is not None and denom is not None and denom > 0 and waste / denom > 1.0:
            _add(
                "QUARANTINE",
                "EXTREME_WASTE_RATIO_GT_100PCT",
                f"waste_qty_kg / planned_qty_kg = {waste / denom:.4f} > 1.0.",
            )

        raw_yc = str(record.get("yarn_count_raw_text", "") or "").strip()
        if raw_yc and EXCEL_DATE_CORRUPTION_RE.match(raw_yc):
            _add(
                "QUARANTINE",
                "YARN_COUNT_EXCEL_DATE_CORRUPTION",
                f"yarn_count_raw_text={raw_yc!r} matches Excel date-corruption pattern.",
            )

        ynum, y_st = parse_finite_float(record.get("yarn_count_numeric"))
        if y_st == "MISSING":
            if record_stage == "completed":
                _add(
                    "INCOMPLETE_RECORD",
                    "MISSING_YARN_COUNT_NUMERIC",
                    "yarn_count_numeric is required for completed Knitting Waste records.",
                )
        elif y_st != "OK" or ynum is None or ynum <= 0:
            _add(
                "REJECT",
                "INVALID_YARN_COUNT_NUMERIC",
                f"yarn_count_numeric must be finite > 0 (status={y_st}, val={ynum!r}).",
            )

        ply, p_st = parse_finite_float(record.get("ply_count"))
        if p_st == "MISSING":
            if record_stage == "completed":
                _add(
                    "INCOMPLETE_RECORD",
                    "MISSING_PLY_COUNT",
                    "ply_count is required for completed Knitting Waste records.",
                )
        elif p_st != "OK" or ply is None or ply < 1 or not float(ply).is_integer():
            _add(
                "REJECT",
                "INVALID_PLY_COUNT",
                f"ply_count must be an integer >= 1 (status={p_st}, val={ply!r}).",
            )

        if "target_unit" in record and not _is_missing_or_blank(record.get("target_unit")):
            tu = str(record["target_unit"]).strip().lower()
            if tu != "kg":
                _add(
                    "REJECT",
                    "UNIT_COLUMN_MISMATCH",
                    f"target_unit={tu!r} contradicts column 'waste_qty_kg' (expected kg).",
                )

    # 5. Weaving & Knitting Energy V2 checks (F-R01)
    elif template_type in {"weaving_energy_v2", "knitting_energy_v2"}:
        # Validate metering_boundary enum (F-R01)
        raw_mb = record.get("metering_boundary")
        if _is_missing_or_blank(raw_mb) or _is_spreadsheet_error_token(raw_mb):
            _add(
                "REJECT",
                "MISSING_OR_INVALID_METERING_BOUNDARY",
                "metering_boundary is required and must be a supported boundary class.",
            )
        else:
            mb = str(raw_mb).strip().lower()
            if mb not in SUPPORTED_METERING_BOUNDARIES:
                _add(
                    "REJECT",
                    "UNSUPPORTED_METERING_BOUNDARY",
                    f"metering_boundary={raw_mb!r} not in {sorted(SUPPORTED_METERING_BOUNDARIES)}.",
                )

        # Validate declared meter_type (default cumulative_unidirectional)
        raw_mt = record.get("meter_type", "cumulative_unidirectional")
        meter_type = str(raw_mt).strip().lower()
        if meter_type not in SUPPORTED_METER_TYPES:
            _add(
                "REJECT",
                "UNSUPPORTED_METER_TYPE",
                f"meter_type={raw_mt!r} not in {sorted(SUPPORTED_METER_TYPES)}.",
            )

        # Validate planned_utilization_pct range (0 < pct <= 100) without 100% default (F-R01)
        util, u_st = parse_finite_float(record.get("planned_utilization_pct"))
        if u_st == "MISSING":
            _add(
                "WARNING",
                "MISSING_PLANNED_UTILIZATION_D_TX_01",
                "planned_utilization_pct missing (D-TX-01 open; no silent 100% default).",
            )
        elif u_st != "OK" or util is None or util <= 0.0 or util > 100.0:
            _add(
                "REJECT",
                "INVALID_PLANNED_UTILIZATION_PCT",
                f"planned_utilization_pct must be in (0, 100] (status={u_st}, val={util!r}).",
            )

        # Timestamps mandatory for completed Energy measurement records
        s_dt, s_ts_st = parse_tz_timestamp(record.get("start_timestamp_utc"))
        e_dt, e_ts_st = parse_tz_timestamp(record.get("end_timestamp_utc"))
        if s_ts_st == "MISSING" or e_ts_st == "MISSING":
            _add(
                "INCOMPLETE_RECORD",
                "MISSING_ENERGY_MEASUREMENT_TIMESTAMPS",
                f"start/end_timestamp_utc required (start={s_ts_st}, end={e_ts_st}).",
            )
        elif s_ts_st != "OK" or e_ts_st != "OK":
            _add(
                "REJECT",
                "INVALID_ENERGY_TIMESTAMP",
                f"start/end_timestamp_utc must be timezone-aware ISO-8601 "
                f"(start={s_ts_st}, end={e_ts_st}).",
            )
        elif s_dt is not None and e_dt is not None and e_dt <= s_dt:
            _add(
                "REJECT",
                "NONPOSITIVE_MEASUREMENT_INTERVAL",
                "end_timestamp_utc must be strictly after start_timestamp_utc.",
            )

        # Register & measured energy reconciliation (F-R01)
        s_reg, s_st = parse_finite_float(record.get("start_register_kwh"))
        e_reg, e_st = parse_finite_float(record.get("end_register_kwh"))
        meas_e, m_st = parse_finite_float(record.get("total_electrical_energy_kwh"))
        raw_roll = record.get("rollover_flag", False)
        roll_bool, roll_ok = parse_strict_bool(raw_roll)
        if not roll_ok:
            _add("REJECT", "INVALID_ROLLOVER_FLAG", f"Non-boolean rollover_flag: {raw_roll!r}.")
            roll_bool = False

        if s_st == "MISSING" or e_st == "MISSING":
            _add(
                "INCOMPLETE_RECORD",
                "MISSING_ENERGY_REGISTER_READINGS",
                f"start/end_register_kwh missing (start={s_st}, end={e_st}).",
            )
        elif s_st != "OK" or e_st != "OK" or s_reg is None or e_reg is None:
            _add(
                "REJECT",
                "INVALID_OR_NONFINITE_REGISTER",
                f"start/end_register_kwh must be finite numbers ({s_st}, {e_st}).",
            )
        elif meter_type == "cumulative_unidirectional" and (s_reg < 0.0 or e_reg < 0.0):
            _add(
                "REJECT",
                "NEGATIVE_CUMULATIVE_REGISTER",
                f"Negative cumulative register readings ({s_reg}, {e_reg}) unsupported for "
                "cumulative_unidirectional meter.",
            )

        if m_st == "MISSING":
            _add(
                "INCOMPLETE_RECORD",
                "MISSING_MEASURED_ENERGY",
                "total_electrical_energy_kwh missing (not qualified as completed measurement).",
            )
        elif m_st in {"INVALID", "NONFINITE"} or (meas_e is not None and meas_e < 0.0):
            _add(
                "REJECT",
                "INVALID_MEASURED_ENERGY",
                f"total_electrical_energy_kwh must be finite >= 0 (status={m_st}).",
            )

        # Rollover authority NEVER bypasses energy reconciliation (F-R01)
        roll_auth = record.get("rollover_authority_ref")
        has_roll_auth = not _is_missing_or_blank(roll_auth) and not _is_spreadsheet_error_token(
            roll_auth
        )
        max_reg, max_st = parse_finite_float(record.get("meter_max_register_kwh"))
        if roll_bool and not has_roll_auth:
            _add(
                "QUARANTINE",
                "UNCONFIRMED_ROLLOVER_AUTHORITY",
                "rollover_flag=True without established meter rollover/reset authority reference.",
            )

        if s_st == "OK" and e_st == "OK" and s_reg is not None and e_reg is not None:
            if roll_bool:
                if e_reg >= s_reg:
                    # Claimed rollover without register decrease: still reconcile directly!
                    if m_st == "OK" and meas_e is not None:
                        delta = e_reg - s_reg
                        if abs(delta - meas_e) > RESEARCH_NOMINAL_METER_DELTA_TOLERANCE_KWH:
                            _add(
                                "QUARANTINE",
                                "UNVERIFIED_ROLLOVER_RECONCILIATION",
                                "rollover_flag=True with end_register >= start_register and "
                                f"delta {delta} != measured {meas_e} kWh (rollover ref cannot "
                                "bypass reconciliation).",
                            )
                elif (
                    max_st == "OK"
                    and max_reg is not None
                    and max_reg > max(s_reg, e_reg)
                    and has_roll_auth
                    and m_st == "OK"
                    and meas_e is not None
                ):
                    recon_delta = (max_reg - s_reg) + e_reg
                    if abs(recon_delta - meas_e) > RESEARCH_NOMINAL_METER_DELTA_TOLERANCE_KWH:
                        _add(
                            "QUARANTINE",
                            "METER_DELTA_RECONCILIATION_MISMATCH",
                            f"Rollover reconstructed delta {recon_delta} != {meas_e} kWh.",
                        )
                else:
                    _add(
                        "QUARANTINE",
                        "UNVERIFIED_ROLLOVER_RECONCILIATION",
                        "Insufficient meter_max_register_kwh / authority to verify rollover delta.",
                    )
            elif e_reg < s_reg:
                _add(
                    "QUARANTINE",
                    "REGISTER_ROLLOVER_OR_RESET_QUARANTINE",
                    "end_register_kwh < start_register_kwh with rollover_flag=False "
                    "(never silently assume register max).",
                )
            elif m_st == "OK" and meas_e is not None:
                delta = e_reg - s_reg
                if abs(delta - meas_e) > RESEARCH_NOMINAL_METER_DELTA_TOLERANCE_KWH:
                    _add(
                        "QUARANTINE",
                        "METER_DELTA_RECONCILIATION_MISMATCH",
                        f"|({e_reg} - {s_reg}) - {meas_e}| > "
                        f"{RESEARCH_NOMINAL_METER_DELTA_TOLERANCE_KWH} kWh (research nominal tol).",
                    )

    dispositions = [i["disposition"] for i in issues]
    final_disp = "PASS"
    for level in ("REJECT", "INCOMPLETE_RECORD", "QUARANTINE", "OWNER_CONFIRMATION", "WARNING"):
        if level in dispositions:
            final_disp = level
            break

    # F-R01: Separate structural validation, claimed confirmation, and synthetic fixture approval
    if final_disp == "REJECT":
        struct_status = "FAIL"
        qual_status = "REJECTED_STRUCTURAL"
    elif final_disp == "INCOMPLETE_RECORD":
        struct_status = "INCOMPLETE"
        qual_status = "INCOMPLETE_COLLECTION_RECORD"
    elif final_disp == "QUARANTINE":
        struct_status = "QUARANTINED"
        qual_status = "QUARANTINED_PENDING_INVESTIGATION"
    elif final_disp == "OWNER_CONFIRMATION":
        struct_status = "STRUCTURALLY_VALID"
        qual_status = "PENDING_OWNER_CONFIRMATION"
    elif synthetic_fixture_approved:
        struct_status = "STRUCTURALLY_VALID"
        qual_status = "SYNTHETIC_FIXTURE_QUALIFIED_OBSERVATION"
    elif claimed_approved:
        struct_status = "STRUCTURALLY_VALID"
        qual_status = "STRUCTURALLY_VALID_CLAIMED_CONFIRMATION_UNVERIFIED"
    else:
        struct_status = "STRUCTURALLY_VALID"
        qual_status = "PENDING_OWNER_CONFIRMATION"

    return {
        "final_disposition": final_disp,
        "structural_validation": struct_status,
        "qualification_status": qual_status,
        "issues": issues,
    }


def validate_collection_batch(
    records: list[dict[str, Any]],
    *,
    template_type: str,
    record_stage: str = "completed",
    synthetic_approved_confirmation_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Batch-level validation with factory/machine/observation duplicate quarantine.

    Preserves all raw observations and quarantines ALL members of a suspected
    duplicate group without treating row 0 as scientifically authoritative.
    """
    obs_col = (
        "batch_record_id"
        if template_type in {"weaving_waste_v1", "weaving_energy_v2"}
        else "run_id"
    )
    key_indices: dict[tuple[str, str, str], list[int]] = {}
    row_results: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        res = validate_collection_record(
            rec,
            template_type=template_type,
            record_stage=record_stage,
            synthetic_approved_confirmation_ids=synthetic_approved_confirmation_ids,
        )
        row_results.append({"row_index": idx, **res})
        fid = str(rec.get("factory_id", "") or "").strip()
        mid = str(rec.get("machine_id", "") or "").strip()
        oid = str(rec.get(obs_col, "") or "").strip()
        if fid and mid and oid:
            key_indices.setdefault((fid, mid, oid), []).append(idx)

    duplicate_groups = {k: idxs for k, idxs in key_indices.items() if len(idxs) > 1}
    for (fid, mid, oid), idxs in duplicate_groups.items():
        for idx in idxs:
            rr = row_results[idx]
            rr["issues"].append(
                {
                    "disposition": "QUARANTINE",
                    "code": "SUSPECTED_DUPLICATE_GROUP_MEMBER",
                    "detail": (
                        f"Suspected duplicate group (factory_id={fid!r}, machine_id={mid!r}, "
                        f"{obs_col}={oid!r}, group_size={len(idxs)}); all members quarantined."
                    ),
                }
            )
            if rr["final_disposition"] not in {"REJECT", "INCOMPLETE_RECORD"}:
                rr["final_disposition"] = "QUARANTINE"
                rr["structural_validation"] = "QUARANTINED"
                rr["qualification_status"] = "QUARANTINED_PENDING_INVESTIGATION"

    return {
        "row_count": len(records),
        "duplicate_group_count": len(duplicate_groups),
        "results": row_results,
    }

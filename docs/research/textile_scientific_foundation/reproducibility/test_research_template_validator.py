"""Focused regression tests for research_template_validator (D-R01, D-R02, E-R01, F-R01)."""

from __future__ import annotations

import math

from research_template_validator import (
    validate_collection_batch,
    validate_collection_record,
)


def test_valid_synthetic_records_across_all_four_task_templates() -> None:
    ww = {
        "factory_id": "F1",
        "machine_id": "L1",
        "batch_record_id": "WB-1",
        "planned_beam_length_yds": 1000.0,
        "waste_length_yds": 10.0,
        "target_unit": "yd",
        "zero_vs_missing_flag": "POSITIVE",
        "target_confirmation_id": "TC-1",
        "confirmation_status": "APPROVED",
    }
    # F-R01: Self-claimed confirmation_status='APPROVED' alone is NOT authoritative qualification
    res_claimed = validate_collection_record(ww, template_type="weaving_waste_v1")
    assert res_claimed["final_disposition"] == "PASS"
    assert res_claimed["structural_validation"] == "STRUCTURALLY_VALID"
    assert res_claimed["qualification_status"] == (
        "STRUCTURALLY_VALID_CLAIMED_CONFIRMATION_UNVERIFIED"
    )

    # Explicit synthetic fixture approval demonstrates intended boundary
    res_synth = validate_collection_record(
        ww,
        template_type="weaving_waste_v1",
        synthetic_approved_confirmation_ids={"TC-1"},
    )
    assert res_synth["qualification_status"] == "SYNTHETIC_FIXTURE_QUALIFIED_OBSERVATION"

    # Pending confirmation when confirmation_status omitted
    ww_pending = {k: v for k, v in ww.items() if k != "confirmation_status"}
    res_pend = validate_collection_record(ww_pending, template_type="weaving_waste_v1")
    assert res_pend["qualification_status"] == "PENDING_OWNER_CONFIRMATION"

    kw = {
        "factory_id": "F1",
        "machine_id": "K1",
        "run_id": "KR-1",
        "yarn_count_raw_text": "30/1 Ne cotton",
        "yarn_count_numeric": 30.0,
        "yarn_count_system": "Ne_cotton",
        "ply_count": 1,
        "planned_qty_kg": 200.0,
        "waste_qty_kg": 0.0,
        "zero_vs_missing_flag": "MEASURED_ZERO",
        "target_confirmation_id": "TC-2",
    }
    assert (
        validate_collection_record(kw, template_type="knitting_waste_v1")["final_disposition"]
        == "PASS"
    )

    we = {
        "factory_id": "F1",
        "machine_id": "L1",
        "batch_record_id": "WE-1",
        "meter_id": "MTR-1",
        "metering_boundary": "machine_drive_only",
        "boundary_confirmation_id": "MB-1",
        "start_timestamp_utc": "2026-03-01T06:00:00Z",
        "end_timestamp_utc": "2026-03-01T14:00:00Z",
        "start_register_kwh": 100.0,
        "end_register_kwh": 150.0,
        "rollover_flag": False,
        "total_electrical_energy_kwh": 50.0,
        "planned_utilization_pct": 85.0,
    }
    assert (
        validate_collection_record(we, template_type="weaving_energy_v2")["final_disposition"]
        == "PASS"
    )
    ke = {**we, "run_id": "KE-1"}
    assert (
        validate_collection_record(ke, template_type="knitting_energy_v2")["final_disposition"]
        == "PASS"
    )


def test_d_r01_all_five_independent_findings_reproduced_and_rejected() -> None:
    c1 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WB-1",
            "planned_beam_length_yds": 0.0,
            "waste_length_yds": math.inf,
            "target_unit": "yd",
            "target_confirmation_id": "TC-1",
        },
        template_type="weaving_waste_v1",
    )
    assert c1["final_disposition"] == "REJECT"

    c2 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "K1",
            "run_id": "KR-1",
            "yarn_count_raw_text": "30/1",
            "yarn_count_numeric": -1.0,
            "yarn_count_system": "Ne_cotton",
            "ply_count": 0,
            "planned_qty_kg": 100.0,
            "waste_qty_kg": -4.0,
            "target_confirmation_id": "TC-2",
        },
        template_type="knitting_waste_v1",
    )
    assert c2["final_disposition"] == "REJECT"
    codes2 = {i["code"] for i in c2["issues"]}
    assert {
        "INVALID_YARN_COUNT_NUMERIC",
        "INVALID_PLY_COUNT",
        "INVALID_OR_NEGATIVE_WASTE",
    } <= codes2

    c3 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WE-1",
            "meter_id": "MTR-1",
            "metering_boundary": "machine_drive_only",
            "start_timestamp_utc": "2026-03-01T14:00:00Z",
            "end_timestamp_utc": "2026-03-01T06:00:00Z",
            "start_register_kwh": 100.0,
            "end_register_kwh": 150.0,
            "total_electrical_energy_kwh": 999.0,
            "planned_utilization_pct": 80.0,
        },
        template_type="weaving_energy_v2",
    )
    assert c3["final_disposition"] == "REJECT"
    codes3 = {i["code"] for i in c3["issues"]}
    assert "NONPOSITIVE_MEASUREMENT_INTERVAL" in codes3
    assert "MISSING_BOUNDARY_CONFIRMATION_ID" in codes3
    assert "METER_DELTA_RECONCILIATION_MISMATCH" in codes3

    c4 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WE-1",
            "meter_id": "MTR-1",
            "metering_boundary": "machine_drive_only",
            "boundary_confirmation_id": "MB-1",
            "start_timestamp_utc": "2026-03-01T06:00:00Z",
            "end_timestamp_utc": "2026-03-01T14:00:00Z",
            "start_register_kwh": 900.0,
            "end_register_kwh": 100.0,
            "rollover_flag": "false",
            "total_electrical_energy_kwh": 200.0,
            "planned_utilization_pct": 80.0,
        },
        template_type="weaving_energy_v2",
    )
    assert c4["final_disposition"] == "QUARANTINE"

    c5 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WE-1",
            "meter_id": "MTR-1",
            "metering_boundary": "machine_drive_only",
            "boundary_confirmation_id": "MB-1",
            "start_timestamp_utc": "2026-03-01T06:00:00Z",
            "end_timestamp_utc": "2026-03-01T14:00:00Z",
            "start_register_kwh": "bad",
            "end_register_kwh": 150.0,
            "total_electrical_energy_kwh": 50.0,
            "planned_utilization_pct": 80.0,
        },
        template_type="weaving_energy_v2",
    )
    assert c5["final_disposition"] == "REJECT"
    assert any(i["code"] == "INVALID_OR_NONFINITE_REGISTER" for i in c5["issues"])


def test_e_r01_all_five_new_independent_findings_reproduced_and_closed() -> None:
    f1 = validate_collection_record(
        {
            "planned_beam_length_yds": 1000.0,
            "waste_length_yds": 10.0,
            "target_unit": "yd",
            "target_confirmation_id": "TC-1",
        },
        template_type="weaving_waste_v1",
    )
    assert f1["final_disposition"] == "REJECT"
    assert len([i for i in f1["issues"] if i["code"] == "MISSING_OR_INVALID_REQUIRED_ID"]) == 3

    f2 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WE-1",
            "meter_id": "MTR-1",
            "metering_boundary": "machine_drive_only",
            "boundary_confirmation_id": "MB-1",
            "start_register_kwh": 100.0,
            "end_register_kwh": 150.0,
            "rollover_flag": False,
            "total_electrical_energy_kwh": 50.0,
            "planned_utilization_pct": 85.0,
        },
        template_type="weaving_energy_v2",
    )
    assert f2["final_disposition"] == "INCOMPLETE_RECORD"

    f3 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WE-2",
            "meter_id": "MTR-1",
            "metering_boundary": "machine_drive_only",
            "boundary_confirmation_id": "MB-1",
            "start_register_kwh": 100.0,
            "end_register_kwh": 150.0,
            "rollover_flag": False,
            "planned_utilization_pct": 85.0,
        },
        template_type="weaving_energy_v2",
    )
    assert f3["final_disposition"] == "INCOMPLETE_RECORD"
    assert {"MISSING_ENERGY_MEASUREMENT_TIMESTAMPS", "MISSING_MEASURED_ENERGY"} <= {
        i["code"] for i in f3["issues"]
    }

    f4 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WE-3",
            "meter_id": "MTR-1",
            "metering_boundary": "machine_drive_only",
            "boundary_confirmation_id": "MB-1",
            "start_register_kwh": 990.0,
            "end_register_kwh": 10.0,
            "rollover_flag": True,
            "total_electrical_energy_kwh": 20.0,
            "planned_utilization_pct": 85.0,
        },
        template_type="weaving_energy_v2",
    )
    assert f4["final_disposition"] in {"INCOMPLETE_RECORD", "QUARANTINE"}
    assert "UNCONFIRMED_ROLLOVER_AUTHORITY" in {i["code"] for i in f4["issues"]}

    f5 = validate_collection_record({}, template_type="unknown_unsupported_template")
    assert f5["final_disposition"] == "REJECT"
    assert any(i["code"] == "UNSUPPORTED_TEMPLATE_TYPE" for i in f5["issues"])


def test_f_r01_all_five_new_qualification_boundary_cases() -> None:
    base_energy = {
        "factory_id": "F1",
        "machine_id": "L1",
        "batch_record_id": "WE-F1",
        "meter_id": "MTR-1",
        "metering_boundary": "machine_drive_only",
        "boundary_confirmation_id": "MB-1",
        "confirmation_status": "APPROVED",
        "start_timestamp_utc": "2026-03-01T06:00:00Z",
        "end_timestamp_utc": "2026-03-01T14:00:00Z",
        "start_register_kwh": 100.0,
        "end_register_kwh": 150.0,
        "rollover_flag": False,
        "total_electrical_energy_kwh": 50.0,
        "planned_utilization_pct": 85.0,
    }

    # Case 1: metering_boundary="nonsense" -> REJECT
    r1 = validate_collection_record(
        {**base_energy, "metering_boundary": "nonsense"},
        template_type="weaving_energy_v2",
    )
    assert r1["final_disposition"] == "REJECT"
    assert any(i["code"] == "UNSUPPORTED_METERING_BOUNDARY" for i in r1["issues"])

    # Case 2: planned_utilization_pct=150 -> REJECT
    r2 = validate_collection_record(
        {**base_energy, "planned_utilization_pct": 150.0},
        template_type="weaving_energy_v2",
    )
    assert r2["final_disposition"] == "REJECT"
    assert any(i["code"] == "INVALID_PLANNED_UTILIZATION_PCT" for i in r2["issues"])

    # Case 3: negative cumulative registers (-100, -50, measured=50) -> REJECT
    r3 = validate_collection_record(
        {
            **base_energy,
            "start_register_kwh": -100.0,
            "end_register_kwh": -50.0,
            "total_electrical_energy_kwh": 50.0,
        },
        template_type="weaving_energy_v2",
    )
    assert r3["final_disposition"] == "REJECT"
    assert any(i["code"] == "NEGATIVE_CUMULATIVE_REGISTER" for i in r3["issues"])

    # Case 4: rollover_flag=True, rollover_authority_ref="X", 100->150, measured=999 -> QUARANTINE
    r4 = validate_collection_record(
        {
            **base_energy,
            "rollover_flag": True,
            "rollover_authority_ref": "X",
            "start_register_kwh": 100.0,
            "end_register_kwh": 150.0,
            "total_electrical_energy_kwh": 999.0,
        },
        template_type="weaving_energy_v2",
    )
    assert r4["final_disposition"] == "QUARANTINE"
    assert any(i["code"] == "UNVERIFIED_ROLLOVER_RECONCILIATION" for i in r4["issues"])

    # Case 5: Weaving Waste waste_length_yds=5 with zero_vs_missing_flag="MISSING" -> REJECT
    r5 = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WB-F5",
            "planned_beam_length_yds": 1000.0,
            "waste_length_yds": 5.0,
            "zero_vs_missing_flag": "MISSING",
            "target_unit": "yd",
            "target_confirmation_id": "TC-1",
            "confirmation_status": "APPROVED",
        },
        template_type="weaving_waste_v1",
    )
    assert r5["final_disposition"] == "REJECT"
    assert any(i["code"] == "OUTCOME_VS_ZERO_MISSING_FLAG_CONFLICT" for i in r5["issues"])

    # Bidirectional check: missing waste with zero_vs_missing_flag="MEASURED_ZERO" -> REJECT
    r5b = validate_collection_record(
        {
            "factory_id": "F1",
            "machine_id": "L1",
            "batch_record_id": "WB-F5B",
            "planned_beam_length_yds": 1000.0,
            "waste_length_yds": None,
            "zero_vs_missing_flag": "MEASURED_ZERO",
            "target_unit": "yd",
            "target_confirmation_id": "TC-1",
        },
        template_type="weaving_waste_v1",
    )
    assert r5b["final_disposition"] == "REJECT"
    assert any(i["code"] == "OUTCOME_VS_ZERO_MISSING_FLAG_CONFLICT" for i in r5b["issues"])


def test_batch_duplicate_quarantine_and_unit_column_mismatch() -> None:
    rec = {
        "factory_id": "F1",
        "machine_id": "L1",
        "batch_record_id": "WB-DUP",
        "planned_beam_length_yds": 100.0,
        "waste_length_yds": 5.0,
        "target_unit": "yd",
        "target_confirmation_id": "TC-1",
    }
    batch = validate_collection_batch([rec, rec], template_type="weaving_waste_v1")
    assert batch["duplicate_group_count"] == 1
    assert batch["results"][0]["final_disposition"] == "QUARANTINE"
    assert batch["results"][1]["final_disposition"] == "QUARANTINE"

    bad_unit = {**rec, "target_unit": "m"}
    assert (
        validate_collection_record(bad_unit, template_type="weaving_waste_v1")["final_disposition"]
        == "REJECT"
    )

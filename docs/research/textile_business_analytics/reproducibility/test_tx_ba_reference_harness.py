"""Focused regression tests for TX-BA-F-R01..R04 and prior TX-BA-A/B/C gates."""

from __future__ import annotations

import json

from tx_ba_reference_harness import (
    evaluate_presentation_gate,
    execute_scenario_register_and_walkthroughs,
    ratio_of_sums,
    validate_homogeneous_compatibility,
    validate_shared_utility_allocation,
)


def test_tx_ba_f_r01_financial_metadata_type_validation() -> None:
    # None identifiers MUST be rejected before string normalization
    res = validate_homogeneous_compatibility(
        units={None},
        currencies={None},
        requires_financial_inputs=True,
        financial_authority_status="VERIFIED_AUTHORITY",
    )
    assert not res["valid"]
    assert "NON_STRING_UNIT_IDENTIFIER:NoneType" in res["errors"]
    assert "NON_STRING_CURRENCY_IDENTIFIER:NoneType" in res["errors"]

    # Non-string boundary also rejected
    res_b = validate_homogeneous_compatibility(units={"kWh"}, boundaries={123})
    assert not res_b["valid"]
    assert "NON_STRING_BOUNDARY_IDENTIFIER:int" in res_b["errors"]

    # Financial-only compatibility reconciled with presentation gate
    fin_ok = validate_homogeneous_compatibility(
        units={"kg"},
        currencies={"CUR"},
        requires_financial_inputs=True,
        financial_authority_status="VERIFIED_AUTHORITY",
        input_origin_map={"price": "VERSIONED_FINANCIAL_PARAM"},
        required_symbols={"price"},
        require_qualified_actuals=True,
        allow_financial_only_metric=True,
    )
    assert fin_ok["valid"]


def test_tx_ba_f_r02_partial_financial_presentation_and_r01_preserved() -> None:
    # Partial financial-only metric MUST preserve partial coverage distinction
    p_fin = evaluate_presentation_gate(
        result_status="PARTIAL_QUALIFIED_POPULATION",
        input_origin_map={"x": "VERSIONED_FINANCIAL_PARAM"},
        compatibility_valid=True,
        allow_financial_only_metric=True,
        financial_authority_status="VERIFIED_AUTHORITY",
    )
    assert p_fin["presentation_class"] == "QUALIFIED_ACTUAL_FINANCIAL_PARTIAL_COVERAGE"
    assert p_fin["genuine_zero_display_permitted"] is True
    assert p_fin["substitute_zero_for_invalid_or_missing_permitted"] is False

    # Prior 4 TX-BA-C-R01 defects remain closed
    assert (
        evaluate_presentation_gate(
            result_status="OK",
            input_origin_map={"x": "THEORETICAL_ESTIMATE"},
            compatibility_valid=True,
        )["presentation_class"]
        == "THEORETICAL_ESTIMATE_DIAGNOSTIC"
    )
    assert (
        evaluate_presentation_gate(
            result_status="OK",
            input_origin_map={"x": "BOGUS"},
            compatibility_valid=True,
        )["presentation_class"]
        == "BLOCKED_UNKNOWN_CLASSIFICATION"
    )
    assert (
        evaluate_presentation_gate(
            result_status="OK",
            input_origin_map={"x": "VERSIONED_FINANCIAL_PARAM"},
            compatibility_valid=True,
        )["presentation_class"]
        == "BLOCKED_MISSING_PROVENANCE"
    )
    assert (
        evaluate_presentation_gate(
            result_status="INVALID_INPUT",
            input_origin_map={"x": "MEASURED_QUALIFIED"},
            compatibility_valid=True,
        )["presentation_class"]
        == "BLOCKED_INVALID_OR_UNDEFINED"
    )


def test_tx_ba_f_r03_shared_utility_tolerance_and_nonnegative_zero() -> None:
    # Tiny float rounding dust within 1e-9 yields +0.0 (never -0.0)
    r = validate_shared_utility_allocation(1000, {"A": 0.5, "B": 0.5000000000005})
    assert r["valid"]
    assert r["unallocated_residual_kwh"] == 0.0
    assert str(r["unallocated_residual_kwh"]) == "0.0"

    # Material excess (> 1 + 1e-9) rejected without silent normalization
    bad = validate_shared_utility_allocation(1000, {"A": 0.5, "B": 0.5001})
    assert not bad["valid"]
    assert any("ALLOCATION_CONSERVATION_VIOLATED" in e for e in bad["errors"])


def test_tx_ba_f_r04_walkthroughs_scenarios_and_traceability() -> None:
    records, walkthroughs, traceability = execute_scenario_register_and_walkthroughs()
    assert len(records) == 16
    assert len(walkthroughs["four_task_walkthroughs"]) == 4
    assert len(traceability) == 14
    json.dumps(walkthroughs, allow_nan=False)

    # Prior overflow/signed coverage guards preserved
    r1 = ratio_of_sums([1.0, 1.0], [1e306, 1e306])
    assert r1["status"] == "OK" and r1["quantity_coverage_pct"] == 100.0
    assert ratio_of_sums([1], [10**400])["representational_overflow_count"] == 1

"""Sector measurement and financial-authority regressions for WP05."""

from datetime import UTC, datetime
from decimal import Decimal, localcontext
from uuid import UUID

import pytest
from pydantic import ValidationError

from taqamind.analytics import (
    CurrencyAmount,
    DairyBatchRecord,
    EAFHeatRecord,
    FinancialAuthorityStatus,
    RebarRollingLotRecord,
    ResultAvailability,
    ScientificQualification,
    ValueOrigin,
    evaluate_dairy_process,
    evaluate_eaf_meltshop,
    evaluate_rebar_hot_rolling,
)

FACTORY = UUID(int=1)
PERIOD = {
    "factory_id": FACTORY,
    "population_id": "revision-1",
    "period_start": datetime(2026, 11, 1, tzinfo=UTC),
    "period_end": datetime(2026, 11, 2, tzinfo=UTC),
    "as_of": datetime(2026, 11, 2, tzinfo=UTC),
}


def heat(identity="H1", **changes):
    fields = dict(
        heat_id=identity,
        source_event_id=f"event-{identity}",
        factory_id=FACTORY,
        charged_metallic_mass=Decimal(100000),
        tapped_steel_mass=Decimal(90000),
        electrical_energy_kwh=Decimal(45000),
        heat_total_cost=CurrencyAmount(amount=Decimal(22500), currency="CUR"),
        financial_authority=FinancialAuthorityStatus.APPROVED,
        qualification=ScientificQualification.QUALIFIED,
    )
    return EAFHeatRecord(**(fields | changes))


@pytest.mark.parametrize(
    ("energy", "status", "value"),
    (
        (None, ResultAvailability.UNAVAILABLE, None),
        (Decimal(0), ResultAvailability.AVAILABLE, Decimal(0)),
    ),
)
def test_eaf_optional_energy_keeps_independent_metrics(energy, status, value):
    result = evaluate_eaf_meltshop(**PERIOD, heats=[heat(electrical_energy_kwh=energy)])
    assert result.tap_sec_e02.availability == status
    assert result.tap_sec_e02.value == value
    assert result.tap_sec_e02.unit == "kWh/t"
    assert result.gross_metallic_yield_pct.value == Decimal(90)
    assert result.tap_cost_per_tonne.value == Decimal("250.00")


def test_eaf_cost_requires_independent_qualified_physical_support():
    item = heat(qualification=ScientificQualification.UNCONFIRMED)
    result = evaluate_eaf_meltshop(**PERIOD, heats=[item], expected_heats=2)
    assert result.gross_metallic_yield_pct.value == Decimal(90)
    assert result.gross_metallic_yield_pct.coverage.absent_expected_count == 1
    cost = result.tap_cost_per_tonne
    assert cost.scientific_qualification == ScientificQualification.UNCONFIRMED
    assert cost.financial_authority == FinancialAuthorityStatus.APPROVED
    assert cost.availability == ResultAvailability.UNAVAILABLE
    assert cost.value is None
    assert cost.coverage.expected_count == 2
    assert cost.coverage.observed_count == 0
    assert cost.coverage.absent_expected_count == 1


def test_rebar_missing_energy_keeps_material_support():
    lot = RebarRollingLotRecord(
        lot_id="L1",
        factory_id=FACTORY,
        billet_input_mass=Decimal(10000),
        saleable_rebar_mass=Decimal(9500),
        crop_loss_mass=Decimal(200),
        cobble_loss_mass=Decimal(100),
        mill_oxide_scale_mass=Decimal(150),
        source_event_id="event-L1",
    )
    result = evaluate_rebar_hot_rolling(**PERIOD, lots=[lot])
    assert result.saleable_yield_w04.value == Decimal(95)
    assert result.rolling_sec_e02.availability == ResultAvailability.UNAVAILABLE


def test_eaf_qualified_output_does_not_authorize_cost():
    cost = evaluate_eaf_meltshop(
        **PERIOD,
        heats=[
            heat(financial_authority=FinancialAuthorityStatus.UNAPPROVED),
        ],
    ).tap_cost_per_tonne
    assert cost.scientific_qualification == ScientificQualification.QUALIFIED
    assert cost.financial_authority == FinancialAuthorityStatus.UNAPPROVED
    assert cost.availability == ResultAvailability.UNAVAILABLE and cost.value is None


def test_eaf_cost_paired_support_excludes_missing_cost_and_preserves_expected_population():
    cost = evaluate_eaf_meltshop(
        **PERIOD,
        heats=[
            heat(),
            heat("H2", heat_total_cost=None),
        ],
        expected_heats=3,
    ).tap_cost_per_tonne
    assert cost.value == Decimal("250.00")
    assert cost.denominator == Decimal(90)
    assert cost.availability == ResultAvailability.PARTIAL
    assert cost.coverage.observed_count == 1
    assert cost.coverage.missing_count == 1
    assert cost.coverage.absent_expected_count == 1


def test_eaf_zero_output_is_undefined():
    cost = evaluate_eaf_meltshop(
        **PERIOD, heats=[heat(tapped_steel_mass=Decimal(0))]
    ).tap_cost_per_tonne
    assert cost.availability == ResultAvailability.UNDEFINED
    assert cost.value is None and cost.coverage.measured_zero_count == 1


@pytest.mark.parametrize(
    ("other", "message"),
    (
        ({"heat_id": "H1", "source_event_id": "second"}, "DUPLICATE_OBSERVATION_IDENTITY"),
        ({"source_event_id": "event-H1"}, "DUPLICATE_PHYSICAL_SOURCE_EVENT"),
        (
            {"heat_total_cost": CurrencyAmount(amount=Decimal(22500), currency="USD")},
            "MIXED_CURRENCIES",
        ),
    ),
)
def test_eaf_cost_rejects_duplicate_or_mixed_contribution(other, message):
    with pytest.raises(ValueError, match=message):
        evaluate_eaf_meltshop(**PERIOD, heats=[heat(), heat("H2", **other)])


def test_predicted_output_does_not_become_actual_eaf_cost():
    cost = evaluate_eaf_meltshop(
        **PERIOD,
        heats=[
            heat(origin=ValueOrigin.PREDICTED, qualification=ScientificQualification.UNCONFIRMED),
        ],
    ).tap_cost_per_tonne
    assert cost.value_origin == ValueOrigin.PREDICTED
    assert cost.availability == ResultAvailability.UNAVAILABLE
    assert cost.scientific_qualification == ScientificQualification.UNCONFIRMED


def test_invalid_eaf_energy_never_enters_the_measurement_path():
    with pytest.raises(ValidationError, match="electrical_energy_kwh"):
        heat(electrical_energy_kwh=Decimal(-1))


def test_dairy_missing_cip_electricity_does_not_become_zero():
    batch = DairyBatchRecord(
        batch_id="D1",
        factory_id=FACTORY,
        source_event_id="D1-event",
        milk_input_quantity=Decimal(1000),
        input_solids_kg=Decimal(100),
        input_fat_kg=Decimal(30),
        input_protein_kg=Decimal(40),
        product_solids_kg=Decimal(90),
        product_fat_kg=Decimal(28),
        product_protein_kg=Decimal(39),
        wet_product_mass=Decimal(900),
        cip_cycle_count=2,
        cip_water_liters=Decimal(600),
        qualification=ScientificQualification.UNCONFIRMED,
    )
    result = evaluate_dairy_process(**PERIOD, batches=[batch], expected_batches=2)
    electric = result.cip_energy_per_cycle_eng07a
    assert electric.value is None and electric.availability == ResultAvailability.UNAVAILABLE
    assert electric.scientific_qualification == ScientificQualification.UNCONFIRMED
    assert electric.coverage.absent_expected_count == 1
    assert result.cip_water_per_cycle_cip01b.value == Decimal(300)
    assert result.cip_water_per_cycle_cip01b.availability == ResultAvailability.PARTIAL


def test_rebar_conservation_uses_isolated_decimal_context():
    with localcontext() as context:
        context.prec = 2
        with pytest.raises(ValidationError, match="ROLLING_MASS_CONSERVATION_VIOLATED"):
            RebarRollingLotRecord(
                lot_id="L2",
                factory_id=FACTORY,
                source_event_id="event-L2",
                billet_input_mass=Decimal(100),
                saleable_rebar_mass=Decimal("100.02"),
            )

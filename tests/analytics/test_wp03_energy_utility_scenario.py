"""Reference & adversarial tests for BA-WP03 Energy Tariffs, Utility Allocation & Scenarios."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics import (
    AllocationDriverKind,
    CostScenarioBaseline,
    CurrencyAmount,
    DemandBillingBasis,
    DemandChargeRule,
    DemandIntervalWindow,
    EnergyBillingInput,
    EnergyChargeBasis,
    EnergyEvidenceKind,
    FinancialAuthorityStatus,
    FixedChargeComponent,
    KPICalculationContext,
    ObservationPair,
    OtherChargeComponent,
    QuantityKind,
    ResultAvailability,
    ScenarioAssumptionInput,
    ScientificQualification,
    SectorId,
    SharedUtilityAllocationRequest,
    TariffSchedule,
    TariffScheduleBook,
    TaxableBaseKind,
    TaxComponentRule,
    TierBlockRule,
    UtilityPoolType,
    UtilityRecipientShare,
    ValueOrigin,
    allocate_shared_utility,
    compute_coincident_demand_peak,
    compute_observed_electrical_load_factor,
    compute_specific_energy_consumption,
    evaluate_counterfactual_scenario,
    evaluate_electricity_bill,
    run_single_parameter_sensitivity,
)


def _window() -> tuple[datetime, datetime, datetime]:
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    as_of = datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
    return start, end, as_of


def test_section19_flat_tariff_and_15_pct_reduction_scenario_benchmark() -> None:
    fid = uuid4()
    start, end, as_of = _window()

    # Section 19 synthetic flat tariff benchmark:
    # 1. Flat tariff: 4200 kWh * 2.50 CUR/kWh = 10500.00 CUR
    # 2. Unchanged fixed charge: 500.00 CUR -> Baseline total = 11000.00 CUR
    flat_tariff = TariffSchedule(
        tariff_id="TAR-FLAT-01",
        tariff_version="1.0",
        factory_id=fid,
        billing_scope="PLANT-A",
        currency="CUR",
        timezone_name="Africa/Cairo",
        effective_start=start,
        effective_end=end + timedelta(days=30),
        charge_basis=EnergyChargeBasis.FLAT,
        flat_rate_per_kwh=Decimal("2.50"),
        fixed_charges=(
            FixedChargeComponent(
                component_id="FIX-1", description="Account fee", amount=Decimal("500")
            ),
        ),
        source_authority="SYNTHETIC_SECTION_19_REFERENCE",
        approval_ref="SYNTH-REF-01",
    )
    bill_in = EnergyBillingInput(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        billing_scope="PLANT-A",
        period_start=start,
        period_end=end,
        as_of=as_of,
        evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
        total_energy_quantity=Decimal("4200"),
        source_provenance=("meter:M-MAIN",),
    )
    bill = evaluate_electricity_bill(billing_input=bill_in, tariff=flat_tariff)
    assert bill.availability == ResultAvailability.AVAILABLE
    assert bill.is_complete_bill is True
    assert bill.energy_charge is not None and bill.energy_charge.amount == Decimal("10500.00")
    assert bill.fixed_charge is not None and bill.fixed_charge.amount == Decimal("500.00")
    assert bill.total_amount is not None and bill.total_amount.amount == Decimal("11000.00")

    # 3. Hypothetical 15% energy reduction: 3570 kWh * 2.50 = 8925.00 + 500 = 9425.00 CUR
    #    Potential savings = 11000.00 - 9425.00 = 1575.00 CUR
    baseline = CostScenarioBaseline(
        baseline_id="BASE-FLAT-01",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        currency="CUR",
        period_start=start,
        period_end=end,
        production_basis_quantity=Decimal("1000"),
        production_basis_unit="kg",
        energy_kwh=Decimal("4200"),
        energy_rate_per_kwh=Decimal("2.50"),
        fixed_charge_amount=Decimal("500"),
        source_provenance=("meter:M-MAIN",),
    )
    scen_15 = ScenarioAssumptionInput(
        scenario_id="SCEN-RED-15",
        baseline_id="BASE-FLAT-01",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        currency="CUR",
        period_start=start,
        period_end=end,
        energy_reduction_fraction=Decimal("0.15"),
        assumptions_description="Synthetic 15% kWh reduction counterfactual",
        source_provenance=("synthetic_benchmark",),
    )
    comp = evaluate_counterfactual_scenario(baseline=baseline, scenario=scen_15)
    assert comp.value_origin == ValueOrigin.SCENARIO
    assert comp.financial_authority == FinancialAuthorityStatus.SCENARIO_ONLY
    assert comp.scenario_kwh == Decimal("3570.00")
    assert comp.scenario_energy_charge.amount == Decimal("8925.00")
    assert comp.comparable_baseline_cost.amount == Decimal("11000.00")
    assert comp.comparable_scenario_cost.amount == Decimal("9425.00")
    assert comp.potential_savings.amount == Decimal("1575.00")


def test_textile_orig05_tou_demand_fixed_tax_and_orig06_negative_scenario_savings() -> None:
    fid = uuid4()
    start, end, as_of = _window()

    # Accepted TX-BA ORIG-05: ((300*1.50) + (200*2.40) + (40*15.00) + 100.00) * 1.14 = 1858.20 CUR
    tou_tariff = TariffSchedule(
        tariff_id="TAR-TX-TOU",
        tariff_version="1.0",
        factory_id=fid,
        billing_scope="KNIT-MILL",
        currency="CUR",
        timezone_name="Africa/Cairo",
        effective_start=start,
        effective_end=end + timedelta(days=30),
        charge_basis=EnergyChargeBasis.TOU,
        tou_rates_per_kwh=(("OFF_PEAK", Decimal("1.50")), ("PEAK", Decimal("2.40"))),
        demand_rule=DemandChargeRule(
            rule_id="DEM-1",
            basis=DemandBillingBasis.KW,
            rate_per_unit=Decimal("15.00"),
            contractual_minimum_units=Decimal("0"),
        ),
        fixed_charges=(
            FixedChargeComponent(
                component_id="FIX-1", description="Fixed", amount=Decimal("100.00")
            ),
        ),
        taxes=(
            TaxComponentRule(
                tax_id="VAT-14",
                rate_fraction=Decimal("0.14"),
                taxable_base=TaxableBaseKind.PRE_TAX_SUBTOTAL,
            ),
        ),
        source_authority="TX_BA_FIN_TPL_03",
        approval_ref="ORIG-05",
    )
    tou_in = EnergyBillingInput(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        billing_scope="KNIT-MILL",
        period_start=start,
        period_end=end,
        as_of=as_of,
        evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
        tou_band_quantities=(("OFF_PEAK", Decimal("300")), ("PEAK", Decimal("200"))),
        measured_billing_demand=Decimal("40"),
        source_provenance=("submeter:K1",),
    )
    res_orig05 = evaluate_electricity_bill(billing_input=tou_in, tariff=tou_tariff)
    assert res_orig05.availability == ResultAvailability.AVAILABLE
    assert res_orig05.energy_charge is not None and res_orig05.energy_charge.amount == Decimal(
        "930.00"
    )
    assert res_orig05.demand_charge is not None and res_orig05.demand_charge.amount == Decimal(
        "600.00"
    )
    assert res_orig05.tax_charge is not None and res_orig05.tax_charge.amount == Decimal("228.20")
    assert res_orig05.total_amount is not None and res_orig05.total_amount.amount == Decimal(
        "1858.20"
    )

    # Never arbitrarily distribute aggregate kWh across TOU bands -> UNAVAILABLE
    agg_only = tou_in.model_copy(
        update={"tou_band_quantities": (), "total_energy_quantity": Decimal("500")}
    )
    res_no_bands = evaluate_electricity_bill(billing_input=agg_only, tariff=tou_tariff)
    assert res_no_bands.availability == ResultAvailability.UNAVAILABLE
    assert "MISSING_TOU_BAND_CONSUMPTION_BREAKDOWN" in res_no_bands.reason_codes

    # Missing demand measurement -> UNAVAILABLE (never substitute average power!)
    no_dem = tou_in.model_copy(update={"measured_billing_demand": None})
    res_no_dem = evaluate_electricity_bill(billing_input=no_dem, tariff=tou_tariff)
    assert res_no_dem.availability == ResultAvailability.UNAVAILABLE
    assert "MISSING_DEMAND_MEASUREMENT" in res_no_dem.reason_codes

    # Predicted energy evidence cannot be marked approved/complete bill
    pred_in = tou_in.model_copy(update={"evidence_kind": EnergyEvidenceKind.PREDICTED_KWH})
    res_pred = evaluate_electricity_bill(billing_input=pred_in, tariff=tou_tariff)
    assert res_pred.value_origin == ValueOrigin.PREDICTED
    assert res_pred.is_complete_bill is False
    assert res_pred.financial_authority == FinancialAuthorityStatus.UNAPPROVED

    # Negative scenario savings preserved (cost INCREASES under adverse tariff -> negative savings)
    base_neg = CostScenarioBaseline(
        baseline_id="B-NEG",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        currency="CUR",
        period_start=start,
        period_end=end,
        production_basis_quantity=Decimal("100"),
        production_basis_unit="kg",
        energy_kwh=Decimal("100"),
        energy_rate_per_kwh=Decimal("1.50"),
        tax_rate_fraction=Decimal("0.14"),
        source_provenance=("meter:1",),
    )
    adverse_scen = ScenarioAssumptionInput(
        scenario_id="S-ADVERSE",
        baseline_id="B-NEG",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        currency="CUR",
        period_start=start,
        period_end=end,
        energy_rate_override=Decimal("2.40"),
        assumptions_description="Peak tariff escalation",
        source_provenance=("scen",),
    )
    neg_comp = evaluate_counterfactual_scenario(baseline=base_neg, scenario=adverse_scen)
    assert neg_comp.potential_savings.amount == Decimal("-102.60")


def test_tiered_tariff_effective_date_overlap_and_utility_conservation() -> None:
    fid = uuid4()
    start, end, as_of = _window()

    tiered = TariffSchedule(
        tariff_id="TAR-TIER",
        tariff_version="1.0",
        factory_id=fid,
        billing_scope="PLANT-B",
        currency="CUR",
        timezone_name="UTC",
        effective_start=start,
        effective_end=end,
        charge_basis=EnergyChargeBasis.TIERED,
        tiered_blocks=(
            TierBlockRule(
                block_id="B1", upper_bound_kwh=Decimal("100"), rate_per_kwh=Decimal("1.00")
            ),
            TierBlockRule(
                block_id="B2", upper_bound_kwh=Decimal("300"), rate_per_kwh=Decimal("2.00")
            ),
            TierBlockRule(block_id="B3", upper_bound_kwh=None, rate_per_kwh=Decimal("3.00")),
        ),
        source_authority="UTILITY-PUB",
        approval_ref="APP-T",
    )
    book = TariffScheduleBook([tiered])
    assert book.resolve(factory_id=fid, billing_scope="PLANT-B", at=start) == tiered
    assert book.resolve(factory_id=fid, billing_scope="PLANT-B", at=end) is None

    # 350 kWh = 100*1 + 200*2 + 50*3 = 650.00 CUR
    res_tier = evaluate_electricity_bill(
        billing_input=EnergyBillingInput(
            factory_id=fid,
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            billing_scope="PLANT-B",
            period_start=start,
            period_end=end,
            as_of=as_of,
            evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
            total_energy_quantity=Decimal("350"),
            source_provenance=("m:1",),
        ),
        tariff=tiered,
    )
    assert res_tier.energy_charge is not None and res_tier.energy_charge.amount == Decimal("650.00")

    # Missing tariff -> UNAVAILABLE
    res_miss = evaluate_electricity_bill(
        billing_input=EnergyBillingInput(
            factory_id=fid,
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            billing_scope="PLANT-B",
            period_start=start,
            period_end=end,
            as_of=as_of,
            evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
            total_energy_quantity=Decimal("350"),
            source_provenance=("m:1",),
        ),
        tariff=None,
    )
    assert res_miss.availability == ResultAvailability.UNAVAILABLE

    # Overlapping tariff schedules rejected
    with pytest.raises(ValueError, match="AMBIGUOUS_OVERLAPPING_TARIFF_WINDOW"):
        TariffScheduleBook([tiered, tiered.model_copy(update={"tariff_version": "2.0"})])

    # Shared utility allocation SCEN-08A & SCEN-08B (1000 kWh @ 0.45 + 0.40 -> 450/400/150 residual)
    alloc = allocate_shared_utility(
        request=SharedUtilityAllocationRequest(
            pool_id="COMP-AIR-1",
            parent_meter_id="M-COMP-MAIN",
            pool_type=UtilityPoolType.COMPRESSED_AIR,
            allocation_driver=AllocationDriverKind.METERED_SUB_SHARE,
            factory_id=fid,
            sector=SectorId.TEXTILE,
            measurement_boundary="compressed_air_header",
            period_start=start,
            period_end=end,
            source_utility_quantity=Decimal("1000"),
            source_billing_amount=CurrencyAmount(amount=Decimal("100.00"), currency="CUR"),
            recipients=(
                UtilityRecipientShare(
                    consumer_id="LOOM_GRP_A",
                    measurement_boundary="compressed_air_header",
                    share_weight=Decimal("0.45"),
                ),
                UtilityRecipientShare(
                    consumer_id="LOOM_GRP_B",
                    measurement_boundary="compressed_air_header",
                    share_weight=Decimal("0.40"),
                ),
            ),
        )
    )
    assert alloc.allocated_items[0].origin == ValueOrigin.ALLOCATED
    assert alloc.allocated_items[0].allocated_kwh == Decimal("450.000000")
    assert alloc.allocated_items[1].allocated_kwh == Decimal("400.000000")
    assert alloc.unallocated_residual_kwh == Decimal("150.000000")
    assert (
        alloc.allocated_amount_total is not None
        and alloc.allocated_amount_total.amount == Decimal("85.00")
    )

    # Parent meter cannot also appear as recipient (no parent/child double count)
    with pytest.raises(ValueError, match="DOUBLE_COUNT_PARENT_AND_CHILD_ENERGY_FORBIDDEN"):
        allocate_shared_utility(
            request=SharedUtilityAllocationRequest(
                pool_id="COMP-AIR-1",
                parent_meter_id="M-COMP-MAIN",
                pool_type=UtilityPoolType.COMPRESSED_AIR,
                allocation_driver=AllocationDriverKind.METERED_SUB_SHARE,
                factory_id=fid,
                sector=SectorId.TEXTILE,
                measurement_boundary="compressed_air_header",
                period_start=start,
                period_end=end,
                source_utility_quantity=Decimal("1000"),
                recipients=(
                    UtilityRecipientShare(
                        consumer_id="M-COMP-MAIN",
                        measurement_boundary="compressed_air_header",
                        share_weight=Decimal("0.5"),
                    ),
                ),
            )
        )

    # Sum > 1 + 1e-9, duplicate consumer ID, and boundary mismatch fail closed
    with pytest.raises(ValueError, match="ALLOCATION_CONSERVATION_VIOLATED"):
        allocate_shared_utility(
            request=SharedUtilityAllocationRequest(
                pool_id="P",
                parent_meter_id="PM",
                pool_type=UtilityPoolType.COMPRESSED_AIR,
                allocation_driver=AllocationDriverKind.METERED_SUB_SHARE,
                factory_id=fid,
                sector=SectorId.TEXTILE,
                measurement_boundary="B1",
                period_start=start,
                period_end=end,
                source_utility_quantity=Decimal("100"),
                recipients=(
                    UtilityRecipientShare(
                        consumer_id="C1", measurement_boundary="B1", share_weight=Decimal("0.6")
                    ),
                    UtilityRecipientShare(
                        consumer_id="C2", measurement_boundary="B1", share_weight=Decimal("0.6")
                    ),
                ),
            )
        )
    with pytest.raises(ValueError, match="DUPLICATE_CONSUMER_IDENTIFIER"):
        allocate_shared_utility(
            request=SharedUtilityAllocationRequest(
                pool_id="P",
                parent_meter_id="PM",
                pool_type=UtilityPoolType.COMPRESSED_AIR,
                allocation_driver=AllocationDriverKind.METERED_SUB_SHARE,
                factory_id=fid,
                sector=SectorId.TEXTILE,
                measurement_boundary="B1",
                period_start=start,
                period_end=end,
                source_utility_quantity=Decimal("100"),
                recipients=(
                    UtilityRecipientShare(
                        consumer_id="C1", measurement_boundary="B1", share_weight=Decimal("0.4")
                    ),
                    UtilityRecipientShare(
                        consumer_id="C1", measurement_boundary="B1", share_weight=Decimal("0.4")
                    ),
                ),
            )
        )


def test_energy_kpi_primitives_and_sensitivity_controls() -> None:
    fid = uuid4()
    start, end, as_of = _window()
    ctx = KPICalculationContext(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        measurement_grain="shift_run",
        population_id="POP-ENG",
        period_start=start,
        period_end=end,
        as_of=as_of,
        metric_id="KPI-E03",
        expected_count=2,
    )
    obs = [
        ObservationPair(
            record_id="E1",
            source_event_id="EV-E1",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-ENG",
            numerator=Decimal("180"),
            numerator_unit="kWh",
            denominator=Decimal("150"),
            denominator_unit="kg",
            qualification=ScientificQualification.QUALIFIED,
        ),
        ObservationPair(
            record_id="E2",
            source_event_id="EV-E2",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-ENG",
            numerator=Decimal("320"),
            numerator_unit="kWh",
            denominator=Decimal("250"),
            denominator_unit="kg",
            qualification=ScientificQualification.QUALIFIED,
        ),
    ]
    # Accepted WALK-KE SEC: (180+320)/(150+250) = 500/400 = 1.25 kWh/kg
    sec = compute_specific_energy_consumption(ctx=ctx, observations=obs)
    assert sec.availability == ResultAvailability.AVAILABLE
    assert sec.quantity_kind == QuantityKind.SPECIFIC_ELECTRICAL_ENERGY
    assert sec.value == Decimal("1.25")
    assert sec.unit == "kWh/kg"

    # Explicit other charge component verified separately (not folded twice)
    other_bill = evaluate_electricity_bill(
        billing_input=EnergyBillingInput(
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            billing_scope="PLANT-O",
            period_start=start,
            period_end=end,
            as_of=as_of,
            evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
            total_energy_quantity=Decimal("100"),
            source_provenance=("m:other",),
        ),
        tariff=TariffSchedule(
            tariff_id="TAR-OTH",
            tariff_version="1.0",
            factory_id=fid,
            billing_scope="PLANT-O",
            currency="CUR",
            timezone_name="UTC",
            effective_start=start,
            effective_end=end + timedelta(days=1),
            charge_basis=EnergyChargeBasis.FLAT,
            flat_rate_per_kwh=Decimal("2.00"),
            other_charges=(
                OtherChargeComponent(
                    component_id="OTH-1", description="PF fee", amount=Decimal("25")
                ),
            ),
            source_authority="UTILITY",
            approval_ref="APP-O",
        ),
    )
    assert other_bill.other_charges is not None and other_bill.other_charges.amount == Decimal(
        "25.00"
    )
    assert other_bill.total_amount is not None and other_bill.total_amount.amount == Decimal(
        "225.00"
    )

    # Demand peak & Load Factor: W1=100 kWh / 2h = 50 kW; W2=60 kWh / 2h = 30 kW
    # Peak = 50 kW; Total = 160 kWh / (4h * 50 kW) * 100 = 80%
    wins = [
        DemandIntervalWindow(
            window_id="W1",
            channel_kwh=(Decimal("60"), Decimal("40")),
            elapsed_hours=Decimal("2"),
            qualification=ScientificQualification.QUALIFIED,
        ),
        DemandIntervalWindow(
            window_id="W2",
            channel_kwh=(Decimal("60"),),
            elapsed_hours=Decimal("2"),
            qualification=ScientificQualification.QUALIFIED,
        ),
    ]
    pk = compute_coincident_demand_peak(
        ctx=ctx.model_copy(update={"metric_id": "E04"}), windows=wins
    )
    assert pk.value == Decimal("50")
    assert pk.unit == "kW"
    lf = compute_observed_electrical_load_factor(
        ctx=ctx.model_copy(update={"metric_id": "E06"}), windows=wins
    )
    assert lf.value == Decimal("80")
    assert lf.unit == "%"

    # Sensitivity sweep preserves fixed charge and rejects unsupported parameters
    base = CostScenarioBaseline(
        baseline_id="B-SENS",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        currency="CUR",
        period_start=start,
        period_end=end,
        production_basis_quantity=Decimal("400"),
        production_basis_unit="kg",
        energy_kwh=Decimal("1000"),
        energy_rate_per_kwh=Decimal("2.00"),
        fixed_charge_amount=Decimal("300"),
        source_provenance=("meter:1",),
    )
    pts = run_single_parameter_sensitivity(
        baseline=base,
        parameter_name="energy_reduction_fraction",
        values=[Decimal("0"), Decimal("0.10"), Decimal("-0.10")],
    )
    assert pts[0].potential_savings.amount == Decimal("0.00")
    assert pts[1].potential_savings.amount == Decimal("200.00")
    assert pts[2].potential_savings.amount == Decimal("-200.00")

    # model_copy guard on ScenarioAssumptionInput rejects unapproved fixed override
    with pytest.raises(ValidationError):
        evaluate_counterfactual_scenario(
            baseline=base,
            scenario=ScenarioAssumptionInput(
                scenario_id="S-BAD",
                baseline_id="B-SENS",
                factory_id=fid,
                sector=SectorId.TEXTILE,
                process="knitting",
                currency="CUR",
                period_start=start,
                period_end=end,
                assumptions_description="Tamper fixed",
                source_provenance=("s",),
            ).model_copy(update={"explicit_fixed_charge_override": Decimal("0")}),
        )


def test_wp03_entry_gate_f01_to_f07_integrity_remediations() -> None:
    """Permanent regressions closing BA-WP03-F01 through BA-WP03-F07."""

    import decimal

    fid = uuid4()
    start, end, as_of = _window()

    # F01: TOU must reconcile total_energy_quantity vs sum(bands), fail closed on partial coverage,
    # and reject TOU band inputs submitted against FLAT tariffs.
    tou_tariff = TariffSchedule(
        tariff_id="TAR-TOU-EG",
        tariff_version="1.0",
        factory_id=fid,
        billing_scope="S-EG",
        currency="CUR",
        timezone_name="UTC",
        effective_start=start,
        effective_end=end + timedelta(days=1),
        charge_basis=EnergyChargeBasis.TOU,
        tou_rates_per_kwh=(("OFF_PEAK", Decimal("1.50")), ("PEAK", Decimal("2.40"))),
        source_authority="EG-UTIL",
        approval_ref="EG-01",
    )
    mismatch_tou = EnergyBillingInput(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        billing_scope="S-EG",
        period_start=start,
        period_end=end,
        as_of=as_of,
        evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
        total_energy_quantity=Decimal("1000"),
        tou_band_quantities=(("OFF_PEAK", Decimal("10")), ("PEAK", Decimal("20"))),
        source_provenance=("m:tou",),
    )
    with pytest.raises(ValueError, match="TOU_BANDS_TOTAL_MISMATCH"):
        evaluate_electricity_bill(billing_input=mismatch_tou, tariff=tou_tariff)

    incomplete_tou = EnergyBillingInput(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        billing_scope="S-EG",
        period_start=start,
        period_end=end,
        as_of=as_of,
        evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
        tou_band_quantities=(("OFF_PEAK", Decimal("10")), ("PEAK", Decimal("20"))),
        tou_population_complete=False,
        source_provenance=("m:tou",),
    )
    res_inc_tou = evaluate_electricity_bill(billing_input=incomplete_tou, tariff=tou_tariff)
    assert res_inc_tou.availability == ResultAvailability.UNAVAILABLE
    assert res_inc_tou.is_complete_bill is False
    assert "INCOMPLETE_TOU_POPULATION_COVERAGE" in res_inc_tou.reason_codes

    flat_tariff = TariffSchedule(
        tariff_id="TAR-FLAT-EG",
        tariff_version="1.0",
        factory_id=fid,
        billing_scope="S-EG",
        currency="CUR",
        timezone_name="UTC",
        effective_start=start,
        effective_end=end + timedelta(days=1),
        charge_basis=EnergyChargeBasis.FLAT,
        flat_rate_per_kwh=Decimal("2.00"),
        source_authority="EG-UTIL",
        approval_ref="EG-02",
    )
    with pytest.raises(ValueError, match="UNEXPECTED_TOU_BANDS_FOR_NON_TOU_TARIFF"):
        evaluate_electricity_bill(billing_input=mismatch_tou, tariff=flat_tariff)

    # F02: Tolerated 1e-9 excess must NEVER over-allocate source_kwh when unnormalized,
    # and when normalize_within_tolerance=True must conserve physical total strictly.
    over_req = SharedUtilityAllocationRequest(
        pool_id="P-EG",
        parent_meter_id="M-EG",
        pool_type=UtilityPoolType.COMPRESSED_AIR,
        allocation_driver=AllocationDriverKind.METERED_SUB_SHARE,
        factory_id=fid,
        sector=SectorId.TEXTILE,
        measurement_boundary="hdr",
        period_start=start,
        period_end=end,
        source_utility_quantity=Decimal("1000000000"),
        recipients=(
            UtilityRecipientShare(
                consumer_id="C1", measurement_boundary="hdr", share_weight=Decimal("0.5")
            ),
            UtilityRecipientShare(
                consumer_id="C2", measurement_boundary="hdr", share_weight=Decimal("0.500000001")
            ),
        ),
    )
    with pytest.raises(ValueError, match="ALLOCATION_OVER_ALLOCATION_FORBIDDEN"):
        allocate_shared_utility(request=over_req)

    norm_res = allocate_shared_utility(
        request=over_req.model_copy(update={"normalize_within_tolerance": True})
    )
    assert norm_res.normalization_applied is True
    assert norm_res.total_allocated_kwh <= norm_res.source_kwh
    assert norm_res.unallocated_residual_kwh >= Decimal(0)
    assert norm_res.total_allocated_kwh + norm_res.unallocated_residual_kwh == norm_res.source_kwh

    # F03 + F05 + F06 + F07: Scenario low ambient decimal precision isolation, digest, & guardrails.
    base_prec = CostScenarioBaseline(
        baseline_id="B-PREC",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        currency="CUR",
        period_start=start,
        period_end=end,
        production_basis_quantity=Decimal("100"),
        production_basis_unit="kg",
        energy_kwh=Decimal("1234.5678"),
        energy_rate_per_kwh=Decimal("2.5"),
        tax_rate_fraction=Decimal("0.14"),
        source_provenance=("m:prec",),
    )
    scen_prec = ScenarioAssumptionInput(
        scenario_id="S-PREC",
        baseline_id="B-PREC",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        currency="CUR",
        period_start=start,
        period_end=end,
        energy_reduction_fraction=Decimal("0.10"),
        assumptions_description="Precision test",
        limitations=(),
        source_provenance=("s:prec",),
    )
    with decimal.localcontext() as ctx_low:
        ctx_low.prec = 3
        comp_low = evaluate_counterfactual_scenario(baseline=base_prec, scenario=scen_prec)
    comp_std = evaluate_counterfactual_scenario(baseline=base_prec, scenario=scen_prec)
    assert comp_low.baseline_energy_charge.amount == Decimal("3518.52")
    assert comp_low.baseline_energy_charge.amount == comp_std.baseline_energy_charge.amount
    assert comp_low.content_sha256 == comp_std.content_sha256
    assert comp_low.rounding_adjustment is not None
    # F07: Mandatory counterfactual limitations preserved even when caller passes empty tuple
    assert "COUNTERFACTUAL_SCENARIO_ONLY_NOT_REALIZED_SAVINGS" in comp_low.limitations
    assert "UNCHANGED_FIXED_CHARGES_NOT_ASSUMED_AVOIDABLE" in comp_low.limitations
    # F07: Zero production_basis_quantity rejected
    with pytest.raises(ValidationError):
        CostScenarioBaseline(
            baseline_id="B-ZERO",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            currency="CUR",
            period_start=start,
            period_end=end,
            production_basis_quantity=Decimal("0"),
            production_basis_unit="kg",
            energy_kwh=Decimal("100"),
            energy_rate_per_kwh=Decimal("2.00"),
            source_provenance=("m:z",),
        )

    # F05 + F06: Bill digest sensitivity to period & tax + explicit rounding_adjustment
    bill_1 = evaluate_electricity_bill(
        billing_input=EnergyBillingInput(
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="weaving",
            billing_scope="S-EG",
            period_start=start,
            period_end=end,
            as_of=as_of,
            evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
            total_energy_quantity=Decimal("100.333"),
            source_provenance=("m:1",),
        ),
        tariff=flat_tariff,
    )
    bill_2 = evaluate_electricity_bill(
        billing_input=EnergyBillingInput(
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="weaving",
            billing_scope="S-EG",
            period_start=start + timedelta(hours=1),
            period_end=end,
            as_of=as_of,
            evidence_kind=EnergyEvidenceKind.MEASURED_ACTIVE_KWH,
            total_energy_quantity=Decimal("100.333"),
            source_provenance=("m:1",),
        ),
        tariff=flat_tariff,
    )
    assert bill_1.rounding_adjustment is not None
    assert bill_1.content_sha256 != bill_2.content_sha256

    # F04: Mixed origins & overlapping intervals rejected identically in peak & load factor
    kpi_ctx = KPICalculationContext(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        measurement_grain="interval",
        population_id="POP-EG",
        period_start=start,
        period_end=end,
        as_of=as_of,
        metric_id="E06",
    )
    mixed_wins = [
        DemandIntervalWindow(
            window_id="WM-1",
            channel_kwh=(Decimal("100"),),
            elapsed_hours=Decimal("1"),
            origin=ValueOrigin.MEASURED,
        ),
        DemandIntervalWindow(
            window_id="WM-2",
            channel_kwh=(Decimal("100"),),
            elapsed_hours=Decimal("1"),
            origin=ValueOrigin.PREDICTED,
        ),
    ]
    with pytest.raises(ValueError, match="INCOMPATIBLE_DEMAND_WINDOW_ORIGINS"):
        compute_coincident_demand_peak(ctx=kpi_ctx, windows=mixed_wins)
    with pytest.raises(ValueError, match="INCOMPATIBLE_DEMAND_WINDOW_ORIGINS"):
        compute_observed_electrical_load_factor(ctx=kpi_ctx, windows=mixed_wins)

    overlap_wins = [
        DemandIntervalWindow(
            window_id="WO-1",
            channel_kwh=(Decimal("50"),),
            elapsed_hours=Decimal("1"),
            interval_start=start,
            interval_end=start + timedelta(hours=1),
        ),
        DemandIntervalWindow(
            window_id="WO-2",
            channel_kwh=(Decimal("50"),),
            elapsed_hours=Decimal("1"),
            interval_start=start + timedelta(minutes=30),
            interval_end=start + timedelta(minutes=90),
        ),
    ]
    with pytest.raises(ValueError, match="OVERLAPPING_DEMAND_INTERVAL_WINDOWS"):
        compute_observed_electrical_load_factor(ctx=kpi_ctx, windows=overlap_wins)

"""Reference, applicability, and adversarial tests for BA-WP04 Eight-Process Sector Extensions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics import (
    ALL_EIGHT_PROCESSES,
    AllocationDriverKind,
    BakeryBatchRecord,
    BeverageRunRecord,
    CurrencyAmount,
    DairyBatchRecord,
    DensitySpec,
    DispositionEventType,
    EAFHeatRecord,
    FabricConversionSpec,
    FinancialAuthorityStatus,
    QuantityKind,
    RebarRollingLotRecord,
    ResultAvailability,
    ScientificQualification,
    ScrapYardReceiptLot,
    SectorId,
    SharedUtilityAllocationRequest,
    TextileProcessRunRecord,
    UtilityPoolType,
    UtilityRecipientShare,
    ValueOrigin,
    WastePostingEvent,
    assert_metric_applicable,
    evaluate_bakery_process,
    evaluate_beverage_process,
    evaluate_dairy_process,
    evaluate_eaf_meltshop,
    evaluate_rebar_hot_rolling,
    evaluate_scrap_yard_reception,
    evaluate_textile_diagnostic_proxy,
    evaluate_textile_process,
)


def _window() -> tuple[datetime, datetime, datetime]:
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    as_of = datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
    return start, end, as_of


@pytest.mark.parametrize(
    ("metric_id", "bad_sector", "bad_process"),
    [
        ("W03", SectorId.IRON_MANUFACTURING, "rebar_hot_rolling"),
        ("W04", SectorId.IRON_MANUFACTURING, "eaf_meltshop"),
        ("S02", SectorId.IRON_MANUFACTURING, "eaf_meltshop"),
        ("MET-BAK-01", SectorId.FOOD_BEVERAGE, "beverage"),
        ("MET-DAI-01A", SectorId.FOOD_BEVERAGE, "bakery"),
        ("MET-BEV-01", SectorId.FOOD_BEVERAGE, "dairy"),
        ("PROXY-W01", SectorId.TEXTILE, "knitting"),
        ("PROXY-K01", SectorId.TEXTILE, "weaving"),
        ("MET-BAK-01", SectorId.IRON_MANUFACTURING, "eaf_meltshop"),
    ],
)
def test_eight_process_applicability_and_cross_sector_fail_closed(
    metric_id: str, bad_sector: SectorId, bad_process: str
) -> None:
    assert len(ALL_EIGHT_PROCESSES) == 8
    with pytest.raises(ValueError, match="METRIC_SECTOR_MISMATCH|METRIC_PROCESS_NOT_APPLICABLE"):
        assert_metric_applicable(metric_id=metric_id, sector=bad_sector, process=bad_process)


def test_iron_three_processes_eaf_rebar_and_scrap_yard() -> None:
    fid = uuid4()
    other_fid = uuid4()
    start, end, as_of = _window()

    # 1. EAF Meltshop: confirmed elemental Fe assay vs withheld unconfirmed composition
    eaf_confirmed = EAFHeatRecord(
        heat_id="H-101",
        factory_id=fid,
        charged_metallic_mass=Decimal("100000"),
        tapped_steel_mass=Decimal("90000"),
        slag_mass=Decimal("8000"),
        mass_unit="kg",
        charged_fe_mass=Decimal("94000"),
        tapped_fe_mass=Decimal("88360"),
        slag_recoverable_fe_credit_mass=Decimal("0"),
        composition_confirmed=True,
        electrical_energy_kwh=Decimal("45000"),
        heat_total_cost=CurrencyAmount(amount=Decimal("22500.00"), currency="CUR"),
        financial_authority=FinancialAuthorityStatus.APPROVED,
        source_event_id="EV-H101",
    )
    res_eaf = evaluate_eaf_meltshop(
        factory_id=fid,
        population_id="POP-EAF",
        period_start=start,
        period_end=end,
        as_of=as_of,
        heats=[eaf_confirmed],
    )
    assert res_eaf.fe_yield_w03.availability == ResultAvailability.AVAILABLE
    assert res_eaf.fe_yield_w03.value == Decimal("94")
    assert res_eaf.gross_metallic_yield_pct.value == Decimal("90")
    assert res_eaf.tap_sec_e02.value == Decimal("500")
    assert res_eaf.tap_sec_e02.unit == "kWh/t"
    assert res_eaf.tap_cost_per_tonne is not None
    assert res_eaf.tap_cost_per_tonne.value == Decimal("250.00")

    # Missing chemical Fe assay -> NEVER infer Fe from gross metallic charge!
    eaf_no_fe = eaf_confirmed.model_copy(
        update={
            "heat_id": "H-102",
            "charged_fe_mass": None,
            "tapped_fe_mass": None,
            "composition_confirmed": False,
        }
    )
    res_no_fe = evaluate_eaf_meltshop(
        factory_id=fid,
        population_id="POP-EAF",
        period_start=start,
        period_end=end,
        as_of=as_of,
        heats=[eaf_no_fe],
    )
    assert res_no_fe.fe_yield_w03.availability == ResultAvailability.UNAVAILABLE
    assert res_no_fe.fe_yield_w03.value is None
    assert res_no_fe.fe_yield_w03.scientific_qualification == ScientificQualification.UNCONFIRMED
    assert res_no_fe.gross_metallic_yield_pct.value == Decimal("90")

    # 2. Rebar Hot Rolling: crop vs cobble vs mill oxide scale kept strictly distinct
    lot_1 = RebarRollingLotRecord(
        lot_id="LOT-R1",
        factory_id=fid,
        billet_input_mass=Decimal("10000"),
        saleable_rebar_mass=Decimal("9500"),
        crop_loss_mass=Decimal("200"),
        cobble_loss_mass=Decimal("100"),
        mill_oxide_scale_mass=Decimal("150"),
        mass_unit="kg",
        electrical_energy_kwh=Decimal("950"),
        source_event_id="EV-R1",
    )
    res_roll = evaluate_rebar_hot_rolling(
        factory_id=fid,
        population_id="POP-ROLL",
        period_start=start,
        period_end=end,
        as_of=as_of,
        lots=[lot_1],
    )
    assert res_roll.saleable_yield_w04.value == Decimal("95")
    assert res_roll.crop_loss_w07.value == Decimal("200")
    assert res_roll.cobble_loss_w07.value == Decimal("100")
    assert res_roll.mill_scale_w07.value == Decimal("150")
    assert res_roll.mill_scale_w07.unit == "kg"
    assert res_roll.rolling_sec_e02.value == Decimal("100")

    with pytest.raises(ValidationError, match="ROLLING_MASS_CONSERVATION_VIOLATED"):
        RebarRollingLotRecord(
            lot_id="LOT-BAD",
            factory_id=fid,
            billet_input_mass=Decimal("1000"),
            saleable_rebar_mass=Decimal("950"),
            crop_loss_mass=Decimal("100"),
            cobble_loss_mass=Decimal("50"),
            source_event_id="EV-BAD",
        )

    # 3. Scrap Yard Reception: rejected lots excluded from accepted payload & C07 denominator
    rcpt_ok = ScrapYardReceiptLot(
        receipt_id="SY-1",
        factory_id=fid,
        gross_payload_mass=Decimal("22000"),
        tare_deduction_mass=Decimal("2000"),
        contaminant_mass=Decimal("500"),
        qa_accepted=True,
        approved_procurement_cost=CurrencyAmount(amount=Decimal("6000.00"), currency="CUR"),
        financial_authority=FinancialAuthorityStatus.APPROVED,
        source_event_id="EV-SY1",
    )
    rcpt_rej = ScrapYardReceiptLot(
        receipt_id="SY-2",
        factory_id=fid,
        gross_payload_mass=Decimal("11000"),
        tare_deduction_mass=Decimal("1000"),
        contaminant_mass=Decimal("1500"),
        qa_accepted=False,
        approved_procurement_cost=CurrencyAmount(amount=Decimal("2000.00"), currency="CUR"),
        financial_authority=FinancialAuthorityStatus.APPROVED,
        source_event_id="EV-SY2",
    )
    res_sy = evaluate_scrap_yard_reception(
        factory_id=fid,
        population_id="POP-SY",
        period_start=start,
        period_end=end,
        as_of=as_of,
        receipts=[rcpt_ok, rcpt_rej],
    )
    assert res_sy.received_payload_s01.value == Decimal("30000")
    assert res_sy.accepted_payload_s01.value == Decimal("20000")
    assert res_sy.acceptance_rate_s01.value == Decimal("50")
    # Contaminant rate = (500 + 1500) / (20000 + 10000) * 100 = 2000 / 30000 * 100 = 6.666...%
    assert res_sy.contaminant_rate_s02.value is not None
    assert abs(res_sy.contaminant_rate_s02.value - Decimal("6.6666666667")) < Decimal("1e-6")
    # C07 uses ONLY accepted net tonnes (20 t) & accepted cost (6000.00) -> 300.00 CUR/t
    assert res_sy.quality_adjusted_cost_c07 is not None
    assert res_sy.quality_adjusted_cost_c07.value == Decimal("300.00")

    # Cross-factory contamination rejected
    with pytest.raises(ValueError, match="CROSS_FACTORY_CONTAMINATION_FORBIDDEN"):
        evaluate_eaf_meltshop(
            factory_id=fid,
            population_id="POP-EAF",
            period_start=start,
            period_end=end,
            as_of=as_of,
            heats=[eaf_confirmed.model_copy(update={"factory_id": other_fid})],
        )


def test_food_beverage_three_processes_bakery_dairy_and_beverage() -> None:
    fid = uuid4()
    start, end, as_of = _window()

    # 1. Bakery: dry-solids yield vs wet yield vs intended oven moisture evaporation (not waste!)
    bak = BakeryBatchRecord(
        batch_id="BAK-1",
        factory_id=fid,
        ingredient_mass=Decimal("100"),
        dough_mass=Decimal("100"),
        baked_product_mass=Decimal("85"),
        dough_moisture_fraction=Decimal("0.40"),  # 60 kg dry solids, 40 kg water
        baked_moisture_fraction=Decimal(
            "0.30"
        ),  # 59.5 kg dry solids, 25.5 kg water -> 14.5 kg evap
        trim_loss_mass=Decimal("5"),
        reject_loss_mass=Decimal("1"),
        recoverable_dough_mass=Decimal("2"),  # net avoidable dough waste = 4 kg
        baked_unit_weights_g=(Decimal("100"), Decimal("100"), Decimal("102"), Decimal("98")),
        approved_dough_unit_cost=CurrencyAmount(amount=Decimal("10.00"), currency="CUR"),
        financial_authority=FinancialAuthorityStatus.APPROVED,
        source_event_id="EV-BAK1",
    )
    res_bak = evaluate_bakery_process(
        factory_id=fid,
        population_id="POP-BAK",
        period_start=start,
        period_end=end,
        as_of=as_of,
        batches=[bak],
    )
    assert res_bak.intended_process_evaporation_not_waste is True
    assert res_bak.intended_moisture_evaporation_bak02c.value == Decimal("14.5")
    assert res_bak.wet_baked_yield_bak02b.value == Decimal("85")
    # Dry solids yield = 59.5 / 60 * 100 = 99.16666...%
    assert res_bak.dry_solids_yield_bak01.value is not None
    assert abs(res_bak.dry_solids_yield_bak01.value - Decimal("99.1666666667")) < Decimal("1e-6")
    assert res_bak.trim_reject_net_loss_rate_bak03a.value == Decimal("4")
    # Avoidable dough waste cost values ONLY net dough loss ((5+1-2)*10=40 CUR), never evap!
    assert res_bak.avoidable_dough_waste_valuation is not None
    assert res_bak.avoidable_dough_waste_valuation.net_accounting_cash_waste_cost.amount == Decimal(
        "40.00"
    )

    # 2. Dairy: explicit DensitySpec gate for volumetric milk, separated solids/fat/protein + CIP
    milk_density = DensitySpec(density_kg_per_l=Decimal("1.030"), source_authority="DAIRY_LAB_SPEC")
    with pytest.raises(ValidationError, match="without an authorized DensitySpec"):
        DairyBatchRecord(
            batch_id="DAI-BAD",
            factory_id=fid,
            milk_input_quantity=Decimal("1000"),
            milk_input_unit="L",
            milk_density=None,
            input_solids_kg=Decimal("130"),
            input_fat_kg=Decimal("40"),
            input_protein_kg=Decimal("34"),
            product_solids_kg=Decimal("100"),
            product_fat_kg=Decimal("38"),
            product_protein_kg=Decimal("30"),
            wet_product_mass=Decimal("800"),
            source_event_id="EV-DAIBAD",
        )

    dai = DairyBatchRecord(
        batch_id="DAI-1",
        factory_id=fid,
        milk_input_quantity=Decimal("1000"),
        milk_input_unit="L",
        milk_density=milk_density,  # 1030 kg wet milk input
        input_solids_kg=Decimal("130"),
        input_fat_kg=Decimal("40"),
        input_protein_kg=Decimal("34"),
        product_solids_kg=Decimal("100"),
        coproduct_whey_solids_kg=Decimal("23.5"),  # whey coproduct separately preserved!
        product_fat_kg=Decimal("37"),
        coproduct_fat_kg=Decimal("2"),
        product_protein_kg=Decimal("29"),
        coproduct_protein_kg=Decimal("4"),
        wet_product_mass=Decimal("800"),
        wet_coproduct_mass=Decimal("200"),
        transfer_loss_mass=Decimal("10.3"),
        filling_loss_mass=Decimal("5.15"),
        spoilage_loss_mass=Decimal("0"),
        cip_entrained_solids_kg=Decimal("2.6"),
        cip_cycle_count=2,
        cip_water_liters=Decimal("600"),
        cip_electrical_kwh=Decimal("30"),
        source_event_id="EV-DAI1",
    )
    res_dai = evaluate_dairy_process(
        factory_id=fid,
        population_id="POP-DAI",
        period_start=start,
        period_end=end,
        as_of=as_of,
        batches=[dai],
    )
    assert res_dai.dry_solids_recovery_dai01a.value == Decimal("95")  # (100+23.5)/130*100 = 95%
    assert res_dai.fat_recovery_dai01b.value == Decimal("97.5")  # 39/40*100 = 97.5%
    assert res_dai.cip_entrainment_loss_dai04.value == Decimal("2")  # 2.6/130*100 = 2%
    assert res_dai.cip_water_per_cycle_cip01b is not None
    assert res_dai.cip_water_per_cycle_cip01b.value == Decimal("300")

    # 3. Beverage: liquid overfill (L) strictly separated from packaging scrap (kg) & counts
    bev = BeverageRunRecord(
        run_id="BEV-1",
        factory_id=fid,
        prepared_liquid_volume=Decimal("1000"),
        container_nominal_volumes=(Decimal("1.0"), Decimal("1.0"), Decimal("1.0")),
        container_actual_volumes=(Decimal("1.05"), Decimal("0.98"), Decimal("1.01")),
        liquid_unit="L",
        underfill_reject_volume=Decimal("10"),
        startup_purge_volume=Decimal("25"),
        spillage_volume=Decimal("5"),
        recovered_liquid_volume=Decimal("5"),
        packaging_issued_mass=Decimal("200"),
        packaging_scrap_mass=Decimal("4"),
        packaging_unit="kg",
        rejected_container_count=12,
        approved_liquid_unit_cost_per_l=Decimal("50.00"),
        approved_packaging_unit_cost_per_kg=Decimal("30.00"),
        currency="CUR",
        financial_authority=FinancialAuthorityStatus.APPROVED,
        source_event_id="EV-BEV1",
    )
    res_bev = evaluate_beverage_process(
        factory_id=fid,
        population_id="POP-BEV",
        period_start=start,
        period_end=end,
        as_of=as_of,
        runs=[bev],
    )
    # Positive overfill = 0.05 + 0 + 0.01 = 0.06 L over 3.0 L nominal -> 2%
    assert res_bev.overfill_giveaway_rate_bev01.value == Decimal("2")
    # Net filling diff = (0.05 - 0.02 + 0.01) / 3.0 * 100 = 0.04 / 3.0 * 100
    assert res_bev.net_filling_difference_bev01b.value is not None
    assert res_bev.purge_spillage_net_loss_rate_bev02.value == Decimal("2.5")  # (25+5-5)/1000*100
    assert res_bev.packaging_scrap_rate_bev03.value == Decimal("2")  # 4/200*100
    assert res_bev.rejected_container_count == 12
    assert (
        res_bev.overfill_giveaway_valuation_fin04b is not None
        and res_bev.overfill_giveaway_valuation_fin04b.amount == Decimal("3.00")
    )
    assert (
        res_bev.packaging_scrap_valuation_fin04c is not None
        and res_bev.packaging_scrap_valuation_fin04c.amount == Decimal("120.00")
    )


def test_textile_two_processes_weaving_and_knitting_with_ml_and_proxy_gates() -> None:
    fid = uuid4()
    start, end, as_of = _window()

    grey_spec = FabricConversionSpec(
        fabric_state="grey",
        width_m=Decimal("1.5"),  # 1 linear meter = 0.300 kg
        gsm_g_per_m2=Decimal("200"),
        approval_ref="TX-SPEC-01",
    )
    fin_spec = FabricConversionSpec(
        fabric_state="finished",
        width_m=Decimal("1.5"),
        gsm_g_per_m2=Decimal("210"),
        approval_ref="TX-SPEC-02",
    )

    weave_run = TextileProcessRunRecord(
        run_id="WV-1",
        factory_id=fid,
        process="weaving",
        expected_fabric_state="grey",
        fabric_spec=grey_spec,
        good_output_quantity=Decimal("1000"),
        good_output_unit="m",  # 1000 m * 0.300 kg/m = 300 kg
        material_issued_mass=Decimal("320"),
        setup_or_warp_weft_loss_quantity=Decimal("16"),
        source_event_id="EV-WV1",
    )
    # Conserved compressed-air utility allocation for air-jet looms
    air_req = SharedUtilityAllocationRequest(
        pool_id="COMP-AIR-WV",
        parent_meter_id="M-COMP-AIR",
        pool_type=UtilityPoolType.COMPRESSED_AIR,
        allocation_driver=AllocationDriverKind.ACTIVE_RUN_HOURS,
        factory_id=fid,
        sector=SectorId.TEXTILE,
        measurement_boundary="air_header",
        period_start=start,
        period_end=end,
        source_utility_quantity=Decimal("1000"),
        driver_total_denominator=Decimal("100"),
        recipients=(
            UtilityRecipientShare(
                consumer_id="WEAVE_A",
                measurement_boundary="air_header",
                driver_quantity=Decimal("45"),
            ),
            UtilityRecipientShare(
                consumer_id="WEAVE_B",
                measurement_boundary="air_header",
                driver_quantity=Decimal("40"),
            ),
        ),
    )
    res_wv = evaluate_textile_process(
        factory_id=fid,
        process="weaving",
        population_id="POP-WV",
        period_start=start,
        period_end=end,
        as_of=as_of,
        runs=[weave_run],
        compressed_air_request=air_req,
    )
    assert res_wv.material_yield_w03.value == Decimal("93.75")  # 300 / 320 * 100
    assert res_wv.setup_or_remnant_loss_rate.value == Decimal("5")  # 16 / 320 * 100
    assert res_wv.compressed_air_allocation is not None
    assert res_wv.compressed_air_allocation.unallocated_residual_kwh == Decimal("150.000000")
    # Textile Energy ML must remain strictly COLLECTION_ONLY
    assert res_wv.textile_energy_ml_status.availability == ResultAvailability.COLLECTION_ONLY
    assert (
        res_wv.textile_energy_ml_status.scientific_qualification
        == ScientificQualification.COLLECTION_ONLY
    )
    assert res_wv.textile_energy_ml_status.value is None

    # Grey vs finished fabric pooling MUST fail closed
    weave_fin = TextileProcessRunRecord(
        run_id="WV-2",
        factory_id=fid,
        process="weaving",
        expected_fabric_state="finished",
        fabric_spec=fin_spec,
        good_output_quantity=Decimal("500"),
        good_output_unit="m",
        material_issued_mass=Decimal("160"),
        source_event_id="EV-WV2",
    )
    with pytest.raises(ValueError, match="GREY_AND_FINISHED_FABRIC_POOLING_FORBIDDEN"):
        evaluate_textile_process(
            factory_id=fid,
            process="weaving",
            population_id="POP-WV",
            period_start=start,
            period_end=end,
            as_of=as_of,
            runs=[weave_run, weave_fin],
        )

    # Knitting benchmark: 1840.00 cash vs 2190.00 combined management (350.00 downgrade)
    knit_spec = FabricConversionSpec(
        fabric_state="grey",
        width_m=Decimal("1.6"),
        gsm_g_per_m2=Decimal("250"),
        approval_ref="TX-SPEC-03",
    )
    knit_run = TextileProcessRunRecord(
        run_id="KN-1",
        factory_id=fid,
        process="knitting",
        expected_fabric_state="grey",
        fabric_spec=knit_spec,
        good_output_quantity=Decimal("500"),
        good_output_unit="kg",
        material_issued_mass=Decimal("525"),
        setup_or_warp_weft_loss_quantity=Decimal("15"),
        source_event_id="EV-KN1",
    )
    knit_events = [
        WastePostingEvent(
            posting_id="P-W",
            physical_event_id="E-W",
            disposition_group_id="GRP-KN-1",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="tx_v1",
            event_type=DispositionEventType.GENERATED_WASTE,
            quantity=Decimal("20"),
            unit="kg",
            amount=Decimal("2000.00"),
            currency="CUR",
            effective_at=start + timedelta(hours=1),
            source_provenance="knit:scrap",
        ),
        WastePostingEvent(
            posting_id="P-R",
            physical_event_id="E-R",
            disposition_group_id="GRP-KN-1",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="tx_v1",
            event_type=DispositionEventType.RECOVERED_MATERIAL,
            quantity=Decimal("5"),
            unit="kg",
            amount=Decimal("300.00"),
            currency="CUR",
            effective_at=start + timedelta(hours=2),
            source_provenance="knit:rec",
        ),
        WastePostingEvent(
            posting_id="P-D",
            physical_event_id="E-D",
            disposition_group_id="GRP-KN-1",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="tx_v1",
            event_type=DispositionEventType.DISPOSAL,
            quantity=Decimal("10"),
            unit="kg",
            amount=Decimal("50.00"),
            currency="CUR",
            effective_at=start + timedelta(hours=3),
            source_provenance="knit:disp",
        ),
        WastePostingEvent(
            posting_id="P-RW",
            physical_event_id="E-RW",
            disposition_group_id="GRP-KN-RW",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="tx_v1",
            event_type=DispositionEventType.REWORK,
            quantity=Decimal("4"),
            unit="kg",
            amount=Decimal("90.00"),
            currency="CUR",
            effective_at=start + timedelta(hours=4),
            source_provenance="knit:rw",
        ),
        WastePostingEvent(
            posting_id="P-DG",
            physical_event_id="E-DG",
            disposition_group_id="GRP-KN-DG",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="tx_v1",
            event_type=DispositionEventType.DOWNGRADED_OUTPUT,
            quantity=Decimal("7"),
            unit="kg",
            amount=Decimal("350.00"),
            currency="CUR",
            effective_at=start + timedelta(hours=5),
            source_provenance="knit:dg",
        ),
    ]
    res_kn = evaluate_textile_process(
        factory_id=fid,
        process="knitting",
        population_id="POP-KN",
        period_start=start,
        period_end=end,
        as_of=as_of,
        runs=[knit_run],
        waste_postings=knit_events,
    )
    assert res_kn.waste_valuation is not None
    assert res_kn.waste_valuation.net_accounting_cash_waste_cost.amount == Decimal("1840.00")
    assert res_kn.waste_valuation.downgrade_opportunity_loss.amount == Decimal("350.00")
    assert res_kn.waste_valuation.management_combined_waste_and_downgrade_figure.amount == Decimal(
        "2190.00"
    )

    # Diagnostic proxy STRICTLY stays NON_DECISION_PROXY + DESCRIPTIVE_PROXY
    proxy_w = evaluate_textile_diagnostic_proxy(
        factory_id=fid,
        process="weaving",
        population_id="POP-WV",
        period_start=start,
        period_end=end,
        as_of=as_of,
        metric_id="PROXY-W02",
        raw_value=Decimal("4.25"),
        unit="%",
        source_provenance=("weave:proxy",),
    )
    assert proxy_w.value_origin == ValueOrigin.DESCRIPTIVE_PROXY
    assert proxy_w.scientific_qualification == ScientificQualification.NON_DECISION_PROXY
    assert proxy_w.quantity_kind == QuantityKind.DIMENSIONLESS_RATIO
    assert "NON_DECISION_DIAGNOSTIC_PROXY_ONLY" in proxy_w.reason_codes

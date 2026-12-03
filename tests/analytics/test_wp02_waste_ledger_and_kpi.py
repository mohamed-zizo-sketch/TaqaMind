"""Reference benchmarks and adversarial tests for waste disposition ledger & shared KPIs."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics import (
    DispositionEventType,
    FinancialAuthorityStatus,
    KPICalculationContext,
    ObservationPair,
    PostingAdmissionStatus,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
    WasteDispositionLedger,
    WastePostingEvent,
    aggregate_physical_sum,
    compute_cost_per_qualified_output,
    compute_mix_standardized_intensity_delta,
    compute_ratio_kpi,
    compute_support_coverage,
)


def _ts() -> datetime:
    return datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def test_textile_benchmark_1840_cash_vs_2190_combined_and_purchase_issue_separation() -> None:
    fid = uuid4()
    ledger = WasteDispositionLedger(factory_id=fid, currency="CUR")
    t = _ts()

    def _ev(
        pid: str,
        phys_id: str,
        grp: str,
        etype: DispositionEventType,
        qty: str,
        amt: str,
        supersedes: str | None = None,
    ) -> WastePostingEvent:
        return WastePostingEvent(
            posting_id=pid,
            physical_event_id=phys_id,
            disposition_group_id=grp,
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="TX-ACC-v1",
            event_type=etype,
            quantity=Decimal(qty),
            unit="kg",
            amount=Decimal(amt),
            currency="CUR",
            effective_at=t,
            source_provenance="ERP-GL-TX",
            supersedes_posting_id=supersedes,
        )

    # Accepted TX-BA ORIG-03A/B reference:
    # Gross scrap = 15 * 120 = 1800; Recovery = 10 * 25 = 250; Disposal = 5 * 4 = 20;
    # Rework incremental = 15 * 18 = 270 -> Net cash = 1800 - 250 + 20 + 270 = 1840.00 CUR
    # Downgrade opp loss = 10 * 35 = 350 -> Combined management figure = 2190.00 CUR
    # Also verify purchase & issue are stored separately and NOT folded into net waste cost!
    assert (
        ledger.admit(
            _ev(
                "P-BUY", "EV-BUY", "GRP-MAT", DispositionEventType.MATERIAL_PURCHASE, "500", "60000"
            )
        )
        == PostingAdmissionStatus.FIRST_VALID
    )
    assert (
        ledger.admit(
            _ev("P-ISS", "EV-ISS", "GRP-MAT", DispositionEventType.MATERIAL_ISSUE, "15", "1800")
        )
        == PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED
    )
    assert (
        ledger.admit(
            _ev("P-SCRAP", "EV-SCRAP", "GRP-W1", DispositionEventType.GENERATED_WASTE, "15", "1800")
        )
        == PostingAdmissionStatus.FIRST_VALID
    )
    # Exact replay must be idempotent
    assert (
        ledger.admit(
            _ev("P-SCRAP", "EV-SCRAP", "GRP-W1", DispositionEventType.GENERATED_WASTE, "15", "1800")
        )
        == PostingAdmissionStatus.EXACT_REPLAY_IGNORED
    )
    assert (
        ledger.admit(
            _ev("P-REC", "EV-REC", "GRP-W1", DispositionEventType.RECOVERED_MATERIAL, "10", "250")
        )
        == PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED
    )
    assert (
        ledger.admit(_ev("P-DISP", "EV-DISP", "GRP-W1", DispositionEventType.DISPOSAL, "5", "20"))
        == PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED
    )
    assert (
        ledger.admit(_ev("P-RWK", "EV-RWK", "GRP-RWK", DispositionEventType.REWORK, "15", "270"))
        == PostingAdmissionStatus.FIRST_VALID
    )
    assert (
        ledger.admit(
            _ev(
                "P-DOWN", "EV-DOWN", "GRP-DOWN", DispositionEventType.DOWNGRADED_OUTPUT, "10", "350"
            )
        )
        == PostingAdmissionStatus.FIRST_VALID
    )

    # Physical mass check on GRP-W1: 15 kg waste = 10 kg recovered + 5 kg disposed -> 0 kg residual
    assert ledger.physical_balance_check(
        disposition_group_id="GRP-W1", total_material_unit="kg"
    ) == Decimal(0)

    summary = ledger.summarize()
    assert summary.replayed_ignored_count == 1
    assert summary.purchased_material_cost.amount == Decimal("60000.00")
    assert summary.issued_material_cost.amount == Decimal("1800.00")
    assert summary.gross_waste_cost.amount == Decimal("1800.00")
    assert summary.recovery_credit.amount == Decimal("250.00")
    assert summary.disposal_cost.amount == Decimal("20.00")
    assert summary.incremental_rework_cost.amount == Decimal("270.00")
    assert summary.net_accounting_cash_waste_cost.amount == Decimal("1840.00")
    assert summary.downgrade_opportunity_loss.amount == Decimal("350.00")
    assert summary.management_combined_waste_and_downgrade_figure.amount == Decimal("2190.00")


def test_posting_conflict_double_count_adjustment_and_signed_negative_net_cost() -> None:
    fid = uuid4()
    ledger = WasteDispositionLedger(factory_id=fid, currency="USD")
    t = _ts()

    p1 = WastePostingEvent(
        posting_id="P-001",
        physical_event_id="EV-001",
        disposition_group_id="GRP-1",
        factory_id=fid,
        sector=SectorId.IRON_MANUFACTURING,
        process="scrap_yard_reception",
        accounting_policy_version="IR-v1",
        event_type=DispositionEventType.GENERATED_WASTE,
        quantity=Decimal("100"),
        unit="kg",
        amount=Decimal("200"),
        currency="USD",
        effective_at=t,
        source_provenance="SAP-MM",
    )
    assert ledger.admit(p1) == PostingAdmissionStatus.FIRST_VALID

    # Conflicting payload under same posting_id fails closed
    p1_conflict = p1.model_copy(update={"amount": Decimal("250")})
    with pytest.raises(ValueError, match="CONFLICTING_POSTING_IDENTITY"):
        ledger.admit(p1_conflict)

    # Repeated inspection/waste event for same physical item rejected
    p_dup_phys = p1.model_copy(update={"posting_id": "P-002"})
    with pytest.raises(ValueError, match="DUPLICATE_PHYSICAL_WASTE_OR_REJECT_POSTING"):
        ledger.admit(p_dup_phys)

    # Rework + full scrap overlap on same disposition_group_id rejected
    p_overlap_rwk = p1.model_copy(
        update={
            "posting_id": "P-003",
            "physical_event_id": "EV-003",
            "event_type": DispositionEventType.REWORK,
            "amount": Decimal("30"),
        }
    )
    with pytest.raises(ValueError, match="DOUBLE_COUNT_FULL_SCRAP_AND_REWORK_FOR_GROUP"):
        ledger.admit(p_overlap_rwk)

    # Adjustment supersedes P-001; recovery credit exceeding gross cost keeps negative net cost
    p_adj = p1.model_copy(
        update={
            "posting_id": "P-001-ADJ",
            "amount": Decimal("100"),
            "supersedes_posting_id": "P-001",
        }
    )
    assert ledger.admit(p_adj) == PostingAdmissionStatus.ADJUSTMENT_ADMITTED

    p_rec = WastePostingEvent(
        posting_id="P-REC-1",
        physical_event_id="EV-REC-1",
        disposition_group_id="GRP-1",
        factory_id=fid,
        sector=SectorId.IRON_MANUFACTURING,
        process="scrap_yard_reception",
        accounting_policy_version="IR-v1",
        event_type=DispositionEventType.RECOVERED_MATERIAL,
        quantity=Decimal("90"),
        unit="kg",
        amount=Decimal("150"),
        currency="USD",
        effective_at=t,
        source_provenance="SAP-SD",
    )
    assert ledger.admit(p_rec) == PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED

    # Excess recovery claim on same group violates material conservation (90+90 > 100 kg)
    with pytest.raises(ValueError, match="MATERIAL_CONSERVATION_VIOLATED"):
        ledger.admit(
            p_rec.model_copy(update={"posting_id": "P-REC-2", "physical_event_id": "EV-REC-2"})
        )
    # Same physical event double-claimed fails closed on duplicate claim guard
    with pytest.raises(ValueError, match="DUPLICATE_PHYSICAL_RECOVERY_OR_RECYCLE_CLAIM"):
        ledger.admit(p_rec.model_copy(update={"posting_id": "P-REC-DUP"}))

    # Signed negative net cash cost preserved (100 gross - 150 credit = -50.00 USD)
    assert ledger.summarize().net_accounting_cash_waste_cost.amount == Decimal("-50.00")


def test_shared_kpi_ratio_of_sums_coverage_zero_denom_and_cross_factory_rejection() -> None:
    fid = uuid4()
    other_fid = uuid4()
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    as_of = datetime(2026, 11, 2, 1, 0, tzinfo=UTC)

    # ORIG-01A/B + ORIG-08 partial coverage (10+19)/(50+950) = 2.9% vs 1 missing row
    ctx = KPICalculationContext(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        measurement_grain="shift_run",
        population_id="POP-RATE",
        period_start=start,
        period_end=end,
        as_of=as_of,
        metric_id="KPI-W02A",
        expected_count=3,
        expected_denominator_quantity=Decimal("1200"),
    )
    obs = [
        ObservationPair(
            record_id="R1",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-RATE",
            numerator=Decimal("10"),
            numerator_unit="kg",
            denominator=Decimal("50"),
            denominator_unit="kg",
            qualification=ScientificQualification.QUALIFIED,
        ),
        ObservationPair(
            record_id="R2",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-RATE",
            numerator=Decimal("19"),
            numerator_unit="kg",
            denominator=Decimal("950"),
            denominator_unit="kg",
            qualification=ScientificQualification.QUALIFIED,
        ),
        ObservationPair(
            record_id="R3-MISSING",
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            measurement_grain="shift_run",
            population_id="POP-RATE",
            numerator=None,
            numerator_unit="kg",
            denominator=Decimal("200"),
            denominator_unit="kg",
            qualification=ScientificQualification.QUALIFIED,
        ),
    ]
    res = compute_ratio_kpi(
        ctx=ctx,
        observations=obs,
        canonical_numerator_unit="kg",
        canonical_denominator_unit="kg",
        output_unit="%",
        percentage=True,
    )
    assert res.availability == ResultAvailability.PARTIAL
    assert res.value == Decimal("2.9")  # Ratio-of-sums, NEVER naive mean 11%
    assert res.coverage.observed_count == 2
    assert res.coverage.missing_count == 1
    assert res.coverage.row_coverage_pct is not None
    assert round(float(res.coverage.row_coverage_pct), 2) == 66.67
    assert res.coverage.quantity_coverage_pct is not None
    assert round(float(res.coverage.quantity_coverage_pct), 2) == 83.33

    # Zero denominator returns UNDEFINED (NOT 0)
    zero_obs = [obs[0].model_copy(update={"numerator": Decimal("0"), "denominator": Decimal("0")})]
    zres = compute_ratio_kpi(
        ctx=ctx.model_copy(update={"expected_count": 1, "expected_denominator_quantity": None}),
        observations=zero_obs,
        canonical_numerator_unit="kg",
        canonical_denominator_unit="kg",
        output_unit="%",
        percentage=True,
    )
    assert zres.availability == ResultAvailability.UNDEFINED
    assert zres.value is None

    # Measured zero numerator with positive denominator returns valid 0 (not UNAVAILABLE)
    meas_zero_res = aggregate_physical_sum(
        ctx=ctx.model_copy(update={"metric_id": "KPI-W01", "expected_count": 1}),
        observations=[obs[0].model_copy(update={"numerator": Decimal("0")})],
        canonical_unit="kg",
    )
    assert meas_zero_res.availability == ResultAvailability.AVAILABLE
    assert meas_zero_res.value == Decimal("0")

    # Cost per qualified output & support coverage
    cov_res = compute_support_coverage(
        ctx=ctx.model_copy(update={"metric_id": "D01.SOURCE"}),
        observations=obs,
        canonical_denominator_unit="kg",
    )
    assert cov_res.availability == ResultAvailability.PARTIAL

    cost_kpi = compute_cost_per_qualified_output(
        ctx=ctx.model_copy(update={"metric_id": "C04", "expected_count": 2}),
        total_eligible_cost=Decimal("1840.00"),
        currency="CUR",
        financial_authority=FinancialAuthorityStatus.APPROVED,
        qualified_outputs=obs[:2],
        canonical_output_unit="kg",
    )
    # 1840.00 / (10 + 19 = 29 kg) -> 63.45 CUR/kg
    assert cost_kpi.value == Decimal("63.45")
    assert cost_kpi.quantity_kind == QuantityKind.CURRENCY_PER_UNIT

    # Mix-standardized intensity delta
    mix_res = compute_mix_standardized_intensity_delta(
        current_groups={"A": (20, 100), "B": (60, 200)},
        ref_intensities={"A": Decimal("0.25"), "B": Decimal("0.25")},
        ref_weights={"A": Decimal("0.5"), "B": Decimal("0.5")},
        unit="kg/kg",
    )
    assert mix_res.availability == ResultAvailability.AVAILABLE
    assert mix_res.fixed_weight_standardized == Decimal("0.25")
    assert mix_res.within_group_delta == Decimal("0")

    # Cross-factory observation must fail closed
    cross_obs = obs[0].model_copy(update={"factory_id": other_fid})
    with pytest.raises(ValueError, match="CROSS_FACTORY_AGGREGATION_FORBIDDEN"):
        aggregate_physical_sum(ctx=ctx, observations=[cross_obs], canonical_unit="kg")


def test_f02_material_conservation_and_distinct_vs_overlapping_recovery() -> None:
    fid = uuid4()
    t = _ts()

    def _ev(
        pid: str, phys: str, grp: str, etype: DispositionEventType, q: str, amt: str
    ) -> WastePostingEvent:
        return WastePostingEvent(
            posting_id=pid,
            physical_event_id=phys,
            disposition_group_id=grp,
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process="knitting",
            accounting_policy_version="TX-ACC-v1",
            event_type=etype,
            quantity=Decimal(q),
            unit="kg",
            amount=Decimal(amt),
            currency="CUR",
            effective_at=t,
            source_provenance="ERP-GL",
        )

    # 1. 100 generated + 100 recovered + 50 recycled exceeds conservation (150 > 100)
    l1 = WasteDispositionLedger(factory_id=fid, currency="CUR")
    l1.admit(_ev("P1", "E1", "G1", DispositionEventType.GENERATED_WASTE, "100", "1000"))
    l1.admit(_ev("P2", "E2", "G1", DispositionEventType.RECOVERED_MATERIAL, "100", "250"))
    with pytest.raises(ValueError, match="MATERIAL_CONSERVATION_VIOLATED"):
        l1.admit(_ev("P3", "E3", "G1", DispositionEventType.RECYCLED_MATERIAL, "50", "125"))
    # State remains unmutated and valid at 2 postings
    assert l1.summarize().recovery_credit.amount == Decimal("250.00")

    # 2. Recovery of positive material without admitted generated waste rejected
    l2 = WasteDispositionLedger(factory_id=fid, currency="CUR")
    with pytest.raises(ValueError, match="MISSING_GENERATED_WASTE_BASELINE"):
        l2.admit(_ev("P1", "E1", "G2", DispositionEventType.RECOVERED_MATERIAL, "50", "100"))
    assert l2.summarize().admitted_posting_count == 0

    # 3. Explicit generated waste = 0 with positive recovery rejected
    l3 = WasteDispositionLedger(factory_id=fid, currency="CUR")
    l3.admit(_ev("P1", "E1", "G3", DispositionEventType.GENERATED_WASTE, "0", "0"))
    with pytest.raises(ValueError, match="MATERIAL_CONSERVATION_VIOLATED"):
        l3.admit(_ev("P2", "E2", "G3", DispositionEventType.RECOVERED_MATERIAL, "10", "25"))

    # 4. Recovered and recycled claiming same physical_event_id rejected
    l4 = WasteDispositionLedger(factory_id=fid, currency="CUR")
    l4.admit(_ev("P1", "E1", "G4", DispositionEventType.GENERATED_WASTE, "100", "1000"))
    l4.admit(_ev("P2", "E_SAME", "G4", DispositionEventType.RECOVERED_MATERIAL, "40", "100"))
    with pytest.raises(ValueError, match="DUPLICATE_PHYSICAL_RECOVERY_OR_RECYCLE_CLAIM"):
        l4.admit(_ev("P3", "E_SAME", "G4", DispositionEventType.RECYCLED_MATERIAL, "40", "100"))

    # 5. Distinct physical quantities (60 recovered + 40 recycled <= 100 generated) both admitted
    l5 = WasteDispositionLedger(factory_id=fid, currency="CUR")
    l5.admit(_ev("P1", "E1", "G5", DispositionEventType.GENERATED_WASTE, "100", "1000"))
    assert (
        l5.admit(_ev("P2", "E_REC", "G5", DispositionEventType.RECOVERED_MATERIAL, "60", "150"))
        == PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED
    )
    assert (
        l5.admit(_ev("P3", "E_RCY", "G5", DispositionEventType.RECYCLED_MATERIAL, "40", "80"))
        == PostingAdmissionStatus.DISTINCT_EVENT_ADMITTED
    )
    assert l5.summarize().recovery_credit.amount == Decimal("230.00")


def test_f03_adjustment_invariants_and_atomic_rollback_on_rejection() -> None:
    fid = uuid4()
    t = _ts()

    def _ev(
        pid: str,
        phys: str,
        grp: str,
        etype: DispositionEventType,
        q: str,
        amt: str,
        *,
        sup: str | None = None,
        proc: str = "knitting",
        pol: str = "v1",
    ) -> WastePostingEvent:
        return WastePostingEvent(
            posting_id=pid,
            physical_event_id=phys,
            disposition_group_id=grp,
            factory_id=fid,
            sector=SectorId.TEXTILE,
            process=proc,
            accounting_policy_version=pol,
            event_type=etype,
            quantity=Decimal(q),
            unit="kg",
            amount=Decimal(amt),
            currency="CUR",
            effective_at=t,
            source_provenance="ERP-GL",
            supersedes_posting_id=sup,
        )

    ledger = WasteDispositionLedger(factory_id=fid, currency="CUR")
    ledger.admit(_ev("PA1", "EP1", "GA", DispositionEventType.GENERATED_WASTE, "50", "500"))
    ledger.admit(_ev("PR1", "EP_RWK", "GB", DispositionEventType.REWORK, "10", "100"))

    # Atomic rejection check: GENERATED_WASTE onto GB fails rework overlap, must NOT poison EP_CLEAN
    with pytest.raises(ValueError, match="DOUBLE_COUNT_REWORK_AND_FULL_SCRAP_FOR_GROUP"):
        ledger.admit(
            _ev("PW1", "EP_CLEAN", "GB", DispositionEventType.GENERATED_WASTE, "10", "100")
        )
    assert (
        ledger.admit(
            _ev("PW_OK", "EP_CLEAN", "GC", DispositionEventType.GENERATED_WASTE, "10", "100")
        )
        == PostingAdmissionStatus.FIRST_VALID
    )

    # Reject cross-group, cross-physical-event, cross-process, policy-change adjustments
    with pytest.raises(ValueError, match="ADJUSTMENT_CROSS_GROUP_FORBIDDEN"):
        ledger.admit(
            _ev(
                "PA_BAD1", "EP1", "GC", DispositionEventType.GENERATED_WASTE, "40", "400", sup="PA1"
            )
        )
    with pytest.raises(ValueError, match="ADJUSTMENT_CROSS_PHYSICAL_EVENT_FORBIDDEN"):
        ledger.admit(
            _ev(
                "PA_BAD2",
                "EP_X",
                "GA",
                DispositionEventType.GENERATED_WASTE,
                "40",
                "400",
                sup="PA1",
            )
        )
    with pytest.raises(ValueError, match="ADJUSTMENT_CROSS_PROCESS_FORBIDDEN"):
        ledger.admit(
            _ev(
                "PA_BAD3",
                "EP1",
                "GA",
                DispositionEventType.GENERATED_WASTE,
                "40",
                "400",
                sup="PA1",
                proc="weaving",
            )
        )
    with pytest.raises(ValueError, match="ADJUSTMENT_POLICY_CHANGE_REQUIRES_AUTHORIZATION"):
        ledger.admit(
            _ev(
                "PA_BAD4",
                "EP1",
                "GA",
                DispositionEventType.GENERATED_WASTE,
                "40",
                "400",
                sup="PA1",
                pol="v2",
            )
        )

    # Valid adjustment succeeds and exact replay is idempotent
    adj = _ev("PA2", "EP1", "GA", DispositionEventType.GENERATED_WASTE, "60", "600", sup="PA1")
    assert ledger.admit(adj) == PostingAdmissionStatus.ADJUSTMENT_ADMITTED
    assert ledger.admit(adj) == PostingAdmissionStatus.EXACT_REPLAY_IGNORED
    with pytest.raises(ValueError, match="CONFLICTING_POSTING_IDENTITY"):
        ledger.admit(adj.model_copy(update={"amount": Decimal("650")}))

    # Already-superseded or competing second adjustment rejected
    with pytest.raises(ValueError, match="ALREADY_SUPERSEDED_POSTING"):
        ledger.admit(
            _ev("PA3", "EP1", "GA", DispositionEventType.GENERATED_WASTE, "70", "700", sup="PA1")
        )


def test_f04_unconfirmed_predicted_synthetic_cannot_acquire_qualification() -> None:
    fid = uuid4()
    start = datetime(2026, 11, 1, tzinfo=UTC)
    end = datetime(2026, 11, 2, tzinfo=UTC)
    ctx = KPICalculationContext(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        measurement_grain="beam_batch",
        population_id="POP-UNCONF",
        period_start=start,
        period_end=end,
        as_of=end,
        metric_id="KPI-W02A",
        expected_count=1,
    )

    # 1. Predicted + unconfirmed observation keeps origin=PREDICTED & qual=UNCONFIRMED
    pred_obs = ObservationPair(
        record_id="OBS-P",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="weaving",
        measurement_grain="beam_batch",
        population_id="POP-UNCONF",
        numerator=Decimal("10"),
        numerator_unit="kg",
        denominator=Decimal("100"),
        denominator_unit="kg",
        origin=ValueOrigin.PREDICTED,
        qualification=ScientificQualification.UNCONFIRMED,
    )
    rk = compute_ratio_kpi(
        ctx=ctx,
        observations=[pred_obs],
        canonical_numerator_unit="kg",
        canonical_denominator_unit="kg",
        output_unit="%",
        percentage=True,
    )
    assert rk.value_origin == ValueOrigin.PREDICTED
    assert rk.scientific_qualification == ScientificQualification.UNCONFIRMED

    rc = compute_support_coverage(ctx=ctx, observations=[pred_obs])
    assert rc.value_origin == ValueOrigin.PREDICTED
    assert rc.scientific_qualification == ScientificQualification.UNCONFIRMED

    # 2. Cost per qualified output rejects unconfirmed or synthetic inputs
    with pytest.raises(ValueError, match="COST_INTENSITY_REQUIRES_QUALIFIED_ACTUAL_OUTPUTS"):
        compute_cost_per_qualified_output(
            ctx=ctx.model_copy(update={"metric_id": "C04"}),
            total_eligible_cost=Decimal("500"),
            currency="CUR",
            financial_authority=FinancialAuthorityStatus.APPROVED,
            qualified_outputs=[pred_obs],
            canonical_output_unit="kg",
        )

    # 3. WastePostingEvent rejects PREDICTED, SCENARIO, DESCRIPTIVE_PROXY origins
    for bad_orig in (ValueOrigin.PREDICTED, ValueOrigin.SCENARIO, ValueOrigin.DESCRIPTIVE_PROXY):
        with pytest.raises(ValidationError, match="NON_ACTUAL_ORIGIN_FORBIDDEN_IN_POSTING_LEDGER"):
            WastePostingEvent(
                posting_id="PX",
                physical_event_id="EX",
                disposition_group_id="GX",
                factory_id=fid,
                sector=SectorId.TEXTILE,
                process="weaving",
                accounting_policy_version="v1",
                event_type=DispositionEventType.GENERATED_WASTE,
                quantity=Decimal("10"),
                unit="kg",
                amount=Decimal("100"),
                currency="CUR",
                effective_at=_ts(),
                source_provenance="ML-PRED",
                value_origin=bad_orig,
            )

    # 4. model_copy bypasses on ObservationPair & KPICalculationContext fail closed
    bad_ctx = ctx.model_copy(update={"period_start": datetime(2026, 11, 5, tzinfo=UTC)})
    with pytest.raises(ValidationError, match="INVALID_PERIOD_RANGE"):
        compute_support_coverage(ctx=bad_ctx, observations=[])


def test_f06_f07_f08_f09_kpi_integrity_entry_gate() -> None:
    fid = uuid4()
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    closed_as_of = datetime(2026, 11, 3, 0, 0, tzinfo=UTC)

    # F06: Duplicate output records in compute_cost_per_qualified_output
    ctx6 = KPICalculationContext(
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        measurement_grain="shift_run",
        population_id="POP-F06",
        period_start=start,
        period_end=end,
        as_of=closed_as_of,
        metric_id="C04",
        expected_count=2,
    )
    obs_r1 = ObservationPair(
        record_id="R1",
        source_event_id="EV-R1",
        factory_id=fid,
        sector=SectorId.TEXTILE,
        process="knitting",
        measurement_grain="shift_run",
        population_id="POP-F06",
        numerator=Decimal("10"),
        numerator_unit="kg",
        origin=ValueOrigin.MEASURED,
        qualification=ScientificQualification.QUALIFIED,
    )
    with pytest.raises(ValueError, match="DUPLICATE_OBSERVATION_IDENTITY"):
        compute_cost_per_qualified_output(
            ctx=ctx6,
            total_eligible_cost=Decimal("100"),
            currency="CUR",
            financial_authority=FinancialAuthorityStatus.APPROVED,
            qualified_outputs=[obs_r1, obs_r1],
            canonical_output_unit="kg",
        )
    # Conflicting duplicate record_id rejected even with deduplicate_exact=True
    with pytest.raises(ValueError, match="CONFLICTING_DUPLICATE_OBSERVATION_IDENTITY"):
        compute_cost_per_qualified_output(
            ctx=ctx6,
            total_eligible_cost=Decimal("100"),
            currency="CUR",
            financial_authority=FinancialAuthorityStatus.APPROVED,
            qualified_outputs=[obs_r1, obs_r1.model_copy(update={"numerator": Decimal("20")})],
            canonical_output_unit="kg",
            deduplicate_exact=True,
        )
    # Different record_id referencing same physical source_event_id rejected
    with pytest.raises(ValueError, match="DUPLICATE_PHYSICAL_SOURCE_EVENT"):
        compute_cost_per_qualified_output(
            ctx=ctx6,
            total_eligible_cost=Decimal("100"),
            currency="CUR",
            financial_authority=FinancialAuthorityStatus.APPROVED,
            qualified_outputs=[obs_r1, obs_r1.model_copy(update={"record_id": "R1-ALIAS"})],
            canonical_output_unit="kg",
        )
    # Exact deduplication yields PARTIAL 10.00 CUR/kg (denominator 10 kg, expected 2, observed 1)
    dedup_res = compute_cost_per_qualified_output(
        ctx=ctx6,
        total_eligible_cost=Decimal("100"),
        currency="CUR",
        financial_authority=FinancialAuthorityStatus.APPROVED,
        qualified_outputs=[obs_r1, obs_r1],
        canonical_output_unit="kg",
        deduplicate_exact=True,
    )
    assert dedup_res.availability == ResultAvailability.PARTIAL
    assert dedup_res.value == Decimal("10.00")
    assert dedup_res.coverage.duplicate_ignored_count == 1
    assert dedup_res.coverage.absent_expected_count == 1

    # F06 compatible unit conversion on distinct outputs: 10 kg + 0.01 t = 20 kg -> 5.00 CUR/kg
    obs_r2_t = obs_r1.model_copy(
        update={
            "record_id": "R2",
            "source_event_id": "EV-R2",
            "numerator": Decimal("0.01"),
            "numerator_unit": "t",
        }
    )
    ok_f06 = compute_cost_per_qualified_output(
        ctx=ctx6,
        total_eligible_cost=Decimal("100"),
        currency="CUR",
        financial_authority=FinancialAuthorityStatus.APPROVED,
        qualified_outputs=[obs_r1, obs_r2_t],
        canonical_output_unit="kg",
    )
    assert ok_f06.availability == ResultAvailability.AVAILABLE
    assert ok_f06.value == Decimal("5.00")

    # F07: Dimensional integrity of ratio results
    obs7_kg = obs_r1.model_copy(
        update={
            "source_event_id": None,
            "population_id": "POP-F07",
            "denominator": Decimal("100"),
            "denominator_unit": "kg",
        }
    )
    ctx7 = ctx6.model_copy(update={"population_id": "POP-F07", "expected_count": 1})
    with pytest.raises(ValueError, match="INVALID_RATIO_DIMENSIONAL_CLAIM"):
        compute_ratio_kpi(
            ctx=ctx7,
            observations=[obs7_kg],
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="kWh/kg",
            percentage=True,
        )
    # Valid electrical energy per mass (SEC: 150 kWh / 100 kg = 1.5 kWh/kg)
    obs7_kwh = obs7_kg.model_copy(update={"numerator": Decimal("150"), "numerator_unit": "kWh"})
    sec_res = compute_ratio_kpi(
        ctx=ctx7.model_copy(update={"metric_id": "KPI-E03"}),
        observations=[obs7_kwh],
        canonical_numerator_unit="kWh",
        canonical_denominator_unit="kg",
        output_unit="kWh/kg",
        output_quantity_kind=QuantityKind.SPECIFIC_ELECTRICAL_ENERGY,
        percentage=False,
    )
    assert sec_res.availability == ResultAvailability.AVAILABLE
    assert sec_res.value == Decimal("1.5")
    assert sec_res.quantity_kind == QuantityKind.SPECIFIC_ELECTRICAL_ENERGY

    # F08: Closed-period and as_of authority
    ctx8_unclosed = ctx7.model_copy(update={"as_of": start, "require_closed_period": True})
    res8_withheld = aggregate_physical_sum(
        ctx=ctx8_unclosed, observations=[obs7_kg], canonical_unit="kg"
    )
    assert res8_withheld.availability == ResultAvailability.UNAVAILABLE
    assert res8_withheld.value is None
    assert "PERIOD_NOT_CLOSED_AS_OF_CUTOFF" in res8_withheld.reason_codes

    # Explicit open-period provisional calculation returns PARTIAL with PROVISIONAL_OPEN_PERIOD
    res8_prov = aggregate_physical_sum(
        ctx=ctx8_unclosed.model_copy(update={"require_closed_period": False}),
        observations=[obs7_kg],
        canonical_unit="kg",
    )
    assert res8_prov.availability == ResultAvailability.PARTIAL
    assert res8_prov.value == Decimal("10")
    assert res8_prov.coverage.is_provisional_open_period is True
    assert "PROVISIONAL_OPEN_PERIOD" in res8_prov.reason_codes

    # Observation inside period after as_of rejected; outside period also rejected
    with pytest.raises(ValueError, match="OBSERVATION_AFTER_AS_OF_CUTOFF"):
        aggregate_physical_sum(
            ctx=ctx7.model_copy(
                update={
                    "as_of": datetime(2026, 11, 1, 6, 0, tzinfo=UTC),
                    "require_closed_period": False,
                }
            ),
            observations=[
                obs7_kg.model_copy(update={"observed_at": datetime(2026, 11, 1, 12, 0, tzinfo=UTC)})
            ],
            canonical_unit="kg",
        )
    with pytest.raises(ValueError, match="OBSERVATION_OUTSIDE_REPORTING_PERIOD"):
        aggregate_physical_sum(
            ctx=ctx7,
            observations=[
                obs7_kg.model_copy(update={"observed_at": datetime(2026, 11, 2, 1, 0, tzinfo=UTC)})
            ],
            canonical_unit="kg",
        )

    # F09: Coverage accounting distinguishes absent expected vs missing submitted vs measured zero
    cov9 = compute_support_coverage(
        ctx=ctx6.model_copy(update={"metric_id": "D01.SOURCE", "expected_count": 3}),
        observations=[
            obs_r1,
            obs_r1.model_copy(
                update={
                    "record_id": "R-ZERO",
                    "source_event_id": "EV-Z",
                    "numerator": Decimal("0"),
                }
            ),
        ],
    )
    assert cov9.coverage.expected_count == 3
    assert cov9.coverage.submitted_count == 2
    assert cov9.coverage.observed_count == 2
    assert cov9.coverage.missing_count == 0
    assert cov9.coverage.absent_expected_count == 1
    assert cov9.coverage.total_missing_support_count == 1
    assert cov9.coverage.measured_zero_count == 1
    assert cov9.availability == ResultAvailability.PARTIAL

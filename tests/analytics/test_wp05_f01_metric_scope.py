"""Permanent independent references and admission guards for the twelve V1 extensions."""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, localcontext
from uuid import UUID

import pytest

from taqamind.analytics.contracts import (
    FinancialAuthorityStatus,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
    revalidate_result_envelope,
)
from taqamind.analytics.financial import CurrencyAmount, ValuationMethod
from taqamind.analytics.kpi_engine import KPICalculationContext
from taqamind.analytics.sectors import EvidenceScope
from taqamind.analytics.sectors.food_cip import (
    ChangeoverEvent,
    CIPCycle,
    CompletedEventInventory,
    ConsumptionReading,
    OperatingCalendar,
    compute_food_changeover_duration,
    compute_food_cip_metric,
)
from taqamind.analytics.sectors.iron_inventory import (
    AccountingBasis,
    InventoryAmount,
    InventoryBoundary,
    InventoryLedgerWindow,
    OwnedStockExposure,
    RecognizedInventoryFlow,
    compute_iron_inventory_turnover,
)
from taqamind.analytics.sectors.iron_supplier import (
    RecordedComponent,
    SourceRowInventory,
    SupplierSourceRow,
    SupplierStratum,
    compute_iron_supplier_metric,
)

START = datetime(2025, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
END = START + DAY
FACTORY = UUID(int=1)
OTHER_FACTORY = UUID(int=2)


def scope(sector, process, grain):
    return EvidenceScope(
        factory_id=FACTORY,
        sector=sector,
        process=process,
        measurement_grain=grain,
        population_id="independently-pinned-population",
    )


def context(metric, cohort, *, as_of=None):
    return KPICalculationContext(
        **cohort.scope.model_dump(),
        metric_id=metric,
        period_start=cohort.period_start,
        period_end=cohort.period_end,
        as_of=as_of or cohort.released_at,
    )


def supplier_fixture(values, *, expected_extra=()):
    receiving = scope(SectorId.IRON_MANUFACTURING, "scrap_yard_reception", "source_row")
    stratum = SupplierStratum(
        receiving_scope="yard-a",
        supplier_id="local-supplier",
        grade_id="grade-a",
        delivery_mode="truck",
        weight_band="band-a",
        method_id="recorded-v1",
        moisture_basis="wet",
    )
    dataset = dict(dataset_revision="published-plant-r1", dataset_sha256="a" * 64, stratum=stratum)
    rows = tuple(
        SupplierSourceRow(
            **dataset,
            scope=receiving,
            record_id=f"row-{i}",
            source_event_id=f"event-{i}",
            observed_at=START,
            lot_id="lot-a",
            soil=RecordedComponent(token=triple[0], unit="kg"),
            water=RecordedComponent(token=triple[1], unit="kg"),
            other=RecordedComponent(token=triple[2], unit="kg"),
            zero_meaning="coded" if i == 0 else "measured",
        )
        for i, triple in enumerate(values)
    )
    inventory = SourceRowInventory(
        **dataset,
        scope=receiving,
        period_start=START,
        period_end=END,
        released_at=END,
        inventory_authority_ref="receiving QA released keys",
        expected_row_ids={row.record_id for row in rows} | set(expected_extra),
    )
    return inventory, rows


def supplier(metric, inventory, rows):
    return compute_iron_supplier_metric(
        ctx=context(metric, inventory), inventory=inventory, rows=rows
    )


@pytest.mark.parametrize(
    ("metric", "numerator", "denominator", "value"),
    [
        ("S03.FINITE", 4, 8, 50),
        ("S03.ZERO", 2, 4, 50),
    ],
)
def test_supplier_coverage(metric, numerator, denominator, value):
    inv, rows = supplier_fixture(
        [
            (0, 0, 0),
            (0, 0, 0),
            (1, 1, 1),
            (2, 0, 0),
            (None, 0, 0),
            ("NaN", 0, 0),
            ("not-a-number", 0, 0),
        ],
        expected_extra=("absent",),
    )
    result = supplier(metric, inv, (*rows, rows[0]))
    assert (result.numerator, result.denominator, result.value) == (numerator, denominator, value)
    assert result.availability == ResultAvailability.PARTIAL
    assert result.coverage.observed_count == 4
    assert result.coverage.absent_expected_count == 1
    assert result.coverage.missing_count == 1
    assert result.coverage.rejected_count == 2
    assert result.coverage.duplicate_ignored_count == 1
    assert result.coverage.measured_zero_count == 1
    assert "ROWS_WITH_NONFINITE_COMPONENTS:1" in result.reason_codes
    assert "ROWS_WITH_INVALID_COMPONENTS:1" in result.reason_codes
    assert result.scientific_qualification == ScientificQualification.NON_DECISION_PROXY


def test_distinct_finite_and_zero_denominators():
    inv, rows = supplier_fixture([(0, 0, 0), (9, 0, 0), (None, 0, 0)])
    assert supplier("S03.FINITE", inv, rows).denominator == 3
    assert supplier("S03.ZERO", inv, rows).value == 50
    assert supplier("S03.ZERO", inv, rows).denominator == 2


@pytest.mark.parametrize("metric", ["S03.FINITE", "S03.ZERO", "S04.MEDIAN", "S04.MAD"])
def test_empty_supplier_population(metric):
    inventory, rows = supplier_fixture([])
    result = supplier(metric, inventory, rows)
    assert result.value is None
    assert result.availability == ResultAvailability.UNDEFINED


@pytest.mark.parametrize(
    ("metric", "values", "expected"),
    [
        ("S04.MEDIAN", [0, 2, 5, 100], "3.5"),
        ("S04.MAD", [0, 2, 5, 100], "2.5"),
        ("S04.MEDIAN", [0, 2, 30], "2"),
        ("S04.MAD", [0, 2, 30], "2"),
    ],
)
def test_supplier_median_mad_context_invariance(metric, values, expected):
    inv, rows = supplier_fixture([(value, 0, 0) for value in values])
    first = supplier(metric, inv, rows)
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.rounding = ROUND_DOWN
        second = supplier(metric, inv, tuple(reversed(rows)))
    assert first.value == Decimal(expected)
    assert second.content_sha256 == first.content_sha256
    assert revalidate_result_envelope(first, require_internal_engine_provenance=True) == first


@pytest.mark.parametrize(
    "violation",
    [
        "factory",
        "supplier",
        "method",
        "row_id",
        "dataset",
        "source_event",
        "duplicate_payload",
        "unit",
        "cutoff",
    ],
)
def test_supplier_cohort_boundary(violation):
    inv, (one, two) = supplier_fixture([(0, 0, 0), (1, 0, 0)])
    updates = {
        "factory": {"scope": two.scope.model_copy(update={"factory_id": OTHER_FACTORY})},
        "supplier": {"stratum": two.stratum.model_copy(update={"supplier_id": "other"})},
        "method": {"stratum": two.stratum.model_copy(update={"method_id": "other"})},
        "row_id": {"record_id": "not-pinned"},
        "dataset": {"dataset_revision": "foreign-r2"},
        "source_event": {"source_event_id": one.source_event_id},
        "duplicate_payload": {"record_id": one.record_id, "source_event_id": one.source_event_id},
        "unit": {"soil": RecordedComponent(token=1, unit="L")},
        "cutoff": {"observed_at": END + DAY},
    }
    with pytest.raises(ValueError):
        supplier("S04.MEDIAN", inv, (one, two.model_copy(update=updates[violation])))


def test_supplier_uses_three_components_and_mass_units():
    inv, (one, two) = supplier_fixture([(6, 7, 8), (1, 2, 3)])
    revised = two.model_copy(update={"water": RecordedComponent(token="0.002", unit="t")})
    assert supplier("S04.MEDIAN", inv, (one, revised)).value == Decimal("13.5")


def inventory_fixture(financial):
    sc = scope(SectorId.IRON_MANUFACTURING, "scrap_yard_reception", "inventory_period")
    boundary = InventoryBoundary(material_id="scrap-grade-a", owned_stock_scope="owned-yard")
    policy = (
        AccountingBasis(
            accounting_scope="approved-actual-ledger",
            valuation_policy_id="policy-A",
            method=ValuationMethod.FIFO,
            approval_ref="controller-signed-reference",
            status=FinancialAuthorityStatus.APPROVED,
            currency="CUR",
            effective_from=START,
            effective_until=END,
        )
        if financial
        else None
    )
    ledger = InventoryLedgerWindow(
        scope=sc,
        period_start=START,
        period_end=END,
        released_at=END,
        boundary=boundary,
        ledger_authority_ref="released inventory and issue inventory",
        expected_flow_ids={"flow"},
        accounting=policy,
    )
    mark = START + timedelta(hours=6)
    amounts = (
        tuple(
            InventoryAmount(money=CurrencyAmount(amount=x, currency="CUR"), accounting=policy)
            for x in (1000, 3000, 5000)
        )
        if financial
        else (
            InventoryAmount(mass=100, mass_unit="t"),
            InventoryAmount(mass=200000, mass_unit="kg"),
            InventoryAmount(mass=350, mass_unit="t"),
        )
    )
    exposures = tuple(
        OwnedStockExposure(
            scope=sc,
            observed_at=begin,
            snapshot_at=begin,
            exposure_end=end,
            boundary=boundary,
            record_id=f"stock-{i}",
            source_event_id=f"snapshot-{i}",
            amount=amount,
        )
        for i, (begin, end, amount) in enumerate(
            ((START, mark, amounts[0]), (mark, END, amounts[1]))
        )
    )
    flows = (
        RecognizedInventoryFlow(
            scope=sc,
            observed_at=mark,
            record_id="flow",
            source_event_id="ledger-entry",
            boundary=boundary,
            kind="recognized_cogs" if financial else "physical_issue",
            recognized=True,
            recognition_ref="released movement",
            amount=amounts[2],
        ),
    )
    return ledger, exposures, flows


def turnover(ledger, stock, flows, metric=None):
    metric = metric or ("S07.VALUE" if ledger.accounting else "S07.MASS")
    return compute_iron_inventory_turnover(
        ctx=context(metric, ledger), ledger=ledger, exposures=stock, flows=flows
    )


@pytest.mark.parametrize(
    ("financial", "average", "issued"), [(False, 175, 350), (True, 2500, 5000)]
)
def test_time_weighted_turnover_reference(financial, average, issued):
    ledger, stock, flows = inventory_fixture(financial)
    result = turnover(ledger, stock, flows)
    assert (result.value, result.numerator, result.denominator, result.unit) == (
        2,
        issued,
        average,
        "turns/period",
    )
    assert result.financial_authority == (
        FinancialAuthorityStatus.APPROVED if financial else FinancialAuthorityStatus.NOT_APPLICABLE
    )
    with localcontext() as decimal_ctx:
        decimal_ctx.prec = 1
        assert (
            turnover(ledger, tuple(reversed(stock)), flows).content_sha256 == result.content_sha256
        )


@pytest.mark.parametrize("omit", ["opening", "closing", "flow", "gap"])
def test_incomplete_stock_or_flow_is_unavailable(omit):
    ledger, stock, flows = inventory_fixture(False)
    match omit:
        case "opening":
            stock = stock[1:]
        case "closing":
            stock = stock[:1]
        case "flow":
            flows = ()
        case "gap":
            stock = (
                stock[0].model_copy(update={"exposure_end": START + timedelta(hours=5)}),
                stock[1],
            )
    result = turnover(ledger, stock, flows)
    assert result.availability == ResultAvailability.UNAVAILABLE
    assert result.value is None


@pytest.mark.parametrize(
    "violation", ["overlap", "nonpositive", "future_snapshot", "unit", "material"]
)
def test_reject_invalid_inventory_exposure(violation):
    ledger, (first, second), flows = inventory_fixture(False)
    updates = {
        "overlap": {"exposure_end": first.exposure_end + timedelta(minutes=1)},
        "nonpositive": {"exposure_end": first.observed_at},
        "future_snapshot": {"snapshot_at": first.observed_at + timedelta(seconds=1)},
        "unit": {"amount": InventoryAmount(mass=100, mass_unit="L")},
        "material": {
            "boundary": InventoryBoundary(material_id="different", owned_stock_scope="owned-yard")
        },
    }
    with pytest.raises(ValueError):
        turnover(ledger, (first.model_copy(update=updates[violation]), second), flows)


def test_zero_stock_and_complete_zero_issues_are_distinct():
    ledger, stock, flows = inventory_fixture(False)
    zero = InventoryAmount(mass=0, mass_unit="t")
    zero_stock = tuple(item.model_copy(update={"amount": zero}) for item in stock)
    actual_zero = turnover(ledger, zero_stock, flows)
    assert actual_zero.availability == ResultAvailability.UNDEFINED
    assert actual_zero.denominator == 0
    no_flow_population = ledger.model_copy(update={"expected_flow_ids": frozenset()})
    assert turnover(no_flow_population, stock, ()).value == 0


def test_inventory_rejects_repeated_physical_movement_but_counts_exact_replay_once():
    ledger, stock, (flow,) = inventory_fixture(False)
    assert turnover(ledger, stock, (flow, flow)).value == 2
    repeated_event = flow.model_copy(update={"record_id": "second-flow"})
    ledger = ledger.model_copy(update={"expected_flow_ids": {"flow", "second-flow"}})
    with pytest.raises(ValueError, match="DUPLICATE_PHYSICAL_SOURCE_EVENT"):
        turnover(ledger, stock, (flow, repeated_event))


@pytest.mark.parametrize(
    "violation", ["currency", "valuation_policy", "cogs", "purchase", "scenario", "effective"]
)
def test_reject_incompatible_financial_ledger(violation):
    ledger, stock, (flow,) = inventory_fixture(True)
    if violation == "effective":
        ledger = ledger.model_copy(
            update={
                "accounting": ledger.accounting.model_copy(
                    update={"effective_until": END - timedelta(hours=1)}
                )
            }
        )
    elif violation in {"currency", "valuation_policy"}:
        policy = ledger.accounting.model_copy(
            update={"currency": "USD"}
            if violation == "currency"
            else {"valuation_policy_id": "other"}
        )
        flow = flow.model_copy(
            update={
                "amount": InventoryAmount(
                    money=CurrencyAmount(amount=5000, currency=policy.currency),
                    accounting=policy,
                )
            }
        )
    else:
        update = {"recognized": False} if violation == "cogs" else {"kind": violation}
        flow = flow.model_copy(update=update)
    with pytest.raises(ValueError):
        turnover(ledger, stock, (flow,))


def food_fixture(process="dairy", *, changeover=False, count=3):
    sc = scope(SectorId.FOOD_BEVERAGE, process, "batch_or_interval")
    end = START + 2 * DAY
    equipment = "line-1" if changeover else "skid-1"
    rows = []
    for i in range(count):
        elapsed = (20, 30, 40)[i % 3]
        start = START + timedelta(hours=2 + i) + DAY * (i % 2)
        base = dict(
            scope=sc,
            equipment_id=equipment,
            record_id=f"cycle-{i}",
            source_event_id=f"mes-{i}",
            started_at=start,
            observed_at=start + timedelta(minutes=elapsed),
            status="completed",
            qualification=ScientificQualification.SYNTHETIC_REFERENCE,
            completion_authority_ref="synthetic qualified completion",
            timing_authority_ref="synthetic skid or line start/stop authority",
        )
        if changeover:
            rows.append(ChangeoverEvent(**base))
        else:
            rows.append(
                CIPCycle(
                    **base,
                    water=ConsumptionReading(
                        boundary="cip_fresh_intake",
                        reading_id=f"water-{i}",
                        instrument_approval_ref="fresh water meter ref",
                        value=100 + 50 * i,
                        unit="L",
                    ),
                    chemical=ConsumptionReading(
                        boundary="cip_dosing",
                        reading_id=f"dosing-{i}",
                        instrument_approval_ref="dosing meter ref",
                        value=2 + i,
                        unit="kg",
                    ),
                )
            )
    inv = CompletedEventInventory(
        scope=sc,
        period_start=START,
        period_end=end,
        released_at=end,
        equipment_ids={equipment},
        authority_ref="released skid or line cohort",
        event_kind="changeover" if changeover else "cip_cycle",
        expected_completed_ids={r.record_id for r in rows},
    )
    calendar = OperatingCalendar(
        scope=sc,
        period_start=START,
        period_end=end,
        released_at=end,
        calendar_ref="approved production calendar",
        facility_timezone="UTC",
        operating_dates={date(2025, 1, 1), date(2025, 1, 2)},
    )
    return inv, tuple(rows), calendar


def cip(metric, inv, rows, calendar=None):
    return compute_food_cip_metric(
        ctx=context(metric, inv), inventory=inv, cycles=rows, calendar=calendar
    )


@pytest.mark.parametrize(
    ("metric", "unit", "value"),
    [
        ("MET-CIP-00A", "count", "3"),
        ("MET-CIP-00B", "cycles/day", "1.5"),
        ("MET-CIP-01A", "L", "450"),
        ("MET-CIP-01C", "kg", "9"),
        ("MET-CIP-02A", "min/cycle", "30"),
    ],
)
@pytest.mark.parametrize("process", ["dairy", "beverage"])
def test_cip_research_and_independent_reference(metric, unit, value, process):
    inv, rows, calendar = food_fixture(process)
    incomplete = rows[0].model_copy(
        update={
            "record_id": "in-progress",
            "source_event_id": "in-progress-status",
            "status": "in_progress",
        }
    )
    calendar = calendar if metric == "MET-CIP-00B" else None
    distinct_rows = (*rows, incomplete, rows[1])
    result = cip(metric, inv, distinct_rows, calendar)
    assert (result.unit, result.value) == (unit, Decimal(value))
    assert result.coverage.observed_count == 3
    assert result.coverage.duplicate_ignored_count == 1
    with localcontext() as ctx:
        ctx.prec = 1
        assert (
            cip(metric, inv, tuple(reversed(distinct_rows)), calendar).content_sha256
            == result.content_sha256
        )


@pytest.mark.parametrize(
    ("metric", "field", "zero_remaining"),
    [
        ("MET-CIP-01A", "water", 1),
        ("MET-CIP-01C", "chemical", 1),
        ("MET-CIP-02A", "timing_authority_ref", 0),
    ],
)
def test_cip_missing_measurement_withholds_value(metric, field, zero_remaining):
    inv, (first, second, third), _ = food_fixture()
    if field in {"water", "chemical"}:
        reading = getattr(second, field)
        second = second.model_copy(update={field: reading.model_copy(update={"value": Decimal(0)})})
    missing = first.model_copy(update={field: None})
    result = cip(metric, inv, (missing, second, third))
    assert result.value is None and result.availability == ResultAvailability.UNAVAILABLE
    assert result.coverage.observed_count == 2 and result.coverage.missing_count == 1
    assert result.coverage.measured_zero_count == zero_remaining
    if field in {"water", "chemical"}:
        result_with_zero = cip(metric, inv, (first, second, third))
        assert result_with_zero.value == (300 if field == "water" else 6)
        assert result_with_zero.coverage.measured_zero_count == 1


@pytest.mark.parametrize(
    "status", ["in_progress", "cancelled", "failed", "unqualified", "predicted"]
)
def test_unqualified_or_unfinished_expected_completion_is_not_counted(status):
    inv, (one, two, three), _ = food_fixture()
    update = {
        "unqualified": {"qualification": ScientificQualification.UNCONFIRMED},
        "predicted": {"origin": ValueOrigin.PREDICTED},
    }.get(status, {"status": status})
    result = cip("MET-CIP-00A", inv, (one.model_copy(update=update), two, three))
    assert result.availability == ResultAvailability.UNAVAILABLE
    assert result.coverage.observed_count == 2


def test_operating_calendar_zero_missing_and_wrong_day():
    inv, rows, calendar = food_fixture()
    assert cip("MET-CIP-00B", inv, rows).availability == ResultAvailability.UNAVAILABLE
    empty = calendar.model_copy(update={"operating_dates": frozenset()})
    assert cip("MET-CIP-00B", inv, rows, empty).availability == ResultAvailability.UNDEFINED
    wrong = calendar.model_copy(update={"operating_dates": {date(2025, 1, 1)}})
    with pytest.raises(ValueError, match="OUTSIDE_APPROVED_OPERATING_DAYS"):
        cip("MET-CIP-00B", inv, rows, wrong)


@pytest.mark.parametrize("process", ["bakery", "dairy", "beverage"])
def test_changeover_uses_distinct_completed_line_events(process):
    inv, rows, _ = food_fixture(process, changeover=True)
    result = compute_food_changeover_duration(
        ctx=context("MET-CIP-02B", inv), inventory=inv, events=(*rows, rows[1])
    )
    assert (result.value, result.unit, result.numerator, result.denominator) == (
        30,
        "min/event",
        90,
        3,
    )
    assert result.coverage.duplicate_ignored_count == 1


def test_changeover_empty_incomplete_and_not_a_cip_cycle():
    inv, rows, _ = food_fixture("bakery", changeover=True)
    ctx = context("MET-CIP-02B", inv)
    result = compute_food_changeover_duration(ctx=ctx, inventory=inv, events=rows[1:])
    assert result.availability == ResultAvailability.UNAVAILABLE
    _, cip_rows, _ = food_fixture()
    with pytest.raises(ValueError, match="INVALID_MODEL_TYPE"):
        compute_food_changeover_duration(ctx=ctx, inventory=inv, events=cip_rows)
    inv, _, _ = food_fixture("bakery", changeover=True, count=0)
    result = compute_food_changeover_duration(
        ctx=context("MET-CIP-02B", inv), inventory=inv, events=()
    )
    assert result.availability == ResultAvailability.UNDEFINED


@pytest.mark.parametrize(
    "violation",
    [
        "conflicting_record",
        "duplicate_source_event",
        "foreign_factory",
        "equipment",
        "after_period",
        "before_release",
        "wrong_unit",
        "wrong_reading_boundary",
        "duplicate_reading",
        "negative_copy",
    ],
)
def test_cip_admission_and_measurement_guards(violation):
    inv, (one, two, three), _ = food_fixture()
    wrong_reading = {
        "wrong_unit": {"unit": "kg"},
        "wrong_reading_boundary": {"boundary": "cip_dosing"},
        "duplicate_reading": {"reading_id": one.water.reading_id},
        "negative_copy": {"value": Decimal(-1)},
    }
    updates = {
        "conflicting_record": {"record_id": one.record_id},
        "duplicate_source_event": {"source_event_id": one.source_event_id},
        "foreign_factory": {"scope": two.scope.model_copy(update={"factory_id": OTHER_FACTORY})},
        "equipment": {"equipment_id": "foreign-skid"},
        "after_period": {"observed_at": inv.period_end},
    }
    with pytest.raises(ValueError):
        if violation == "before_release":
            compute_food_cip_metric(
                ctx=context("MET-CIP-01A", inv, as_of=inv.period_end - timedelta(seconds=1)),
                inventory=inv,
                cycles=(one, two, three),
            )
        else:
            update = (
                {"water": two.water.model_copy(update=wrong_reading[violation])}
                if violation in wrong_reading
                else updates[violation]
            )
            cip("MET-CIP-01A", inv, (one, two.model_copy(update=update), three))


def test_cip_unavailable_in_bakery():
    inv, rows, _ = food_fixture("bakery")
    with pytest.raises(ValueError, match="METRIC_PROCESS_NOT_APPLICABLE"):
        cip("MET-CIP-00A", inv, rows)


def test_distinct_changeover_durations_are_not_cip_durations():
    inv, (first, second, third), _ = food_fixture("bakery", changeover=True)
    first = first.model_copy(update={"started_at": first.observed_at - timedelta(minutes=10)})
    second = second.model_copy(update={"started_at": second.observed_at - timedelta(minutes=14)})
    third = third.model_copy(update={"started_at": third.observed_at - timedelta(minutes=15)})
    result = compute_food_changeover_duration(
        ctx=context("MET-CIP-02B", inv), inventory=inv, events=(first, second, third)
    )
    assert (result.numerator, result.denominator, result.value) == (39, 3, 13)


def test_short_cip_durations_remain_positive_at_envelope_precision():
    inv, (event,), _ = food_fixture(count=1)
    short = event.model_copy(update={"started_at": event.observed_at - timedelta(milliseconds=1)})
    result = cip("MET-CIP-02A", inv, (short,))
    assert (result.numerator, result.value) == (
        Decimal("1.6666666666666666666666666666667e-5"),
    ) * 2
    assert result.coverage.measured_zero_count == 0


def test_small_positive_turnover_is_not_lost_at_envelope_precision():
    ledger, stock, (flow,) = inventory_fixture(False)
    tiny = InventoryAmount(mass=Decimal("0.0001"), mass_unit="t")
    result = turnover(ledger, stock, (flow.model_copy(update={"amount": tiny}),))
    assert result.value == Decimal("5.71428571428571428571428571429e-7")
    assert result.numerator == Decimal("0.0001")

"""Textile Manufacturing process extensions: Weaving and Knitting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..contracts import (
    AnalyticsResultEnvelope,
    CoverageSupport,
    FinancialAuthorityStatus,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
    ensure_valid_model,
    issue_authoritative_result,
)
from ..kpi_engine import KPICalculationContext, ObservationPair, compute_ratio_kpi
from ..numeric import isolated_financial_context, parse_financial_decimal
from ..units import AnalyticsUnitAuthority, FabricConversionSpec
from ..utility_allocation import (
    SharedUtilityAllocationRequest,
    SharedUtilityAllocationResult,
    allocate_shared_utility,
)
from ..waste_ledger import WasteDispositionLedger, WasteLedgerSummary, WastePostingEvent
from .applicability import (
    assert_metric_applicable,
    assert_process_belongs_to_sector,
    ensure_same_factory_scope,
)


class TextileProcessRunRecord(BaseModel):
    """Single textile Weaving or Knitting run requiring confirmed FabricConversionSpec."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str = Field(min_length=1)
    factory_id: UUID
    process: str
    expected_fabric_state: str
    fabric_spec: FabricConversionSpec
    good_output_quantity: Decimal
    good_output_unit: str
    material_issued_mass: Decimal
    material_issued_unit: str = "kg"
    setup_or_warp_weft_loss_quantity: Decimal = Decimal(0)
    setup_loss_unit: str = "kg"
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator(
        "good_output_quantity",
        "material_issued_mass",
        "setup_or_warp_weft_loss_quantity",
        mode="before",
    )
    @classmethod
    def _val_dec(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_textile_run(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.TEXTILE, process=self.process)
        if self.fabric_spec.fabric_state.lower() != self.expected_fabric_state.lower():
            raise ValueError(
                f"FABRIC_STATE_POOLING_FORBIDDEN:{self.fabric_spec.fabric_state}!="
                f"{self.expected_fabric_state}"
            )
        return self


@dataclass(frozen=True, kw_only=True)
class TextileProcessAnalyticsBundle:
    """Typed textile weaving/knitting analytics (cash vs combined valuation & ML gate)."""

    material_yield_w03: AnalyticsResultEnvelope
    setup_or_remnant_loss_rate: AnalyticsResultEnvelope
    textile_energy_ml_status: AnalyticsResultEnvelope
    waste_valuation: WasteLedgerSummary | None = None
    compressed_air_allocation: SharedUtilityAllocationResult | None = None


def evaluate_textile_energy_ml_status(
    *,
    factory_id: UUID,
    process: str,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
) -> AnalyticsResultEnvelope:
    """Enforce verified Textile Energy ML COLLECTION-ONLY governance (zero predictive authority)."""

    assert_process_belongs_to_sector(sector=SectorId.TEXTILE, process=process)
    return issue_authoritative_result(
        factory_id=factory_id,
        sector=SectorId.TEXTILE,
        process=process,
        measurement_grain="period",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        metric_id="TX.ENERGY.ML_GATE",
        metric_version="1.0",
        quantity_kind=QuantityKind.SPECIFIC_ELECTRICAL_ENERGY,
        unit="kWh/kg",
        currency=None,
        value_origin=ValueOrigin.MEASURED,
        availability=ResultAvailability.COLLECTION_ONLY,
        scientific_qualification=ScientificQualification.COLLECTION_ONLY,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=None,
        coverage=CoverageSupport(expected_count=0, observed_count=0),
        source_provenance=("shared_ml_frozen_wp12_contract",),
        calculation_policy="textile_energy_ml_collection_only_gate",
        reason_codes=("TEXTILE_ENERGY_ML_COLLECTION_ONLY_NO_PREDICTIVE_AUTHORITY",),
    )


def evaluate_textile_diagnostic_proxy(
    *,
    factory_id: UUID,
    process: str,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    metric_id: str,
    raw_value: Decimal,
    unit: str,
    source_provenance: tuple[str, ...],
) -> AnalyticsResultEnvelope:
    """Issue PROXY-W01..03 (weaving) or PROXY-K01..02 (knitting) strictly as non-decision proxy."""

    spec = assert_metric_applicable(metric_id=metric_id, sector=SectorId.TEXTILE, process=process)
    if not spec.proxy_only:
        raise ValueError(f"METRIC_IS_NOT_DIAGNOSTIC_PROXY:{metric_id}")
    clean_val = parse_financial_decimal(raw_value, allow_negative=False)
    return issue_authoritative_result(
        factory_id=factory_id,
        sector=SectorId.TEXTILE,
        process=process,
        measurement_grain=spec.required_grain,
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        metric_id=metric_id,
        metric_version="1.0",
        quantity_kind=(
            QuantityKind.DIMENSIONLESS_RATIO
            if unit == "%"
            else QuantityKind.MASS
            if unit == "kg"
            else QuantityKind.COUNT
        ),
        unit=unit,
        currency=None,
        value_origin=ValueOrigin.DESCRIPTIVE_PROXY,
        availability=ResultAvailability.AVAILABLE,
        scientific_qualification=ScientificQualification.NON_DECISION_PROXY,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=clean_val,
        coverage=CoverageSupport(expected_count=1, observed_count=1),
        source_provenance=source_provenance,
        calculation_policy="non_decision_diagnostic_proxy_only",
        reason_codes=("NON_DECISION_DIAGNOSTIC_PROXY_ONLY",),
    )


def evaluate_textile_process(
    *,
    factory_id: UUID,
    process: str,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    runs: tuple[TextileProcessRunRecord, ...] | list[TextileProcessRunRecord],
    waste_postings: tuple[WastePostingEvent, ...] | list[WastePostingEvent] = (),
    compressed_air_request: SharedUtilityAllocationRequest | None = None,
    expected_runs: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> TextileProcessAnalyticsBundle:
    """Evaluate Weaving or Knitting KPIs reusing core unit, waste ledger & utility allocation."""

    auth = unit_authority or AnalyticsUnitAuthority()
    assert_process_belongs_to_sector(sector=SectorId.TEXTILE, process=process)
    valid_runs = [ensure_valid_model(r, TextileProcessRunRecord) for r in runs]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(r.factory_id for r in valid_runs)
    )
    for r in valid_runs:
        if r.process != process:
            raise ValueError(f"MIXED_TEXTILE_PROCESS_RECORDS:{r.process}!={process}")

    # Enforce uniform grey vs finished fabric state across the pooled evaluation cohort.
    states = {r.fabric_spec.fabric_state.lower() for r in valid_runs}
    if len(states) > 1:
        raise ValueError(f"GREY_AND_FINISHED_FABRIC_POOLING_FORBIDDEN:{sorted(states)}")

    yield_obs: list[ObservationPair] = []
    setup_obs: list[ObservationPair] = []
    for r in valid_runs:
        good_kg = auth.convert(
            r.good_output_quantity,
            source_unit=r.good_output_unit,
            target_unit="kg",
            fabric_spec=r.fabric_spec,
        ).converted_value
        issued_kg = auth.convert(
            r.material_issued_mass,
            source_unit=r.material_issued_unit,
            target_unit="kg",
        ).converted_value
        loss_kg = auth.convert(
            r.setup_or_warp_weft_loss_quantity,
            source_unit=r.setup_loss_unit,
            target_unit="kg",
            fabric_spec=r.fabric_spec,
        ).converted_value
        base_kw = dict(
            factory_id=r.factory_id,
            sector=SectorId.TEXTILE,
            process=process,
            measurement_grain="shift_run",
            population_id=population_id,
            origin=r.origin,
            qualification=r.qualification,
        )
        yield_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-W03",
                source_event_id=f"{r.source_event_id}-W03",
                numerator=good_kg,
                numerator_unit="kg",
                denominator=issued_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )
        setup_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-LOSS",
                source_event_id=f"{r.source_event_id}-LOSS",
                numerator=loss_kg,
                numerator_unit="kg",
                denominator=issued_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )

    common_ctx = dict(
        factory_id=factory_id,
        sector=SectorId.TEXTILE,
        process=process,
        measurement_grain="shift_run",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_runs if expected_runs is not None else len(valid_runs),
    )

    waste_summary: WasteLedgerSummary | None = None
    if waste_postings:
        assert_metric_applicable(metric_id="KPI-W11.TX", sector=SectorId.TEXTILE, process=process)
        currencies = {ev.currency for ev in waste_postings}
        if len(currencies) > 1:
            raise ValueError(f"MIXED_CURRENCIES_IN_TEXTILE_WASTE:{sorted(currencies)}")
        fabric_map = {f"GRP-{r.run_id}": r.fabric_spec for r in valid_runs}
        ledger = WasteDispositionLedger(
            factory_id=factory_id,
            currency=next(iter(currencies)),
            unit_authority=auth,
        )
        for ev in waste_postings:
            if ev.process != process:
                raise ValueError(f"TEXTILE_WASTE_POSTING_PROCESS_MISMATCH:{ev.process}!={process}")
            ledger.admit(ev)
        waste_summary = ledger.summarize(fabric_by_group=fabric_map)

    air_res: SharedUtilityAllocationResult | None = None
    if compressed_air_request is not None:
        assert_metric_applicable(metric_id="KPI-E08.TX", sector=SectorId.TEXTILE, process=process)
        if compressed_air_request.factory_id != factory_id:
            raise ValueError("CROSS_FACTORY_CONTAMINATION_FORBIDDEN:compressed_air")
        air_res = allocate_shared_utility(request=compressed_air_request, unit_authority=auth)

    with isolated_financial_context():
        _ = Decimal(0)

    return TextileProcessAnalyticsBundle(
        material_yield_w03=compute_ratio_kpi(
            ctx=KPICalculationContext(metric_id="KPI-W03", **common_ctx),
            observations=yield_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        setup_or_remnant_loss_rate=compute_ratio_kpi(
            ctx=KPICalculationContext(metric_id="KPI-W01.SETUP", **common_ctx),
            observations=setup_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        waste_valuation=waste_summary,
        compressed_air_allocation=air_res,
        textile_energy_ml_status=evaluate_textile_energy_ml_status(
            factory_id=factory_id,
            process=process,
            population_id=population_id,
            period_start=period_start,
            period_end=period_end,
            as_of=as_of,
        ),
    )

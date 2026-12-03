"""Iron Manufacturing process extensions: EAF Meltshop, Rebar Hot Rolling, Scrap Yard."""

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
from ..financial import CurrencyAmount
from ..kpi_engine import (
    KPICalculationContext,
    ObservationPair,
    _build_coverage,
    _resolve_cohort_origin_and_qualification,
    aggregate_physical_sum,
    compute_ratio_kpi,
    compute_specific_energy_consumption,
)
from ..numeric import (
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    quantize_currency_amount,
)
from ..units import AnalyticsUnitAuthority
from .applicability import (
    assert_metric_applicable,
    assert_process_belongs_to_sector,
    ensure_same_factory_scope,
)

_SLAG_MASS_TOLERANCE_KG = Decimal("0.01")


def _iron_ctx(
    *,
    factory_id: UUID,
    process: str,
    grain: str,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    metric_id: str,
    expected_count: int | None = None,
) -> KPICalculationContext:
    return KPICalculationContext(
        factory_id=factory_id,
        sector=SectorId.IRON_MANUFACTURING,
        process=process,
        measurement_grain=grain,
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        metric_id=metric_id,
        expected_count=expected_count,
    )


def _cost_per_actual_tonne(
    *,
    ctx: KPICalculationContext,
    pairs: list[tuple[ObservationPair, CurrencyAmount | None, FinancialAuthorityStatus]],
    unit_authority: AnalyticsUnitAuthority,
) -> AnalyticsResultEnvelope | None:
    """Issue a paired cost and physically qualified output ratio for a validated cohort."""

    costs = [(cost, approval) for _, cost, approval in pairs if cost is not None]
    if not costs:
        return None
    currencies = {cost.currency for cost, _ in costs}
    if len(currencies) != 1:
        raise ValueError(f"MIXED_CURRENCIES_IN_{ctx.metric_id}:{sorted(currencies)}")
    currency = next(iter(currencies))
    approved = all(approval == FinancialAuthorityStatus.APPROVED for _, approval in costs)
    eligible = [
        (obs, cost)
        for obs, cost, approval in pairs
        if cost is not None
        and approval == FinancialAuthorityStatus.APPROVED
        and obs.qualification == ScientificQualification.QUALIFIED
        and obs.origin in {ValueOrigin.MEASURED, ValueOrigin.ALLOCATED}
        and obs.numerator is not None
    ]
    origin, qualification = _resolve_cohort_origin_and_qualification(
        [obs for obs, _ in eligible] or [obs for obs, _, _ in pairs]
    )
    output = [
        unit_authority.convert(
            obs.numerator, source_unit=obs.numerator_unit, target_unit="t"
        ).converted_value
        for obs, _ in eligible
    ]
    coverage = _build_coverage(
        expected_count=ctx.expected_count,
        observed_count=len(eligible),
        missing_count=len(pairs) - len(eligible),
        submitted_count=len(pairs),
        duplicate_ignored_count=0,
        measured_zero_count=sum(x.is_zero() for x in output),
        is_provisional_open_period=False,
    )
    value = numerator = denominator = None
    availability = ResultAvailability.UNAVAILABLE
    if ctx.as_of < ctx.period_end:
        reason = "PERIOD_NOT_CLOSED_AS_OF_CUTOFF"
    elif not approved:
        reason = "UNAPPROVED_FINANCIAL_AUTHORITY"
    elif not eligible:
        reason = "NO_QUALIFIED_PAIRED_COST_OUTPUT"
    else:
        with isolated_financial_context():
            numerator = sum((cost.amount for _, cost in eligible), Decimal(0))
            denominator = sum(output, Decimal(0))
            if denominator.is_zero():
                availability, reason = (
                    ResultAvailability.UNDEFINED,
                    "ZERO_QUALIFIED_OUTPUT_DENOMINATOR",
                )
            else:
                value = quantize_currency_amount(numerator / denominator, currency)
                if coverage.total_missing_support_count:
                    availability, reason = ResultAvailability.PARTIAL, "PARTIAL_PAIRED_COST_OUTPUT"
                else:
                    availability, reason = ResultAvailability.AVAILABLE, "OK"
    return issue_authoritative_result(
        factory_id=ctx.factory_id,
        sector=ctx.sector,
        process=ctx.process,
        measurement_grain=ctx.measurement_grain,
        population_id=ctx.population_id,
        period_start=ctx.period_start,
        period_end=ctx.period_end,
        as_of=ctx.as_of,
        metric_id=ctx.metric_id,
        metric_version=ctx.metric_version,
        quantity_kind=QuantityKind.CURRENCY_PER_UNIT,
        unit=f"{currency}/t",
        currency=currency,
        value_origin=origin,
        availability=availability,
        scientific_qualification=qualification,
        financial_authority=FinancialAuthorityStatus.APPROVED
        if approved
        else FinancialAuthorityStatus.UNAPPROVED,
        value=value,
        numerator=numerator,
        denominator=denominator,
        coverage=coverage,
        source_provenance=tuple(obs.source_event_id or obs.record_id for obs, _, _ in pairs),
        calculation_policy="paired_approved_cost_per_qualified_actual_tonne",
        reason_codes=(reason,),
    )


class EAFHeatRecord(BaseModel):
    """Single closed or provisional EAF meltshop heat record (chemical Fe assay gated)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    heat_id: str = Field(min_length=1)
    factory_id: UUID
    process: str = "eaf_meltshop"
    charged_metallic_mass: Decimal
    tapped_steel_mass: Decimal
    slag_mass: Decimal = Decimal(0)
    mass_unit: str = "kg"
    charged_fe_mass: Decimal | None = None
    tapped_fe_mass: Decimal | None = None
    slag_recoverable_fe_credit_mass: Decimal = Decimal(0)
    composition_confirmed: bool = False
    electrical_energy_kwh: Decimal | None = None
    heat_total_cost: CurrencyAmount | None = None
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.UNAPPROVED
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator(
        "charged_metallic_mass",
        "tapped_steel_mass",
        "slag_mass",
        "slag_recoverable_fe_credit_mass",
        mode="before",
    )
    @classmethod
    def _val_req_nonneg(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("charged_fe_mass", "tapped_fe_mass", "electrical_energy_kwh", mode="before")
    @classmethod
    def _val_opt_nonneg(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_heat(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.IRON_MANUFACTURING, process=self.process)
        if self.process != "eaf_meltshop":
            raise ValueError(f"EAF_RECORD_REQUIRES_EAF_PROCESS:{self.process}")
        if self.charged_fe_mass is not None and (
            exact_decimal_compare(self.charged_fe_mass, self.charged_metallic_mass) > 0
        ):
            raise ValueError("CHARGED_FE_MASS_CANNOT_EXCEED_CHARGED_METALLIC_MASS")
        if self.tapped_fe_mass is not None and (
            exact_decimal_compare(self.tapped_fe_mass, self.tapped_steel_mass) > 0
        ):
            raise ValueError("TAPPED_FE_MASS_CANNOT_EXCEED_TAPPED_STEEL_MASS")
        if self.heat_total_cost is not None:
            ensure_valid_model(self.heat_total_cost, CurrencyAmount)
        return self


@dataclass(frozen=True, kw_only=True)
class EAFMeltshopBundle:
    """Typed EAF meltshop analytics bundle enforcing elemental Fe separation from gross yield."""

    fe_yield_w03: AnalyticsResultEnvelope
    gross_metallic_yield_pct: AnalyticsResultEnvelope
    tap_sec_e02: AnalyticsResultEnvelope
    tap_cost_per_tonne: AnalyticsResultEnvelope | None = None


def evaluate_eaf_meltshop(
    *,
    factory_id: UUID,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    heats: tuple[EAFHeatRecord, ...] | list[EAFHeatRecord],
    expected_heats: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> EAFMeltshopBundle:
    """Evaluate EAF W03 elemental Fe yield, gross yield, E02.TAP SEC & tap cost/t."""

    auth = unit_authority or AnalyticsUnitAuthority()
    valid_heats = [ensure_valid_model(h, EAFHeatRecord) for h in heats]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(h.factory_id for h in valid_heats)
    )
    assert_metric_applicable(
        metric_id="W03", sector=SectorId.IRON_MANUFACTURING, process="eaf_meltshop"
    )
    assert_metric_applicable(
        metric_id="E02.TAP", sector=SectorId.IRON_MANUFACTURING, process="eaf_meltshop"
    )

    fe_obs: list[ObservationPair] = []
    gross_obs: list[ObservationPair] = []
    sec_obs: list[ObservationPair] = []
    missing_fe_ids: list[str] = []

    for h in valid_heats:
        gross_obs.append(
            ObservationPair(
                record_id=f"{h.heat_id}-GROSS",
                source_event_id=f"{h.source_event_id}-GROSS",
                factory_id=h.factory_id,
                sector=SectorId.IRON_MANUFACTURING,
                process="eaf_meltshop",
                measurement_grain="heat",
                population_id=population_id,
                numerator=h.tapped_steel_mass,
                numerator_unit=h.mass_unit,
                denominator=h.charged_metallic_mass,
                denominator_unit=h.mass_unit,
                origin=h.origin,
                qualification=h.qualification,
            )
        )
        # Never infer elemental Fe yield from gross mass or slag assumptions!
        if (
            h.composition_confirmed
            and h.charged_fe_mass is not None
            and h.tapped_fe_mass is not None
        ):
            with isolated_financial_context():
                recovered_fe = h.tapped_fe_mass + h.slag_recoverable_fe_credit_mass
            fe_obs.append(
                ObservationPair(
                    record_id=f"{h.heat_id}-FE",
                    source_event_id=f"{h.source_event_id}-FE",
                    factory_id=h.factory_id,
                    sector=SectorId.IRON_MANUFACTURING,
                    process="eaf_meltshop",
                    measurement_grain="heat",
                    population_id=population_id,
                    numerator=recovered_fe,
                    numerator_unit=h.mass_unit,
                    denominator=h.charged_fe_mass,
                    denominator_unit=h.mass_unit,
                    origin=h.origin,
                    qualification=h.qualification,
                )
            )
        else:
            missing_fe_ids.append(h.heat_id)

        sec_obs.append(
            ObservationPair(
                record_id=f"{h.heat_id}-SEC",
                source_event_id=f"{h.source_event_id}-SEC",
                factory_id=h.factory_id,
                sector=SectorId.IRON_MANUFACTURING,
                process="eaf_meltshop",
                measurement_grain="heat",
                population_id=population_id,
                numerator=h.electrical_energy_kwh,
                numerator_unit="kWh",
                denominator=h.tapped_steel_mass,
                denominator_unit=h.mass_unit,
                origin=h.origin,
                qualification=h.qualification,
            )
        )
    common_ctx = dict(
        factory_id=factory_id,
        process="eaf_meltshop",
        grain="heat",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_heats if expected_heats is not None else len(valid_heats),
    )

    if missing_fe_ids or not fe_obs:
        fe_res = issue_authoritative_result(
            factory_id=factory_id,
            sector=SectorId.IRON_MANUFACTURING,
            process="eaf_meltshop",
            measurement_grain="heat",
            population_id=population_id,
            period_start=period_start,
            period_end=period_end,
            as_of=as_of,
            metric_id="W03",
            metric_version="1.0",
            quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            unit="%",
            currency=None,
            value_origin=ValueOrigin.MEASURED,
            availability=ResultAvailability.UNAVAILABLE,
            scientific_qualification=ScientificQualification.UNCONFIRMED,
            financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
            value=None,
            coverage=CoverageSupport(
                expected_count=common_ctx["expected_count"], observed_count=len(fe_obs)
            ),
            source_provenance=tuple(h.heat_id for h in valid_heats) or ("empty_heats",),
            calculation_policy="elemental_fe_assay_strict_gate",
            reason_codes=("MISSING_ELEMENTAL_FE_ASSAY_OR_UNCONFIRMED_COMPOSITION",),
        )
    else:
        fe_res = compute_ratio_kpi(
            ctx=_iron_ctx(**common_ctx, metric_id="W03"),
            observations=fe_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        )

    gross_res = compute_ratio_kpi(
        ctx=_iron_ctx(**common_ctx, metric_id="EAF.GROSS_YIELD"),
        observations=gross_obs,
        canonical_numerator_unit="kg",
        canonical_denominator_unit="kg",
        output_unit="%",
        output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
        percentage=True,
        unit_authority=auth,
    )
    sec_res = compute_specific_energy_consumption(
        ctx=_iron_ctx(**common_ctx, metric_id="E02.TAP"),
        observations=sec_obs,
        canonical_energy_unit="kWh",
        canonical_output_unit="t",
        unit_authority=auth,
    )

    tap_cost_env = _cost_per_actual_tonne(
        ctx=_iron_ctx(**common_ctx, metric_id="EAF.COST_PER_TAP_TONNE"),
        pairs=[
            (obs, heat.heat_total_cost, heat.financial_authority)
            for obs, heat in zip(gross_obs, valid_heats, strict=True)
        ],
        unit_authority=auth,
    )

    return EAFMeltshopBundle(
        fe_yield_w03=fe_res,
        gross_metallic_yield_pct=gross_res,
        tap_sec_e02=sec_res,
        tap_cost_per_tonne=tap_cost_env,
    )


class RebarRollingLotRecord(BaseModel):
    """Rebar hot-rolling lot keeping saleable, crop, cobble & mill scale strictly separate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    lot_id: str = Field(min_length=1)
    factory_id: UUID
    process: str = "rebar_hot_rolling"
    billet_input_mass: Decimal
    saleable_rebar_mass: Decimal
    crop_loss_mass: Decimal = Decimal(0)
    cobble_loss_mass: Decimal = Decimal(0)
    mill_oxide_scale_mass: Decimal = Decimal(0)
    mass_unit: str = "kg"
    electrical_energy_kwh: Decimal | None = None
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator(
        "billet_input_mass",
        "saleable_rebar_mass",
        "crop_loss_mass",
        "cobble_loss_mass",
        "mill_oxide_scale_mass",
        mode="before",
    )
    @classmethod
    def _val_masses(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("electrical_energy_kwh", mode="before")
    @classmethod
    def _val_kwh(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_lot(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.IRON_MANUFACTURING, process=self.process)
        if self.process != "rebar_hot_rolling":
            raise ValueError(f"REBAR_LOT_REQUIRES_ROLLING_PROCESS:{self.process}")
        auth = AnalyticsUnitAuthority()
        billet_kg = auth.convert(
            self.billet_input_mass, source_unit=self.mass_unit, target_unit="kg"
        ).converted_value
        with isolated_financial_context():
            metallic_outputs = (
                self.saleable_rebar_mass + self.crop_loss_mass + self.cobble_loss_mass
            )
            metallic_limit = billet_kg + _SLAG_MASS_TOLERANCE_KG
        outputs_kg = auth.convert(
            metallic_outputs,
            source_unit=self.mass_unit,
            target_unit="kg",
        ).converted_value
        # mill_oxide_scale absorbs O2; metallic crop+cobble+rebar cannot exceed billet.
        if exact_decimal_compare(outputs_kg, metallic_limit) > 0:
            raise ValueError(
                f"ROLLING_MASS_CONSERVATION_VIOLATED:metallic_out={outputs_kg}:billet={billet_kg}"
            )
        return self


@dataclass(frozen=True, kw_only=True)
class RebarRollingBundle:
    """Typed rebar hot-rolling analytics bundle."""

    saleable_yield_w04: AnalyticsResultEnvelope
    crop_loss_w07: AnalyticsResultEnvelope
    cobble_loss_w07: AnalyticsResultEnvelope
    mill_scale_w07: AnalyticsResultEnvelope
    rolling_sec_e02: AnalyticsResultEnvelope


def evaluate_rebar_hot_rolling(
    *,
    factory_id: UUID,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    lots: tuple[RebarRollingLotRecord, ...] | list[RebarRollingLotRecord],
    expected_lots: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> RebarRollingBundle:
    """Evaluate Rebar rolling yield (W04), distinct losses (W07.*), and E02.ROLLED SEC."""

    auth = unit_authority or AnalyticsUnitAuthority()
    valid_lots = [ensure_valid_model(lot, RebarRollingLotRecord) for lot in lots]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(lot.factory_id for lot in valid_lots)
    )
    for mid in ("W04", "W07.CROP", "W07.COBBLE", "W07.SCALE", "E02.ROLLED"):
        assert_metric_applicable(
            metric_id=mid, sector=SectorId.IRON_MANUFACTURING, process="rebar_hot_rolling"
        )

    yield_obs: list[ObservationPair] = []
    crop_obs: list[ObservationPair] = []
    cobble_obs: list[ObservationPair] = []
    scale_obs: list[ObservationPair] = []
    sec_obs: list[ObservationPair] = []

    for lot in valid_lots:
        base_kw = dict(
            factory_id=lot.factory_id,
            sector=SectorId.IRON_MANUFACTURING,
            process="rebar_hot_rolling",
            measurement_grain="rolling_lot",
            population_id=population_id,
            origin=lot.origin,
            qualification=lot.qualification,
        )
        yield_obs.append(
            ObservationPair(
                record_id=f"{lot.lot_id}-W04",
                source_event_id=f"{lot.source_event_id}-W04",
                numerator=lot.saleable_rebar_mass,
                numerator_unit=lot.mass_unit,
                denominator=lot.billet_input_mass,
                denominator_unit=lot.mass_unit,
                **base_kw,
            )
        )
        crop_obs.append(
            ObservationPair(
                record_id=f"{lot.lot_id}-CROP",
                source_event_id=f"{lot.source_event_id}-CROP",
                numerator=lot.crop_loss_mass,
                numerator_unit=lot.mass_unit,
                **base_kw,
            )
        )
        cobble_obs.append(
            ObservationPair(
                record_id=f"{lot.lot_id}-COBBLE",
                source_event_id=f"{lot.source_event_id}-COBBLE",
                numerator=lot.cobble_loss_mass,
                numerator_unit=lot.mass_unit,
                **base_kw,
            )
        )
        scale_kg = auth.convert(
            lot.mill_oxide_scale_mass, source_unit=lot.mass_unit, target_unit="kg"
        ).converted_value
        scale_obs.append(
            ObservationPair(
                record_id=f"{lot.lot_id}-SCALE",
                source_event_id=f"{lot.source_event_id}-SCALE",
                numerator=scale_kg,
                numerator_unit="kg",
                **base_kw,
            )
        )
        sec_obs.append(
            ObservationPair(
                record_id=f"{lot.lot_id}-SEC",
                source_event_id=f"{lot.source_event_id}-SEC",
                numerator=lot.electrical_energy_kwh,
                numerator_unit="kWh",
                denominator=lot.saleable_rebar_mass,
                denominator_unit=lot.mass_unit,
                **base_kw,
            )
        )

    common_ctx = dict(
        factory_id=factory_id,
        process="rebar_hot_rolling",
        grain="rolling_lot",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_lots if expected_lots is not None else len(valid_lots),
    )
    return RebarRollingBundle(
        saleable_yield_w04=compute_ratio_kpi(
            ctx=_iron_ctx(**common_ctx, metric_id="W04"),
            observations=yield_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        crop_loss_w07=aggregate_physical_sum(
            ctx=_iron_ctx(**common_ctx, metric_id="W07.CROP"),
            observations=crop_obs,
            canonical_unit="kg",
            unit_authority=auth,
        ),
        cobble_loss_w07=aggregate_physical_sum(
            ctx=_iron_ctx(**common_ctx, metric_id="W07.COBBLE"),
            observations=cobble_obs,
            canonical_unit="kg",
            unit_authority=auth,
        ),
        mill_scale_w07=aggregate_physical_sum(
            ctx=_iron_ctx(**common_ctx, metric_id="W07.SCALE"),
            observations=scale_obs,
            canonical_unit="kg",
            unit_authority=auth,
        ),
        rolling_sec_e02=compute_specific_energy_consumption(
            ctx=_iron_ctx(**common_ctx, metric_id="E02.ROLLED"),
            observations=sec_obs,
            canonical_energy_unit="kWh",
            canonical_output_unit="t",
            unit_authority=auth,
        ),
    )


class ScrapYardReceiptLot(BaseModel):
    """Single scrap yard material receipt record (strict QA acceptance & contaminant bounds)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: str = Field(min_length=1)
    factory_id: UUID
    process: str = "scrap_yard_reception"
    gross_payload_mass: Decimal
    tare_deduction_mass: Decimal = Decimal(0)
    contaminant_mass: Decimal = Decimal(0)
    mass_unit: str = "kg"
    qa_accepted: bool
    approved_procurement_cost: CurrencyAmount | None = None
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.UNAPPROVED
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator("gross_payload_mass", "tare_deduction_mass", "contaminant_mass", mode="before")
    @classmethod
    def _val_masses(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_receipt(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.IRON_MANUFACTURING, process=self.process)
        if self.process != "scrap_yard_reception":
            raise ValueError(f"SCRAP_LOT_REQUIRES_SCRAP_YARD_PROCESS:{self.process}")
        if exact_decimal_compare(self.tare_deduction_mass, self.gross_payload_mass) > 0:
            raise ValueError("TARE_DEDUCTION_EXCEEDS_GROSS_PAYLOAD")
        with isolated_financial_context():
            net = self.gross_payload_mass - self.tare_deduction_mass
        if exact_decimal_compare(self.contaminant_mass, net) > 0:
            raise ValueError("CONTAMINANT_EXCEEDS_VERIFIED_NET_PAYLOAD")
        if self.approved_procurement_cost is not None:
            ensure_valid_model(self.approved_procurement_cost, CurrencyAmount)
        return self


@dataclass(frozen=True, kw_only=True)
class ScrapYardReceptionBundle:
    """Typed scrap yard reception analytics bundle (S01.*, S02, C07)."""

    received_payload_s01: AnalyticsResultEnvelope
    accepted_payload_s01: AnalyticsResultEnvelope
    acceptance_rate_s01: AnalyticsResultEnvelope
    contaminant_rate_s02: AnalyticsResultEnvelope
    quality_adjusted_cost_c07: AnalyticsResultEnvelope | None = None


def evaluate_scrap_yard_reception(
    *,
    factory_id: UUID,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    receipts: tuple[ScrapYardReceiptLot, ...] | list[ScrapYardReceiptLot],
    expected_receipts: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> ScrapYardReceptionBundle:
    """Evaluate scrap yard S01.*, S02 contaminant rate & C07 accepted procurement cost/t."""

    auth = unit_authority or AnalyticsUnitAuthority()
    valid_rcpts = [ensure_valid_model(r, ScrapYardReceiptLot) for r in receipts]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(r.factory_id for r in valid_rcpts)
    )
    for mid in ("S01.RECEIVED", "S01.ACCEPTED", "S01.ACCEPT_RATE", "S02", "C07"):
        assert_metric_applicable(
            metric_id=mid, sector=SectorId.IRON_MANUFACTURING, process="scrap_yard_reception"
        )

    rec_obs: list[ObservationPair] = []
    acc_obs: list[ObservationPair] = []
    contam_obs: list[ObservationPair] = []
    acceptance_obs: list[ObservationPair] = []
    cost_pairs: list[tuple[ObservationPair, CurrencyAmount | None, FinancialAuthorityStatus]] = []
    for r in valid_rcpts:
        with isolated_financial_context():
            net_mass = r.gross_payload_mass - r.tare_deduction_mass
        base_kw = dict(
            factory_id=r.factory_id,
            sector=SectorId.IRON_MANUFACTURING,
            process="scrap_yard_reception",
            measurement_grain="receipt_lot",
            population_id=population_id,
            origin=r.origin,
            qualification=r.qualification,
        )
        rec_obs.append(
            ObservationPair(
                record_id=f"{r.receipt_id}-REC",
                source_event_id=f"{r.source_event_id}-REC",
                numerator=net_mass,
                numerator_unit=r.mass_unit,
                **base_kw,
            )
        )
        accepted = ObservationPair(
            record_id=r.receipt_id,
            source_event_id=r.source_event_id,
            numerator=net_mass if r.qa_accepted else Decimal(0),
            numerator_unit=r.mass_unit,
            **base_kw,
        )
        acc_obs.append(accepted)
        if r.qa_accepted:
            cost_pairs.append((accepted, r.approved_procurement_cost, r.financial_authority))
        acceptance_obs.append(
            ObservationPair(
                record_id=r.receipt_id,
                source_event_id=r.source_event_id,
                numerator=Decimal(int(r.qa_accepted)),
                numerator_unit="count",
                denominator=Decimal(1),
                denominator_unit="count",
                **base_kw,
            )
        )
        contam_obs.append(
            ObservationPair(
                record_id=f"{r.receipt_id}-CONTAM",
                source_event_id=f"{r.source_event_id}-CONTAM",
                numerator=r.contaminant_mass,
                numerator_unit=r.mass_unit,
                denominator=net_mass,
                denominator_unit=r.mass_unit,
                **base_kw,
            )
        )

    common_ctx = dict(
        factory_id=factory_id,
        process="scrap_yard_reception",
        grain="receipt_lot",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_receipts if expected_receipts is not None else len(valid_rcpts),
    )

    acc_rate_env = compute_ratio_kpi(
        ctx=_iron_ctx(**common_ctx, metric_id="S01.ACCEPT_RATE"),
        observations=acceptance_obs,
        canonical_numerator_unit="count",
        canonical_denominator_unit="count",
        output_unit="%",
        output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
        percentage=True,
        unit_authority=auth,
    )
    # Unsubmitted receipts have unknown QA status, so they can still affect C07 support.
    cost_ctx = common_ctx | {
        "expected_count": len(cost_pairs) + common_ctx["expected_count"] - len(valid_rcpts)
    }
    c07_env = _cost_per_actual_tonne(
        ctx=_iron_ctx(**cost_ctx, metric_id="C07"),
        pairs=cost_pairs,
        unit_authority=auth,
    )

    return ScrapYardReceptionBundle(
        received_payload_s01=aggregate_physical_sum(
            ctx=_iron_ctx(**common_ctx, metric_id="S01.RECEIVED"),
            observations=rec_obs,
            canonical_unit="kg",
            unit_authority=auth,
        ),
        accepted_payload_s01=aggregate_physical_sum(
            ctx=_iron_ctx(**common_ctx, metric_id="S01.ACCEPTED"),
            observations=acc_obs,
            canonical_unit="kg",
            unit_authority=auth,
        ),
        acceptance_rate_s01=acc_rate_env,
        contaminant_rate_s02=compute_ratio_kpi(
            ctx=_iron_ctx(**common_ctx, metric_id="S02"),
            observations=contam_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        quality_adjusted_cost_c07=c07_env,
    )

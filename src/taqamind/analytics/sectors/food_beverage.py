"""Food & Beverage process extensions: Bakery, Dairy, and Beverage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..contracts import (
    AnalyticsResultEnvelope,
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
)
from ..numeric import (
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    quantize_currency_amount,
    validate_currency_code,
)
from ..units import AnalyticsUnitAuthority, DensitySpec
from ..waste_ledger import (
    DispositionEventType,
    WasteDispositionLedger,
    WasteLedgerSummary,
    WastePostingEvent,
)
from .applicability import (
    assert_metric_applicable,
    assert_process_belongs_to_sector,
    ensure_same_factory_scope,
)


def _fb_ctx(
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
        sector=SectorId.FOOD_BEVERAGE,
        process=process,
        measurement_grain=grain,
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        metric_id=metric_id,
        expected_count=expected_count,
    )


class BakeryBatchRecord(BaseModel):
    """Single bakery production batch protecting dry-solids vs moisture evaporation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_id: str = Field(min_length=1)
    factory_id: UUID
    process: str = "bakery"
    ingredient_mass: Decimal
    dough_mass: Decimal
    baked_product_mass: Decimal
    dough_moisture_fraction: Decimal
    baked_moisture_fraction: Decimal
    trim_loss_mass: Decimal = Decimal(0)
    reject_loss_mass: Decimal = Decimal(0)
    recoverable_dough_mass: Decimal = Decimal(0)
    mass_unit: str = "kg"
    baked_unit_weights_g: tuple[Decimal, ...] = ()
    approved_dough_unit_cost: CurrencyAmount | None = None
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.UNAPPROVED
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator(
        "ingredient_mass",
        "dough_mass",
        "baked_product_mass",
        "dough_moisture_fraction",
        "baked_moisture_fraction",
        "trim_loss_mass",
        "reject_loss_mass",
        "recoverable_dough_mass",
        mode="before",
    )
    @classmethod
    def _val_nonneg(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("baked_unit_weights_g", mode="before")
    @classmethod
    def _val_weights(cls, v: object) -> tuple[Decimal, ...]:
        if not isinstance(v, (list, tuple)):
            raise ValueError("BAKED_UNIT_WEIGHTS_MUST_BE_SEQUENCE")
        return tuple(
            parse_financial_decimal(item, allow_negative=False, allow_zero=False) for item in v
        )

    @model_validator(mode="after")
    def _validate_bakery(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.FOOD_BEVERAGE, process=self.process)
        if self.process != "bakery":
            raise ValueError(f"BAKERY_BATCH_REQUIRES_BAKERY_PROCESS:{self.process}")
        for frac, lbl in (
            (self.dough_moisture_fraction, "dough_moisture_fraction"),
            (self.baked_moisture_fraction, "baked_moisture_fraction"),
        ):
            if exact_decimal_compare(frac, Decimal(1)) >= 0:
                raise ValueError(f"MOISTURE_FRACTION_MUST_BE_BELOW_1:{lbl}")
        with isolated_financial_context():
            gross_loss = self.trim_loss_mass + self.reject_loss_mass
        if exact_decimal_compare(self.recoverable_dough_mass, gross_loss) > 0:
            raise ValueError("RECOVERABLE_DOUGH_EXCEEDS_GROSS_TRIM_AND_REJECT")
        if self.approved_dough_unit_cost is not None:
            ensure_valid_model(self.approved_dough_unit_cost, CurrencyAmount)
        return self


@dataclass(frozen=True, kw_only=True)
class BakeryAnalyticsBundle:
    """Typed bakery analytics bundle explicitly separating evaporation from avoidable waste."""

    dry_solids_yield_bak01: AnalyticsResultEnvelope
    ingredient_to_dough_yield_bak01a: AnalyticsResultEnvelope
    wet_baked_yield_bak02b: AnalyticsResultEnvelope
    intended_moisture_evaporation_bak02c: AnalyticsResultEnvelope
    trim_reject_net_loss_rate_bak03a: AnalyticsResultEnvelope
    baked_weight_cv_bak04: AnalyticsResultEnvelope
    intended_process_evaporation_not_waste: bool = True
    avoidable_dough_waste_valuation: WasteLedgerSummary | None = None


def evaluate_bakery_process(
    *,
    factory_id: UUID,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    batches: tuple[BakeryBatchRecord, ...] | list[BakeryBatchRecord],
    expected_batches: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> BakeryAnalyticsBundle:
    """Evaluate Bakery MET-BAK-01..04 excluding oven evaporation from avoidable waste cost."""

    auth = unit_authority or AnalyticsUnitAuthority()
    valid_batches = [ensure_valid_model(b, BakeryBatchRecord) for b in batches]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(b.factory_id for b in valid_batches)
    )
    for mid in (
        "MET-BAK-01",
        "MET-BAK-01A",
        "MET-BAK-02B",
        "MET-BAK-02C",
        "MET-BAK-03A",
        "MET-BAK-04",
    ):
        assert_metric_applicable(metric_id=mid, sector=SectorId.FOOD_BEVERAGE, process="bakery")

    dry_obs: list[ObservationPair] = []
    ing_obs: list[ObservationPair] = []
    wet_obs: list[ObservationPair] = []
    evap_obs: list[ObservationPair] = []
    trim_obs: list[ObservationPair] = []
    all_weights: list[Decimal] = []
    waste_postings: list[WastePostingEvent] = []

    for b in valid_batches:
        base_kw = dict(
            factory_id=b.factory_id,
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            measurement_grain="batch",
            population_id=population_id,
            origin=b.origin,
            qualification=b.qualification,
        )
        dough_kg = auth.convert(
            b.dough_mass, source_unit=b.mass_unit, target_unit="kg"
        ).converted_value
        baked_kg = auth.convert(
            b.baked_product_mass, source_unit=b.mass_unit, target_unit="kg"
        ).converted_value
        with isolated_financial_context():
            dough_solids = dough_kg * (Decimal(1) - b.dough_moisture_fraction)
            baked_solids = baked_kg * (Decimal(1) - b.baked_moisture_fraction)
            evap_kg = (dough_kg * b.dough_moisture_fraction) - (
                baked_kg * b.baked_moisture_fraction
            )
            net_trim_reject = b.trim_loss_mass + b.reject_loss_mass - b.recoverable_dough_mass

        dry_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-DRY",
                source_event_id=f"{b.source_event_id}-DRY",
                numerator=baked_solids,
                numerator_unit="kg",
                denominator=dough_solids,
                denominator_unit="kg",
                **base_kw,
            )
        )
        ing_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-ING",
                source_event_id=f"{b.source_event_id}-ING",
                numerator=b.dough_mass,
                numerator_unit=b.mass_unit,
                denominator=b.ingredient_mass,
                denominator_unit=b.mass_unit,
                **base_kw,
            )
        )
        wet_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-WET",
                source_event_id=f"{b.source_event_id}-WET",
                numerator=b.baked_product_mass,
                numerator_unit=b.mass_unit,
                denominator=b.dough_mass,
                denominator_unit=b.mass_unit,
                **base_kw,
            )
        )
        evap_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-EVAP",
                source_event_id=f"{b.source_event_id}-EVAP",
                numerator=evap_kg,
                numerator_unit="kg",
                **base_kw,
            )
        )
        trim_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-TRIM",
                source_event_id=f"{b.source_event_id}-TRIM",
                numerator=net_trim_reject,
                numerator_unit=b.mass_unit,
                denominator=b.dough_mass,
                denominator_unit=b.mass_unit,
                **base_kw,
            )
        )
        all_weights.extend(b.baked_unit_weights_g)

        if (
            b.approved_dough_unit_cost is not None
            and b.financial_authority == FinancialAuthorityStatus.APPROVED
        ):
            gross_trim_kg = auth.convert(
                b.trim_loss_mass + b.reject_loss_mass, source_unit=b.mass_unit, target_unit="kg"
            ).converted_value
            rec_kg = auth.convert(
                b.recoverable_dough_mass, source_unit=b.mass_unit, target_unit="kg"
            ).converted_value
            uc = b.approved_dough_unit_cost.amount
            curr = b.approved_dough_unit_cost.currency
            with isolated_financial_context():
                gross_amt = quantize_currency_amount(gross_trim_kg * uc, curr)
                rec_amt = quantize_currency_amount(rec_kg * uc, curr)
            waste_postings.append(
                WastePostingEvent(
                    posting_id=f"{b.batch_id}-SCRAP",
                    physical_event_id=f"{b.source_event_id}-SCRAP",
                    disposition_group_id=f"GRP-{b.batch_id}",
                    factory_id=b.factory_id,
                    sector=SectorId.FOOD_BEVERAGE,
                    process="bakery",
                    accounting_policy_version="bak_waste_v1",
                    event_type=DispositionEventType.GENERATED_WASTE,
                    quantity=gross_trim_kg,
                    unit="kg",
                    amount=gross_amt,
                    currency=curr,
                    effective_at=as_of,
                    source_provenance=b.batch_id,
                    value_origin=b.origin,
                    financial_authority=b.financial_authority,
                )
            )
            if exact_decimal_compare(rec_kg, Decimal(0)) > 0:
                waste_postings.append(
                    WastePostingEvent(
                        posting_id=f"{b.batch_id}-REC",
                        physical_event_id=f"{b.source_event_id}-REC",
                        disposition_group_id=f"GRP-{b.batch_id}",
                        factory_id=b.factory_id,
                        sector=SectorId.FOOD_BEVERAGE,
                        process="bakery",
                        accounting_policy_version="bak_waste_v1",
                        event_type=DispositionEventType.RECOVERED_MATERIAL,
                        quantity=rec_kg,
                        unit="kg",
                        amount=rec_amt,
                        currency=curr,
                        effective_at=as_of,
                        source_provenance=b.batch_id,
                        value_origin=b.origin,
                        financial_authority=b.financial_authority,
                    )
                )

    common_ctx = dict(
        factory_id=factory_id,
        process="bakery",
        grain="batch",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_batches if expected_batches is not None else len(valid_batches),
    )

    weight_samples = [
        obs for obs, batch in zip(dry_obs, valid_batches, strict=True) if batch.baked_unit_weights_g
    ]
    cv_origin, cv_qualification = _resolve_cohort_origin_and_qualification(weight_samples)
    cv_coverage = _build_coverage(
        expected_count=common_ctx["expected_count"],
        observed_count=len(weight_samples),
        missing_count=len(valid_batches) - len(weight_samples),
        submitted_count=len(valid_batches),
        duplicate_ignored_count=0,
        measured_zero_count=0,
        is_provisional_open_period=False,
    )
    if as_of < period_end or len(all_weights) < 2:
        cv_env = issue_authoritative_result(
            factory_id=factory_id,
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            measurement_grain="batch",
            population_id=population_id,
            period_start=period_start,
            period_end=period_end,
            as_of=as_of,
            metric_id="MET-BAK-04",
            metric_version="1.0",
            quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            unit="%",
            currency=None,
            value_origin=cv_origin,
            availability=ResultAvailability.UNAVAILABLE,
            scientific_qualification=cv_qualification,
            financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
            value=None,
            coverage=cv_coverage,
            source_provenance=tuple(b.batch_id for b in valid_batches) or ("no_batches",),
            calculation_policy="sample_weight_cv_pct",
            reason_codes=("INSUFFICIENT_WEIGHT_SAMPLES_OR_OPEN_PERIOD",),
        )
    else:
        with isolated_financial_context():
            n = Decimal(len(all_weights))
            mean_w = sum(all_weights, Decimal(0)) / n
            if mean_w.is_zero():
                raise ValueError("BAKERY_MEAN_WEIGHT_ZERO")
            var_w = sum(((w - mean_w) * (w - mean_w) for w in all_weights), Decimal(0)) / (
                n - Decimal(1)
            )
            cv_pct = (var_w.sqrt() / mean_w) * Decimal(100)
        cv_env = issue_authoritative_result(
            factory_id=factory_id,
            sector=SectorId.FOOD_BEVERAGE,
            process="bakery",
            measurement_grain="batch",
            population_id=population_id,
            period_start=period_start,
            period_end=period_end,
            as_of=as_of,
            metric_id="MET-BAK-04",
            metric_version="1.0",
            quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            unit="%",
            currency=None,
            value_origin=cv_origin,
            availability=(
                ResultAvailability.PARTIAL
                if cv_coverage.total_missing_support_count
                else ResultAvailability.AVAILABLE
            ),
            scientific_qualification=cv_qualification,
            financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
            value=cv_pct,
            coverage=cv_coverage,
            source_provenance=tuple(b.batch_id for b in valid_batches),
            calculation_policy="sample_weight_cv_pct",
            reason_codes=("PARTIAL_WEIGHT_SAMPLE_BATCH_COVERAGE",)
            if cv_coverage.total_missing_support_count
            else ("OK",),
        )

    waste_val: WasteLedgerSummary | None = None
    if waste_postings:
        currencies = {ev.currency for ev in waste_postings}
        if len(currencies) > 1:
            raise ValueError(f"MIXED_CURRENCIES_IN_BAKERY_WASTE:{sorted(currencies)}")
        ledger = WasteDispositionLedger(
            factory_id=factory_id,
            currency=next(iter(currencies)),
            unit_authority=auth,
        )
        for ev in waste_postings:
            ledger.admit(ev)
        waste_val = ledger.summarize()

    return BakeryAnalyticsBundle(
        dry_solids_yield_bak01=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BAK-01"),
            observations=dry_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        ingredient_to_dough_yield_bak01a=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BAK-01A"),
            observations=ing_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        wet_baked_yield_bak02b=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BAK-02B"),
            observations=wet_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        intended_moisture_evaporation_bak02c=aggregate_physical_sum(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BAK-02C"),
            observations=evap_obs,
            canonical_unit="kg",
            allow_negative=True,
            unit_authority=auth,
        ),
        trim_reject_net_loss_rate_bak03a=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BAK-03A"),
            observations=trim_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        baked_weight_cv_bak04=cv_env,
        avoidable_dough_waste_valuation=waste_val,
    )


class DairyBatchRecord(BaseModel):
    """Single dairy batch keeping dry-solids, fat, protein & coproducts separated + density gate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_id: str = Field(min_length=1)
    factory_id: UUID
    process: str = "dairy"
    milk_input_quantity: Decimal
    milk_input_unit: str = "kg"
    milk_density: DensitySpec | None = None
    non_milk_solids_kg: Decimal = Decimal(0)
    input_solids_kg: Decimal
    input_fat_kg: Decimal
    input_protein_kg: Decimal
    product_solids_kg: Decimal
    coproduct_whey_solids_kg: Decimal = Decimal(0)
    product_fat_kg: Decimal
    coproduct_fat_kg: Decimal = Decimal(0)
    product_protein_kg: Decimal
    coproduct_protein_kg: Decimal = Decimal(0)
    wet_product_mass: Decimal
    wet_coproduct_mass: Decimal = Decimal(0)
    transfer_loss_mass: Decimal = Decimal(0)
    filling_loss_mass: Decimal = Decimal(0)
    spoilage_loss_mass: Decimal = Decimal(0)
    cip_entrained_solids_kg: Decimal = Decimal(0)
    mass_unit: str = "kg"
    cip_cycle_count: int = Field(default=0, ge=0)
    cip_water_liters: Decimal | None = None
    cip_chemical_kg: Decimal = Decimal(0)
    cip_electrical_kwh: Decimal | None = None
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator(
        "milk_input_quantity",
        "non_milk_solids_kg",
        "input_solids_kg",
        "input_fat_kg",
        "input_protein_kg",
        "product_solids_kg",
        "coproduct_whey_solids_kg",
        "product_fat_kg",
        "coproduct_fat_kg",
        "product_protein_kg",
        "coproduct_protein_kg",
        "wet_product_mass",
        "wet_coproduct_mass",
        "transfer_loss_mass",
        "filling_loss_mass",
        "spoilage_loss_mass",
        "cip_entrained_solids_kg",
        "cip_chemical_kg",
        mode="before",
    )
    @classmethod
    def _val_dec(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("cip_water_liters", "cip_electrical_kwh", mode="before")
    @classmethod
    def _optional_cip_measurement(cls, value: object) -> Decimal | None:
        return None if value is None else parse_financial_decimal(value, allow_negative=False)

    @model_validator(mode="after")
    def _validate_dairy(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.FOOD_BEVERAGE, process=self.process)
        if self.process != "dairy":
            raise ValueError(f"DAIRY_BATCH_REQUIRES_DAIRY_PROCESS:{self.process}")
        # Require explicit density gate whenever milk input is volumetric (L, mL, etc.).
        auth = AnalyticsUnitAuthority()
        auth.convert(
            self.milk_input_quantity,
            source_unit=self.milk_input_unit,
            target_unit="kg",
            density=self.milk_density,
        )
        if (
            exact_decimal_compare(self.input_fat_kg + self.input_protein_kg, self.input_solids_kg)
            > 0
        ):
            raise ValueError("DAIRY_FAT_PLUS_PROTEIN_EXCEEDS_TOTAL_SOLIDS")
        return self


@dataclass(frozen=True, kw_only=True)
class DairyAnalyticsBundle:
    """Typed dairy analytics bundle protecting solids, fat, protein & CIP separation."""

    dry_solids_recovery_dai01a: AnalyticsResultEnvelope
    fat_recovery_dai01b: AnalyticsResultEnvelope
    protein_recovery_dai01c: AnalyticsResultEnvelope
    wet_mass_yield_dai02: AnalyticsResultEnvelope
    transfer_loss_rate_dai03a: AnalyticsResultEnvelope
    filling_loss_rate_dai03b: AnalyticsResultEnvelope
    spoilage_loss_rate_dai03c: AnalyticsResultEnvelope
    cip_entrainment_loss_dai04: AnalyticsResultEnvelope
    cip_water_per_cycle_cip01b: AnalyticsResultEnvelope | None = None
    cip_energy_per_cycle_eng07a: AnalyticsResultEnvelope | None = None


def evaluate_dairy_process(
    *,
    factory_id: UUID,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    batches: tuple[DairyBatchRecord, ...] | list[DairyBatchRecord],
    expected_batches: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> DairyAnalyticsBundle:
    """Evaluate Dairy MET-DAI-01A/B/C..04 and CIP summaries cleanly."""

    auth = unit_authority or AnalyticsUnitAuthority()
    valid_batches = [ensure_valid_model(b, DairyBatchRecord) for b in batches]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(b.factory_id for b in valid_batches)
    )
    for mid in (
        "MET-DAI-01A",
        "MET-DAI-01B",
        "MET-DAI-01C",
        "MET-DAI-02",
        "MET-DAI-03A",
        "MET-DAI-03B",
        "MET-DAI-03C",
        "MET-DAI-04",
    ):
        assert_metric_applicable(metric_id=mid, sector=SectorId.FOOD_BEVERAGE, process="dairy")

    sol_obs: list[ObservationPair] = []
    fat_obs: list[ObservationPair] = []
    prot_obs: list[ObservationPair] = []
    wet_obs: list[ObservationPair] = []
    trf_obs: list[ObservationPair] = []
    fil_obs: list[ObservationPair] = []
    spoil_obs: list[ObservationPair] = []
    cip_ent_obs: list[ObservationPair] = []
    cip_water: list[ObservationPair] = []
    cip_energy: list[ObservationPair] = []

    for b in valid_batches:
        milk_kg = auth.convert(
            b.milk_input_quantity,
            source_unit=b.milk_input_unit,
            target_unit="kg",
            density=b.milk_density,
        ).converted_value
        total_wet_in_kg = (
            milk_kg
            + auth.convert(b.non_milk_solids_kg, source_unit="kg", target_unit="kg").converted_value
        )
        base_kw = dict(
            factory_id=b.factory_id,
            sector=SectorId.FOOD_BEVERAGE,
            process="dairy",
            measurement_grain="batch",
            population_id=population_id,
            origin=b.origin,
            qualification=b.qualification,
        )
        sol_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-SOL",
                source_event_id=f"{b.source_event_id}-SOL",
                numerator=b.product_solids_kg + b.coproduct_whey_solids_kg,
                numerator_unit="kg",
                denominator=b.input_solids_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )
        fat_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-FAT",
                source_event_id=f"{b.source_event_id}-FAT",
                numerator=b.product_fat_kg + b.coproduct_fat_kg,
                numerator_unit="kg",
                denominator=b.input_fat_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )
        prot_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-PROT",
                source_event_id=f"{b.source_event_id}-PROT",
                numerator=b.product_protein_kg + b.coproduct_protein_kg,
                numerator_unit="kg",
                denominator=b.input_protein_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )
        wet_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-WET",
                source_event_id=f"{b.source_event_id}-WET",
                numerator=b.wet_product_mass + b.wet_coproduct_mass,
                numerator_unit=b.mass_unit,
                denominator=total_wet_in_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )
        for obs_list, tag, qty in (
            (trf_obs, "TRF", b.transfer_loss_mass),
            (fil_obs, "FIL", b.filling_loss_mass),
            (spoil_obs, "SPL", b.spoilage_loss_mass),
        ):
            obs_list.append(
                ObservationPair(
                    record_id=f"{b.batch_id}-{tag}",
                    source_event_id=f"{b.source_event_id}-{tag}",
                    numerator=qty,
                    numerator_unit=b.mass_unit,
                    denominator=total_wet_in_kg,
                    denominator_unit="kg",
                    **base_kw,
                )
            )
        cip_ent_obs.append(
            ObservationPair(
                record_id=f"{b.batch_id}-ENT",
                source_event_id=f"{b.source_event_id}-ENT",
                numerator=b.cip_entrained_solids_kg,
                numerator_unit="kg",
                denominator=b.input_solids_kg,
                denominator_unit="kg",
                **base_kw,
            )
        )
        if b.cip_cycle_count > 0:
            for observations, value, unit in (
                (cip_water, b.cip_water_liters, "L"),
                (cip_energy, b.cip_electrical_kwh, "kWh"),
            ):
                observations.append(
                    ObservationPair(
                        record_id=b.batch_id,
                        source_event_id=b.source_event_id,
                        numerator=value,
                        numerator_unit=unit,
                        denominator=Decimal(b.cip_cycle_count),
                        denominator_unit="cycle",
                        **base_kw,
                    )
                )

    common_ctx = dict(
        factory_id=factory_id,
        process="dairy",
        grain="batch",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_batches if expected_batches is not None else len(valid_batches),
    )

    cip_w_env: AnalyticsResultEnvelope | None = None
    cip_e_env: AnalyticsResultEnvelope | None = None
    for obs, metric, unit, kind in (
        (cip_water, "MET-CIP-01B", "L", QuantityKind.PHYSICAL_INTENSITY),
        (cip_energy, "MET-ENG-07A", "kWh", QuantityKind.SPECIFIC_ELECTRICAL_ENERGY),
    ):
        if not obs:
            continue
        assert_metric_applicable(metric_id=metric, sector=SectorId.FOOD_BEVERAGE, process="dairy")
        # Batches with no submitted cycle are known non-contributors; absent batches are not.
        expected = len(obs) + common_ctx["expected_count"] - len(valid_batches)
        cip_ctx = common_ctx | {"expected_count": expected}
        envelope = compute_ratio_kpi(
            ctx=_fb_ctx(**cip_ctx, metric_id=metric),
            observations=obs,
            canonical_numerator_unit=unit,
            canonical_denominator_unit="cycle",
            output_unit=f"{unit}/cycle",
            output_quantity_kind=kind,
            unit_authority=auth,
        )
        if unit == "L":
            cip_w_env = envelope
        else:
            cip_e_env = envelope

    def _ratio(mid: str, obs_list: list[ObservationPair]) -> AnalyticsResultEnvelope:
        return compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id=mid),
            observations=obs_list,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        )

    return DairyAnalyticsBundle(
        dry_solids_recovery_dai01a=_ratio("MET-DAI-01A", sol_obs),
        fat_recovery_dai01b=_ratio("MET-DAI-01B", fat_obs),
        protein_recovery_dai01c=_ratio("MET-DAI-01C", prot_obs),
        wet_mass_yield_dai02=_ratio("MET-DAI-02", wet_obs),
        transfer_loss_rate_dai03a=_ratio("MET-DAI-03A", trf_obs),
        filling_loss_rate_dai03b=_ratio("MET-DAI-03B", fil_obs),
        spoilage_loss_rate_dai03c=_ratio("MET-DAI-03C", spoil_obs),
        cip_entrainment_loss_dai04=_ratio("MET-DAI-04", cip_ent_obs),
        cip_water_per_cycle_cip01b=cip_w_env,
        cip_energy_per_cycle_eng07a=cip_e_env,
    )


class BeverageRunRecord(BaseModel):
    """Single beverage filling run separating liquid volumes (L), packaging (kg) & counts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str = Field(min_length=1)
    factory_id: UUID
    process: str = "beverage"
    prepared_liquid_volume: Decimal
    container_nominal_volumes: tuple[Decimal, ...] = Field(min_length=1)
    container_actual_volumes: tuple[Decimal, ...] = Field(min_length=1)
    liquid_unit: str = "L"
    underfill_reject_volume: Decimal = Decimal(0)
    startup_purge_volume: Decimal = Decimal(0)
    spillage_volume: Decimal = Decimal(0)
    recovered_liquid_volume: Decimal = Decimal(0)
    packaging_issued_mass: Decimal
    packaging_scrap_mass: Decimal = Decimal(0)
    packaging_unit: str = "kg"
    rejected_container_count: int = Field(default=0, ge=0)
    approved_liquid_unit_cost_per_l: Decimal | None = None
    approved_packaging_unit_cost_per_kg: Decimal | None = None
    currency: str | None = None
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.UNAPPROVED
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.QUALIFIED
    source_event_id: str = Field(min_length=1)

    @field_validator(
        "prepared_liquid_volume",
        "underfill_reject_volume",
        "startup_purge_volume",
        "spillage_volume",
        "recovered_liquid_volume",
        "packaging_issued_mass",
        "packaging_scrap_mass",
        mode="before",
    )
    @classmethod
    def _val_nonneg(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("container_nominal_volumes", "container_actual_volumes", mode="before")
    @classmethod
    def _val_vols(cls, v: object) -> tuple[Decimal, ...]:
        if not isinstance(v, (list, tuple)) or not v:
            raise ValueError("CONTAINER_VOLUMES_REQUIRED")
        return tuple(parse_financial_decimal(x, allow_negative=False) for x in v)

    @field_validator(
        "approved_liquid_unit_cost_per_l", "approved_packaging_unit_cost_per_kg", mode="before"
    )
    @classmethod
    def _val_opt_cost(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_bev(self) -> Self:
        assert_process_belongs_to_sector(sector=SectorId.FOOD_BEVERAGE, process=self.process)
        if self.process != "beverage":
            raise ValueError(f"BEVERAGE_RUN_REQUIRES_BEVERAGE_PROCESS:{self.process}")
        if len(self.container_nominal_volumes) != len(self.container_actual_volumes):
            raise ValueError("CONTAINER_NOMINAL_ACTUAL_LENGTH_MISMATCH")
        with isolated_financial_context():
            gross_purge_and_spill = self.startup_purge_volume + self.spillage_volume
        if exact_decimal_compare(self.recovered_liquid_volume, gross_purge_and_spill) > 0:
            raise ValueError("RECOVERED_LIQUID_EXCEEDS_PURGE_AND_SPILLAGE")
        if exact_decimal_compare(self.packaging_scrap_mass, self.packaging_issued_mass) > 0:
            raise ValueError("PACKAGING_SCRAP_EXCEEDS_ISSUED_MASS")
        if self.currency is not None:
            validate_currency_code(self.currency)
        return self


@dataclass(frozen=True, kw_only=True)
class BeverageAnalyticsBundle:
    """Typed beverage analytics bundle preserving strict liquid vs packaging vs count isolation."""

    overfill_giveaway_rate_bev01: AnalyticsResultEnvelope
    net_filling_difference_bev01b: AnalyticsResultEnvelope
    underfill_rejection_rate_bev01c: AnalyticsResultEnvelope
    purge_spillage_net_loss_rate_bev02: AnalyticsResultEnvelope
    packaging_scrap_rate_bev03: AnalyticsResultEnvelope
    rejected_container_count: int
    overfill_giveaway_valuation_fin04b: CurrencyAmount | None = None
    packaging_scrap_valuation_fin04c: CurrencyAmount | None = None


def evaluate_beverage_process(
    *,
    factory_id: UUID,
    population_id: str,
    period_start: datetime,
    period_end: datetime,
    as_of: datetime,
    runs: tuple[BeverageRunRecord, ...] | list[BeverageRunRecord],
    expected_runs: int | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> BeverageAnalyticsBundle:
    """Evaluate Beverage MET-BEV-01..03 and strictly separate liquid vs packaging valuations."""

    auth = unit_authority or AnalyticsUnitAuthority()
    valid_runs = [ensure_valid_model(r, BeverageRunRecord) for r in runs]
    ensure_same_factory_scope(
        factory_id=factory_id, record_factory_ids=(r.factory_id for r in valid_runs)
    )
    for mid in (
        "MET-BEV-01",
        "MET-BEV-01B",
        "MET-BEV-01C",
        "MET-BEV-02",
        "MET-BEV-03",
        "MET-FIN-04B",
        "MET-FIN-04C",
    ):
        assert_metric_applicable(metric_id=mid, sector=SectorId.FOOD_BEVERAGE, process="beverage")

    pos_over_obs: list[ObservationPair] = []
    signed_diff_obs: list[ObservationPair] = []
    underfill_obs: list[ObservationPair] = []
    purge_obs: list[ObservationPair] = []
    pkg_obs: list[ObservationPair] = []
    rej_count = 0
    giveaway_val_sum = Decimal(0)
    pkg_val_sum = Decimal(0)
    currencies: set[str] = set()
    has_giveaway_val = False
    has_pkg_val = False

    for r in valid_runs:
        rej_count += r.rejected_container_count
        base_kw = dict(
            factory_id=r.factory_id,
            sector=SectorId.FOOD_BEVERAGE,
            process="beverage",
            measurement_grain="filling_run",
            population_id=population_id,
            origin=r.origin,
            qualification=r.qualification,
        )
        pos_giveaway = Decimal(0)
        signed_diff = Decimal(0)
        nom_sum = Decimal(0)
        for nom_raw, act_raw in zip(
            r.container_nominal_volumes, r.container_actual_volumes, strict=True
        ):
            nom_l = auth.convert(
                nom_raw, source_unit=r.liquid_unit, target_unit="L"
            ).converted_value
            act_l = auth.convert(
                act_raw, source_unit=r.liquid_unit, target_unit="L"
            ).converted_value
            with isolated_financial_context():
                nom_sum += nom_l
                delta = act_l - nom_l
                signed_diff += delta
                if exact_decimal_compare(delta, Decimal(0)) > 0:
                    pos_giveaway += delta

        pos_over_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-OVER",
                source_event_id=f"{r.source_event_id}-OVER",
                numerator=pos_giveaway,
                numerator_unit="L",
                denominator=nom_sum,
                denominator_unit="L",
                **base_kw,
            )
        )
        signed_diff_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-NETDIFF",
                source_event_id=f"{r.source_event_id}-NETDIFF",
                numerator=signed_diff,
                numerator_unit="L",
                denominator=nom_sum,
                denominator_unit="L",
                **base_kw,
            )
        )
        underfill_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-UNDER",
                source_event_id=f"{r.source_event_id}-UNDER",
                numerator=r.underfill_reject_volume,
                numerator_unit=r.liquid_unit,
                denominator=r.prepared_liquid_volume,
                denominator_unit=r.liquid_unit,
                **base_kw,
            )
        )
        with isolated_financial_context():
            purge_net = r.startup_purge_volume + r.spillage_volume - r.recovered_liquid_volume
        purge_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-PURGE",
                source_event_id=f"{r.source_event_id}-PURGE",
                numerator=purge_net,
                numerator_unit=r.liquid_unit,
                denominator=r.prepared_liquid_volume,
                denominator_unit=r.liquid_unit,
                **base_kw,
            )
        )
        pkg_obs.append(
            ObservationPair(
                record_id=f"{r.run_id}-PKG",
                source_event_id=f"{r.source_event_id}-PKG",
                numerator=r.packaging_scrap_mass,
                numerator_unit=r.packaging_unit,
                denominator=r.packaging_issued_mass,
                denominator_unit=r.packaging_unit,
                **base_kw,
            )
        )

        if r.financial_authority == FinancialAuthorityStatus.APPROVED and r.currency is not None:
            currencies.add(validate_currency_code(r.currency))
            if r.approved_liquid_unit_cost_per_l is not None:
                has_giveaway_val = True
                with isolated_financial_context():
                    giveaway_val_sum += pos_giveaway * r.approved_liquid_unit_cost_per_l
            if r.approved_packaging_unit_cost_per_kg is not None:
                pkg_kg = auth.convert(
                    r.packaging_scrap_mass, source_unit=r.packaging_unit, target_unit="kg"
                ).converted_value
                has_pkg_val = True
                with isolated_financial_context():
                    pkg_val_sum += pkg_kg * r.approved_packaging_unit_cost_per_kg

    if len(currencies) > 1:
        raise ValueError(f"MIXED_CURRENCIES_IN_BEVERAGE_VALUATION:{sorted(currencies)}")
    curr = next(iter(currencies)) if currencies else None

    common_ctx = dict(
        factory_id=factory_id,
        process="beverage",
        grain="filling_run",
        population_id=population_id,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        expected_count=expected_runs if expected_runs is not None else len(valid_runs),
    )

    return BeverageAnalyticsBundle(
        overfill_giveaway_rate_bev01=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BEV-01"),
            observations=pos_over_obs,
            canonical_numerator_unit="L",
            canonical_denominator_unit="L",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        net_filling_difference_bev01b=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BEV-01B"),
            observations=signed_diff_obs,
            canonical_numerator_unit="L",
            canonical_denominator_unit="L",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            allow_negative_numerator=True,
            unit_authority=auth,
        ),
        underfill_rejection_rate_bev01c=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BEV-01C"),
            observations=underfill_obs,
            canonical_numerator_unit="L",
            canonical_denominator_unit="L",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        purge_spillage_net_loss_rate_bev02=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BEV-02"),
            observations=purge_obs,
            canonical_numerator_unit="L",
            canonical_denominator_unit="L",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        packaging_scrap_rate_bev03=compute_ratio_kpi(
            ctx=_fb_ctx(**common_ctx, metric_id="MET-BEV-03"),
            observations=pkg_obs,
            canonical_numerator_unit="kg",
            canonical_denominator_unit="kg",
            output_unit="%",
            output_quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
            percentage=True,
            unit_authority=auth,
        ),
        rejected_container_count=rej_count,
        overfill_giveaway_valuation_fin04b=(
            CurrencyAmount(
                amount=quantize_currency_amount(giveaway_val_sum, curr),
                currency=curr,
            )
            if has_giveaway_val and curr is not None
            else None
        ),
        packaging_scrap_valuation_fin04c=(
            CurrencyAmount(
                amount=quantize_currency_amount(pkg_val_sum, curr),
                currency=curr,
            )
            if has_pkg_val and curr is not None
            else None
        ),
    )

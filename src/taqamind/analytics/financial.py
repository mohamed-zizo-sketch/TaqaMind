"""Currency, effective-dated financial inputs, FX conversion, and inventory valuation."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .contracts import FinancialAuthorityStatus, ResultAvailability, ensure_valid_model
from .numeric import (
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    quantize_currency_amount,
    validate_currency_code,
)
from .units import AnalyticsUnitAuthority, DensitySpec, FabricConversionSpec


class ValuationMethod(StrEnum):
    """Explicit inventory and material cost valuation conventions."""

    FIFO = "FIFO"
    WEIGHTED_AVG_MOVING = "WEIGHTED_AVG_MOVING"
    WEIGHTED_AVG_PERIODIC = "WEIGHTED_AVG_PERIODIC"
    STANDARD = "STANDARD"


class PriceBasisKind(StrEnum):
    """Financial rate category enforced against effective-date price tables."""

    MATERIAL_UNIT = "material_unit"
    RECOVERY_UNIT = "recovery_unit"
    DISPOSAL_RATE = "disposal_rate"
    REWORK_RATE = "rework_rate"
    DOWNGRADE_REVENUE_LOSS = "downgrade_revenue_loss"
    DOWNGRADE_CM_LOSS = "downgrade_cm_loss"
    STANDARD_UNIT = "standard_unit"


def _require_aware_dt(dt: datetime, label: str) -> datetime:
    if dt.utcoffset() is None:
        raise ValueError(f"TIMESTAMP_MUST_BE_TIMEZONE_AWARE:{label}")
    return dt


class CurrencyAmount(BaseModel):
    """Immutable currency-tagged Decimal monetary value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    amount: Decimal
    currency: str

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=True)

    @field_validator("currency")
    @classmethod
    def _validate_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    def quantized(self) -> CurrencyAmount:
        """Quantize amount to configured currency minor units using ROUND_HALF_UP."""

        valid = ensure_valid_model(self, CurrencyAmount)
        return CurrencyAmount(
            amount=quantize_currency_amount(valid.amount, valid.currency),
            currency=valid.currency,
        )


def sum_currency_amounts(
    amounts: list[CurrencyAmount] | tuple[CurrencyAmount, ...],
) -> CurrencyAmount:
    """Sum homogeneous currency amounts; rejects empty, tampered, or mixed currencies."""

    if not amounts:
        raise ValueError("CANNOT_SUM_EMPTY_CURRENCY_LIST")
    validated = [ensure_valid_model(item, CurrencyAmount) for item in amounts]
    currencies = {item.currency for item in validated}
    if len(currencies) > 1:
        raise ValueError(f"MIXED_CURRENCY_AGGREGATION_FORBIDDEN:{sorted(currencies)}")
    currency = next(iter(currencies))
    with isolated_financial_context():
        total = sum((item.amount for item in validated), Decimal(0))
    return CurrencyAmount(amount=total, currency=currency)


class FXRateSpec(BaseModel):
    """Explicit authorized FX quote with effective window and pair direction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fx_id: str = Field(min_length=1)
    base_currency: str
    quote_currency: str
    rate: Decimal
    effective_start: datetime
    effective_end: datetime
    source_identity: str = Field(min_length=1)
    approval_ref: str = Field(min_length=1)
    policy_version: str = Field(min_length=1)

    @field_validator("base_currency", "quote_currency")
    @classmethod
    def _validate_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @field_validator("rate", mode="before")
    @classmethod
    def _validate_rate(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False, allow_zero=False)

    @model_validator(mode="after")
    def _validate_window_and_pair(self) -> Self:
        _require_aware_dt(self.effective_start, "effective_start")
        _require_aware_dt(self.effective_end, "effective_end")
        if self.effective_start >= self.effective_end:
            raise ValueError("INVALID_FX_EFFECTIVE_WINDOW")
        if self.base_currency == self.quote_currency:
            raise ValueError("IDENTITY_FX_PAIR_UNNECESSARY")
        return self


class FXRateResolution(BaseModel):
    """Truthful FX resolution response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    availability: ResultAvailability
    converted: CurrencyAmount | None = None
    applied_fx_id: str | None = None
    reason_code: str = "OK"


class FXRateBook:
    """Deterministic effective-dated FX registry rejecting ambiguous overlapping windows."""

    def __init__(self, rates: list[FXRateSpec] | tuple[FXRateSpec, ...]) -> None:
        by_pair: dict[tuple[str, str], list[FXRateSpec]] = {}
        seen_ids: set[str] = set()
        for raw_spec in rates:
            spec = ensure_valid_model(raw_spec, FXRateSpec)
            if spec.fx_id in seen_ids:
                raise ValueError(f"DUPLICATE_FX_RATE_ID:{spec.fx_id}")
            seen_ids.add(spec.fx_id)
            pair = (spec.base_currency, spec.quote_currency)
            existing = by_pair.setdefault(pair, [])
            for other in existing:
                if (
                    spec.effective_start < other.effective_end
                    and other.effective_start < spec.effective_end
                ):
                    raise ValueError(
                        f"AMBIGUOUS_OVERLAPPING_FX_WINDOW:{pair}:{spec.fx_id}:{other.fx_id}"
                    )
            existing.append(spec)
        self._by_pair = by_pair

    def convert(
        self,
        amount: CurrencyAmount,
        *,
        target_currency: str,
        at: datetime,
    ) -> FXRateResolution:
        """Convert amount strictly using directed effective FX rate (no inverse guess)."""

        valid_amt = ensure_valid_model(amount, CurrencyAmount)
        _require_aware_dt(at, "at")
        target = validate_currency_code(target_currency)
        if valid_amt.currency == target:
            return FXRateResolution(
                availability=ResultAvailability.AVAILABLE,
                converted=valid_amt,
                reason_code="SAME_CURRENCY_IDENTITY",
            )
        candidates = self._by_pair.get((valid_amt.currency, target), [])
        matches = [r for r in candidates if r.effective_start <= at < r.effective_end]
        if len(matches) > 1:
            return FXRateResolution(
                availability=ResultAvailability.UNAVAILABLE,
                reason_code="AMBIGUOUS_FX_RATES",
            )
        if not matches:
            inv = [
                r
                for r in self._by_pair.get((target, valid_amt.currency), [])
                if r.effective_start <= at < r.effective_end
            ]
            reason = "FX_ORIENTATION_MISMATCH_INVERSE_ONLY" if inv else "MISSING_APPLICABLE_FX_RATE"
            return FXRateResolution(
                availability=ResultAvailability.UNAVAILABLE,
                reason_code=reason,
            )
        fx = matches[0]
        with isolated_financial_context():
            converted_amt = valid_amt.amount * fx.rate
        return FXRateResolution(
            availability=ResultAvailability.AVAILABLE,
            converted=CurrencyAmount(amount=converted_amt, currency=target),
            applied_fx_id=fx.fx_id,
            reason_code="OK",
        )


class EffectivePriceSpec(BaseModel):
    """Scoped effective-dated financial unit price parameter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    price_id: str = Field(min_length=1)
    factory_id: UUID
    accounting_scope: str = Field(min_length=1)
    material_or_scrap_code: str = Field(min_length=1)
    price_kind: PriceBasisKind
    unit_price: Decimal
    currency: str
    denominator_unit: str = Field(min_length=1)
    effective_start: datetime
    effective_end: datetime
    source_identity: str = Field(min_length=1)
    approval_ref: str = Field(min_length=1)
    policy_version: str = Field(min_length=1)
    authority_status: FinancialAuthorityStatus = FinancialAuthorityStatus.APPROVED

    @field_validator("unit_price", mode="before")
    @classmethod
    def _validate_price(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("currency")
    @classmethod
    def _validate_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @model_validator(mode="after")
    def _validate_dates(self) -> Self:
        _require_aware_dt(self.effective_start, "effective_start")
        _require_aware_dt(self.effective_end, "effective_end")
        if self.effective_start >= self.effective_end:
            raise ValueError("INVALID_PRICE_EFFECTIVE_WINDOW")
        if self.authority_status != FinancialAuthorityStatus.APPROVED:
            raise ValueError("EFFECTIVE_PRICE_REQUIRES_APPROVED_AUTHORITY")
        return self


class EffectivePriceResolution(BaseModel):
    """Result of deterministic effective-date price resolution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    availability: ResultAvailability
    spec: EffectivePriceSpec | None = None
    reason_code: str = "OK"


class EffectivePriceBook:
    """Effective-dated financial price resolver forbidding overlaps and nearest-rate guesses."""

    def __init__(self, prices: list[EffectivePriceSpec] | tuple[EffectivePriceSpec, ...]) -> None:
        by_key: dict[tuple[UUID, str, str, PriceBasisKind], list[EffectivePriceSpec]] = {}
        seen_ids: set[str] = set()
        for raw_spec in prices:
            spec = ensure_valid_model(raw_spec, EffectivePriceSpec)
            if spec.price_id in seen_ids:
                raise ValueError(f"DUPLICATE_PRICE_ID:{spec.price_id}")
            seen_ids.add(spec.price_id)
            key = (
                spec.factory_id,
                spec.accounting_scope,
                spec.material_or_scrap_code,
                spec.price_kind,
            )
            bucket = by_key.setdefault(key, [])
            for other in bucket:
                if (
                    spec.effective_start < other.effective_end
                    and other.effective_start < spec.effective_end
                ):
                    raise ValueError(
                        f"AMBIGUOUS_OVERLAPPING_PRICE_WINDOW:{spec.price_id}:{other.price_id}"
                    )
            bucket.append(spec)
        self._by_key = by_key

    def resolve(
        self,
        *,
        factory_id: UUID,
        accounting_scope: str,
        material_or_scrap_code: str,
        price_kind: PriceBasisKind,
        at: datetime,
    ) -> EffectivePriceResolution:
        """Resolve exact price active at timestamp `at`, returning UNAVAILABLE if absent."""

        _require_aware_dt(at, "at")
        key = (factory_id, accounting_scope, material_or_scrap_code, price_kind)
        matches = [
            p for p in self._by_key.get(key, []) if p.effective_start <= at < p.effective_end
        ]
        if len(matches) > 1:
            return EffectivePriceResolution(
                availability=ResultAvailability.UNAVAILABLE,
                reason_code="AMBIGUOUS_EFFECTIVE_PRICE",
            )
        if not matches:
            return EffectivePriceResolution(
                availability=ResultAvailability.UNAVAILABLE,
                reason_code="MISSING_EFFECTIVE_PRICE",
            )
        return EffectivePriceResolution(
            availability=ResultAvailability.AVAILABLE,
            spec=matches[0],
            reason_code="OK",
        )


def value_physical_quantity(
    *,
    quantity: object,
    quantity_unit: str,
    price_spec: EffectivePriceSpec,
    unit_authority: AnalyticsUnitAuthority | None = None,
    density: DensitySpec | None = None,
    fabric_spec: FabricConversionSpec | None = None,
) -> CurrencyAmount:
    """Multiply physical quantity (aligned to price denominator) by Decimal unit price."""

    valid_price = ensure_valid_model(price_spec, EffectivePriceSpec)
    auth = unit_authority or AnalyticsUnitAuthority()
    aligned = auth.convert_to_price_unit(
        quantity,
        quantity_unit=quantity_unit,
        price_denominator_unit=valid_price.denominator_unit,
        density=density,
        fabric_spec=fabric_spec,
    )
    with isolated_financial_context():
        amount = aligned.converted_value * valid_price.unit_price
    return CurrencyAmount(amount=amount, currency=valid_price.currency)


class InventoryCostLayer(BaseModel):
    """Immutable inventory acquisition / opening balance layer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    layer_id: str = Field(min_length=1)
    factory_id: UUID
    material_code: str = Field(min_length=1)
    quantity: Decimal
    unit: str = Field(min_length=1)
    unit_cost: Decimal
    currency: str
    acquired_at: datetime
    source_identity: str = Field(min_length=1)

    @field_validator("quantity", "unit_cost", mode="before")
    @classmethod
    def _validate_nonneg(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("currency")
    @classmethod
    def _validate_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @model_validator(mode="after")
    def _validate_positive_stock(self) -> Self:
        _require_aware_dt(self.acquired_at, "acquired_at")
        if exact_decimal_compare(self.quantity, Decimal(0)) <= 0:
            raise ValueError("INVENTORY_LAYER_QUANTITY_MUST_BE_POSITIVE")
        return self


class CostLayerAllocation(BaseModel):
    """Trace entry linking a consumption issue to its originating cost layer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    layer_id: str
    consumed_quantity: Decimal
    unit: str
    unit_cost: Decimal
    extended_cost: Decimal
    currency: str


class InventoryValuationResult(BaseModel):
    """Portable result of an inventory issue valuation preserving remaining stock trace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    factory_id: UUID
    material_code: str
    valuation_method: ValuationMethod
    issued_quantity: Decimal
    unit: str
    total_cost: CurrencyAmount
    effective_unit_cost: Decimal
    remaining_quantity: Decimal
    remaining_value: CurrencyAmount
    allocations: tuple[CostLayerAllocation, ...]
    consumption_event_id: str


class StandardCostVarianceResult(BaseModel):
    """Price and quantity variance decomposition (MET-FIN-08A/B / C08)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    currency: str
    actual_cost: CurrencyAmount
    standard_cost: CurrencyAmount
    price_variance: CurrencyAmount
    quantity_variance: CurrencyAmount
    total_variance: CurrencyAmount


def compute_standard_cost_variances(
    *,
    actual_quantity: Decimal,
    standard_quantity: Decimal,
    actual_unit_price: Decimal,
    standard_unit_price: Decimal,
    currency: str,
) -> StandardCostVarianceResult:
    """Compute Price Variance (P_act - P_std)*Q_act and Quantity Variance (Q_act - Q_std)*P_std."""

    q_act = parse_financial_decimal(actual_quantity, allow_negative=False)
    q_std = parse_financial_decimal(standard_quantity, allow_negative=False)
    p_act = parse_financial_decimal(actual_unit_price, allow_negative=False)
    p_std = parse_financial_decimal(standard_unit_price, allow_negative=False)
    curr = validate_currency_code(currency)

    with isolated_financial_context():
        act_cost = q_act * p_act
        std_cost = q_std * p_std
        price_var = (p_act - p_std) * q_act
        qty_var = (q_act - q_std) * p_std
        tot_var = act_cost - std_cost

    return StandardCostVarianceResult(
        currency=curr,
        actual_cost=CurrencyAmount(amount=act_cost, currency=curr),
        standard_cost=CurrencyAmount(amount=std_cost, currency=curr),
        price_variance=CurrencyAmount(amount=price_var, currency=curr),
        quantity_variance=CurrencyAmount(amount=qty_var, currency=curr),
        total_variance=CurrencyAmount(amount=tot_var, currency=curr),
    )


class InventoryValuationEngine:
    """Bounded inventory valuation engine (FIFO, Moving/Periodic WAvg, and Standard)."""

    def __init__(self, *, unit_authority: AnalyticsUnitAuthority | None = None) -> None:
        self._unit_authority = unit_authority or AnalyticsUnitAuthority()

    def valuate_issue(
        self,
        *,
        factory_id: UUID,
        material_code: str,
        layers: list[InventoryCostLayer] | tuple[InventoryCostLayer, ...],
        issue_quantity: object,
        issue_unit: str,
        method: ValuationMethod,
        consumption_event_id: str,
        issued_at: datetime,
        standard_unit_cost: Decimal | None = None,
    ) -> InventoryValuationResult:
        """Compute inventory consumption valuation and remaining layer balances cleanly."""

        _require_aware_dt(issued_at, "issued_at")
        if not isinstance(consumption_event_id, str) or not consumption_event_id.strip():
            raise ValueError("CONSUMPTION_EVENT_ID_REQUIRED")
        if not layers:
            raise ValueError("INSUFFICIENT_INVENTORY_STOCK:no_layers")

        seen_layer_ids: set[str] = set()
        normalized_layers: list[tuple[InventoryCostLayer, Decimal, Decimal]] = []
        currencies: set[str] = set()

        for raw_layer in layers:
            layer = ensure_valid_model(raw_layer, InventoryCostLayer)
            if layer.layer_id in seen_layer_ids:
                raise ValueError(f"DUPLICATE_INVENTORY_LAYER_ID:{layer.layer_id}")
            seen_layer_ids.add(layer.layer_id)
            if layer.factory_id != factory_id:
                raise ValueError("CROSS_FACTORY_INVENTORY_LAYER_FORBIDDEN")
            if layer.material_code != material_code:
                raise ValueError("MATERIAL_CODE_MISMATCH_IN_VALUATION")
            currencies.add(layer.currency)
            if len(currencies) > 1:
                raise ValueError(f"MIXED_CURRENCY_INVENTORY_LAYERS:{sorted(currencies)}")

            qty_conv = self._unit_authority.convert(
                layer.quantity,
                source_unit=layer.unit,
                target_unit=issue_unit,
            )
            with isolated_financial_context():
                # Scale unit_cost inversely to conversion factor so qty * unit_cost is invariant.
                unit_cost_in_issue = layer.unit_cost / qty_conv.conversion_factor
            normalized_layers.append((layer, qty_conv.converted_value, unit_cost_in_issue))

        currency = next(iter(currencies))
        req_qty = parse_financial_decimal(issue_quantity, allow_negative=False, allow_zero=False)

        with isolated_financial_context():
            total_avail_qty = sum((q for _, q, _ in normalized_layers), Decimal(0))
            if exact_decimal_compare(total_avail_qty, req_qty) < 0:
                raise ValueError("INSUFFICIENT_INVENTORY_STOCK")
            total_pool_val = sum((q * uc for _, q, uc in normalized_layers), Decimal(0))

        allocations: list[CostLayerAllocation] = []

        if method == ValuationMethod.FIFO:
            ordered = sorted(
                normalized_layers, key=lambda item: (item[0].acquired_at, item[0].layer_id)
            )
            eligible_fifo = [item for item in ordered if item[0].acquired_at <= issued_at]
            with isolated_financial_context():
                fifo_elig_qty = sum((q for _, q, _ in eligible_fifo), Decimal(0))
            if exact_decimal_compare(fifo_elig_qty, req_qty) < 0:
                raise ValueError("INSUFFICIENT_INVENTORY_STOCK_AS_OF_ISSUE_TIME")

            needed = req_qty
            total_issue_val = Decimal(0)
            for layer, avail_qty, unit_cost in eligible_fifo:
                if exact_decimal_compare(needed, Decimal(0)) <= 0:
                    break
                take = avail_qty if exact_decimal_compare(avail_qty, needed) <= 0 else needed
                with isolated_financial_context():
                    ext = take * unit_cost
                    total_issue_val += ext
                    needed -= take
                allocations.append(
                    CostLayerAllocation(
                        layer_id=layer.layer_id,
                        consumed_quantity=take,
                        unit=issue_unit,
                        unit_cost=unit_cost,
                        extended_cost=ext,
                        currency=currency,
                    )
                )
            with isolated_financial_context():
                rem_qty = total_avail_qty - req_qty
                rem_val = total_pool_val - total_issue_val
                eff_uc = total_issue_val / req_qty

        elif method in {
            ValuationMethod.WEIGHTED_AVG_MOVING,
            ValuationMethod.WEIGHTED_AVG_PERIODIC,
        }:
            if method == ValuationMethod.WEIGHTED_AVG_MOVING:
                eligible = [item for item in normalized_layers if item[0].acquired_at <= issued_at]
                with isolated_financial_context():
                    elig_qty = sum((q for _, q, _ in eligible), Decimal(0))
                    elig_val = sum((q * uc for _, q, uc in eligible), Decimal(0))
                if exact_decimal_compare(elig_qty, req_qty) < 0:
                    raise ValueError("INSUFFICIENT_INVENTORY_STOCK_AS_OF_ISSUE_TIME")
            else:
                eligible = normalized_layers
                elig_qty = total_avail_qty
                elig_val = total_pool_val

            with isolated_financial_context():
                eff_uc = elig_val / elig_qty
                total_issue_val = req_qty * eff_uc
                rem_qty = total_avail_qty - req_qty
                rem_val = total_pool_val - total_issue_val
                for layer, q, _ in eligible:
                    proportion = q / elig_qty
                    take = req_qty * proportion
                    allocations.append(
                        CostLayerAllocation(
                            layer_id=layer.layer_id,
                            consumed_quantity=take,
                            unit=issue_unit,
                            unit_cost=eff_uc,
                            extended_cost=take * eff_uc,
                            currency=currency,
                        )
                    )

        elif method == ValuationMethod.STANDARD:
            if standard_unit_cost is None:
                raise ValueError("STANDARD_UNIT_COST_REQUIRED")
            std_uc = parse_financial_decimal(standard_unit_cost, allow_negative=False)
            with isolated_financial_context():
                eff_uc = std_uc
                total_issue_val = req_qty * std_uc
                rem_qty = total_avail_qty - req_qty
                rem_val = total_pool_val - total_issue_val
            allocations.append(
                CostLayerAllocation(
                    layer_id="STANDARD_COST_SCHEDULE",
                    consumed_quantity=req_qty,
                    unit=issue_unit,
                    unit_cost=std_uc,
                    extended_cost=total_issue_val,
                    currency=currency,
                )
            )
        else:
            raise ValueError(f"UNSUPPORTED_VALUATION_METHOD:{method}")

        return InventoryValuationResult(
            factory_id=factory_id,
            material_code=material_code,
            valuation_method=method,
            issued_quantity=req_qty,
            unit=issue_unit,
            total_cost=CurrencyAmount(amount=total_issue_val, currency=currency),
            effective_unit_cost=eff_uc,
            remaining_quantity=rem_qty,
            remaining_value=CurrencyAmount(amount=rem_val, currency=currency),
            allocations=tuple(allocations),
            consumption_event_id=consumption_event_id,
        )

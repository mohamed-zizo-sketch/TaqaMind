"""Physical quantity kind & unit conversion authority wrapping Core UnitConverter."""

from __future__ import annotations

from decimal import Decimal
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from taqamind.core.mapping.unit_conversion import (
    IncompatibleUnitError,
    UnitConversion,
    UnitConverter,
    UnknownUnitError,
)

from .contracts import QuantityKind, ensure_valid_model
from .numeric import (
    admit_physical_to_decimal,
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
)

_CORE_DIMENSION_TO_KIND: MappingProxyType[str, QuantityKind] = MappingProxyType(
    {
        "mass": QuantityKind.MASS,
        "length": QuantityKind.LENGTH,
        "area": QuantityKind.AREA,
        "volume": QuantityKind.VOLUME,
        "energy": QuantityKind.ELECTRICAL_ENERGY,
        "power": QuantityKind.POWER,
        "time": QuantityKind.TIME,
        "dimensionless_ratio": QuantityKind.DIMENSIONLESS_RATIO,
        "standard_gas_volume": QuantityKind.STANDARD_GAS_VOLUME,
        "velocity": QuantityKind.VELOCITY,
        "yarn_linear_density": QuantityKind.YARN_LINEAR_DENSITY,
        "english_cotton_count": QuantityKind.ENGLISH_COTTON_COUNT,
        "heat_count": QuantityKind.COUNT,
        "strand_count": QuantityKind.COUNT,
        "billet_count": QuantityKind.COUNT,
    }
)

_THERMAL_ENERGY_UNITS: MappingProxyType[str, Decimal] = MappingProxyType(
    {
        "MJ": Decimal("1"),
        "kJ": Decimal("0.001"),
        "GJ": Decimal("1000"),
    }
)

_COUNT_UNITS: frozenset[str] = frozenset({"count", "unit", "units", "cycle", "cycles", "batch"})


class DensitySpec(BaseModel):
    """Authorized mass-per-volume density required for volume <-> mass conversion."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    density_kg_per_l: Decimal = Field(gt=Decimal(0))
    source_authority: str = Field(min_length=1)

    @field_validator("density_kg_per_l", mode="before")
    @classmethod
    def _validate_density(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False, allow_zero=False)


class FabricConversionSpec(BaseModel):
    """Confirmed Textile specification required before length <-> mass conversion."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fabric_state: Literal["grey", "finished"]
    width_m: Decimal = Field(gt=Decimal(0))
    gsm_g_per_m2: Decimal = Field(gt=Decimal(0))
    approval_ref: str = Field(min_length=1)

    @field_validator("width_m", "gsm_g_per_m2", mode="before")
    @classmethod
    def _validate_dims(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False, allow_zero=False)


class UnitConversionProvenance(BaseModel):
    """Immutable provenance record emitted on every admitted physical unit conversion."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_unit: str
    target_unit: str
    quantity_kind: QuantityKind
    raw_value: Decimal
    converted_value: Decimal
    conversion_factor: Decimal
    conversion_mechanism: str


class AnalyticsUnitAuthority:
    """Shared BA unit authority reusing Core UnitConverter without mutating Core rules."""

    def __init__(
        self, *, profile: Literal["baseline", "iron", "food", "textile"] = "baseline"
    ) -> None:
        self._profile = profile
        self._converter = UnitConverter(
            iron_measurements=(profile == "iron"),
            food_measurements=(profile == "food"),
            textile_measurements=(profile == "textile"),
        )

    @property
    def rules_sha256(self) -> str:
        """Return Core UnitConverter canonical rule hash for configured profile."""

        return self._converter.effective_rules_sha256()

    def classify_unit(self, unit: str) -> tuple[str, QuantityKind]:
        """Resolve canonical unit symbol and QuantityKind (thermal vs electrical disjoint)."""

        if not isinstance(unit, str):
            raise UnknownUnitError("Unit must be a non-empty string.")
        cleaned = unit.strip()
        if not cleaned:
            raise UnknownUnitError("Unit cannot be empty.")
        if cleaned in _THERMAL_ENERGY_UNITS:
            return cleaned, QuantityKind.THERMAL_ENERGY
        if cleaned in _COUNT_UNITS:
            return cleaned, QuantityKind.COUNT
        if cleaned == "ratio":
            return "ratio", QuantityKind.DIMENSIONLESS_RATIO
        if cleaned == "%":
            return "%", QuantityKind.DIMENSIONLESS_RATIO

        conv: UnitConversion = self._converter.resolve(source_unit=cleaned, canonical_unit=cleaned)
        qkind = _CORE_DIMENSION_TO_KIND.get(conv.dimension)
        if qkind is None:
            raise UnknownUnitError(
                f"Unsupported BA unit dimension: '{conv.dimension}' for '{unit}'."
            )
        return conv.canonical_unit, qkind

    def convert(
        self,
        value: object,
        *,
        source_unit: str,
        target_unit: str,
        density: DensitySpec | None = None,
        fabric_spec: FabricConversionSpec | None = None,
    ) -> UnitConversionProvenance:
        """Convert physical quantity cleanly, enforcing dimension & prerequisite guards."""

        if density is not None:
            density = ensure_valid_model(density, DensitySpec)
        if fabric_spec is not None:
            fabric_spec = ensure_valid_model(fabric_spec, FabricConversionSpec)

        raw_dec = admit_physical_to_decimal(value, allow_negative=True)
        src_sym, src_kind = self.classify_unit(source_unit)
        tgt_sym, tgt_kind = self.classify_unit(target_unit)

        if src_kind == tgt_kind == QuantityKind.THERMAL_ENERGY:
            with isolated_financial_context():
                factor = _THERMAL_ENERGY_UNITS[src_sym] / _THERMAL_ENERGY_UNITS[tgt_sym]
                out = raw_dec * factor
            return UnitConversionProvenance(
                source_unit=src_sym,
                target_unit=tgt_sym,
                quantity_kind=QuantityKind.THERMAL_ENERGY,
                raw_value=raw_dec,
                converted_value=out,
                conversion_factor=factor,
                conversion_mechanism="thermal_energy_table",
            )

        if src_kind == tgt_kind == QuantityKind.COUNT:
            if src_sym != tgt_sym:
                raise IncompatibleUnitError(
                    f"Cannot convert count unit '{src_sym}' to '{tgt_sym}'."
                )
            return UnitConversionProvenance(
                source_unit=src_sym,
                target_unit=tgt_sym,
                quantity_kind=QuantityKind.COUNT,
                raw_value=raw_dec,
                converted_value=raw_dec,
                conversion_factor=Decimal(1),
                conversion_mechanism="identity_count",
            )

        if {src_kind, tgt_kind} == {QuantityKind.VOLUME, QuantityKind.MASS}:
            if density is None:
                raise IncompatibleUnitError(
                    f"Cannot convert '{src_sym}' ({src_kind.value}) to '{tgt_sym}' "
                    f"({tgt_kind.value}) without an authorized DensitySpec."
                )
            with isolated_financial_context():
                if src_kind == QuantityKind.VOLUME:
                    liters = self.convert(
                        raw_dec, source_unit=src_sym, target_unit="L"
                    ).converted_value
                    kg_val = liters * density.density_kg_per_l
                    tgt_val = self.convert(
                        kg_val, source_unit="kg", target_unit=tgt_sym
                    ).converted_value
                else:
                    kg_val = self.convert(
                        raw_dec, source_unit=src_sym, target_unit="kg"
                    ).converted_value
                    liters = kg_val / density.density_kg_per_l
                    tgt_val = self.convert(
                        liters, source_unit="L", target_unit=tgt_sym
                    ).converted_value
                eff_factor = Decimal(0) if raw_dec.is_zero() else tgt_val / raw_dec
            return UnitConversionProvenance(
                source_unit=src_sym,
                target_unit=tgt_sym,
                quantity_kind=tgt_kind,
                raw_value=raw_dec,
                converted_value=tgt_val,
                conversion_factor=eff_factor,
                conversion_mechanism=f"density_gated:{density.source_authority}",
            )

        if {src_kind, tgt_kind} == {QuantityKind.LENGTH, QuantityKind.MASS}:
            if fabric_spec is None:
                raise IncompatibleUnitError(
                    f"Cannot convert length '{src_sym}' to mass '{tgt_sym}' without confirmed "
                    "FabricConversionSpec (fabric_state, width_m, gsm_g_per_m2)."
                )
            with isolated_financial_context():
                kg_per_m = (fabric_spec.width_m * fabric_spec.gsm_g_per_m2) / Decimal(1000)
                if exact_decimal_compare(kg_per_m, Decimal(0)) <= 0:
                    raise IncompatibleUnitError("INVALID_FABRIC_CONVERSION_FACTOR")
                if src_kind == QuantityKind.LENGTH:
                    meters = self.convert(
                        raw_dec, source_unit=src_sym, target_unit="m"
                    ).converted_value
                    kg_val = meters * kg_per_m
                    tgt_val = self.convert(
                        kg_val, source_unit="kg", target_unit=tgt_sym
                    ).converted_value
                else:
                    kg_val = self.convert(
                        raw_dec, source_unit=src_sym, target_unit="kg"
                    ).converted_value
                    meters = kg_val / kg_per_m
                    tgt_val = self.convert(
                        meters, source_unit="m", target_unit=tgt_sym
                    ).converted_value
                eff_factor = Decimal(0) if raw_dec.is_zero() else tgt_val / raw_dec
            return UnitConversionProvenance(
                source_unit=src_sym,
                target_unit=tgt_sym,
                quantity_kind=tgt_kind,
                raw_value=raw_dec,
                converted_value=tgt_val,
                conversion_factor=eff_factor,
                conversion_mechanism=f"fabric_gsm:{fabric_spec.fabric_state}:{fabric_spec.approval_ref}",
            )

        if src_kind != tgt_kind:
            raise IncompatibleUnitError(
                f"Cannot convert '{src_sym}' ({src_kind.value}) to '{tgt_sym}' ({tgt_kind.value})."
            )

        if src_kind == QuantityKind.DIMENSIONLESS_RATIO:
            scale_map = {"%": Decimal("0.01"), "ratio": Decimal("1")}
            with isolated_financial_context():
                factor = scale_map[src_sym] / scale_map[tgt_sym]
                out = raw_dec * factor
            return UnitConversionProvenance(
                source_unit=src_sym,
                target_unit=tgt_sym,
                quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
                raw_value=raw_dec,
                converted_value=out,
                conversion_factor=factor,
                conversion_mechanism="dimensionless_ratio_scale",
            )

        core_conv = self._converter.resolve(source_unit=src_sym, canonical_unit=tgt_sym)
        if core_conv.reciprocal:
            raise IncompatibleUnitError(
                f"Reciprocal conversion '{src_sym}'->'{tgt_sym}' requires explicit helper."
            )
        with isolated_financial_context():
            scale_dec = admit_physical_to_decimal(core_conv.scale)
            offset_dec = admit_physical_to_decimal(core_conv.offset)
            out = (raw_dec * scale_dec) + offset_dec
        return UnitConversionProvenance(
            source_unit=src_sym,
            target_unit=tgt_sym,
            quantity_kind=tgt_kind,
            raw_value=raw_dec,
            converted_value=out,
            conversion_factor=scale_dec,
            conversion_mechanism=f"core_unit_converter:{self._profile}",
        )

    def convert_to_price_unit(
        self,
        quantity: object,
        *,
        quantity_unit: str,
        price_denominator_unit: str,
        density: DensitySpec | None = None,
        fabric_spec: FabricConversionSpec | None = None,
    ) -> UnitConversionProvenance:
        """Align physical quantity unit to monetary unit-price denominator prior to valuation."""

        return self.convert(
            quantity,
            source_unit=quantity_unit,
            target_unit=price_denominator_unit,
            density=density,
            fabric_spec=fabric_spec,
        )

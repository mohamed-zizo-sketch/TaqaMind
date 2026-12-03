"""Deterministic and domain-independent industrial unit conversions."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from types import MappingProxyType

import numpy as np
import pandas as pd


class UnitConversionError(ValueError):
    """Base error for invalid unit conversions."""


class UnknownUnitError(UnitConversionError):
    """Raised when a unit is not supported."""


class IncompatibleUnitError(UnitConversionError):
    """Raised when units belong to different dimensions."""


class InvalidConversionValueError(UnitConversionError):
    """Raised when values cannot be converted safely."""


@dataclass(frozen=True, slots=True)
class UnitDefinition:
    """Definition of a unit relative to its base unit."""

    symbol: str
    dimension: str
    scale: float
    offset: float = 0.0


_UNIT_DEFINITIONS = MappingProxyType(
    {
        # Mass — base: kg
        "g": UnitDefinition("g", "mass", 0.001),
        "kg": UnitDefinition("kg", "mass", 1.0),
        "t": UnitDefinition("t", "mass", 1000.0),
        # Length — base: m
        "mm": UnitDefinition("mm", "length", 0.001),
        "cm": UnitDefinition("cm", "length", 0.01),
        "m": UnitDefinition("m", "length", 1.0),
        "km": UnitDefinition("km", "length", 1000.0),
        # Area — base: m2
        "mm2": UnitDefinition("mm2", "area", 0.000001),
        "cm2": UnitDefinition("cm2", "area", 0.0001),
        "m2": UnitDefinition("m2", "area", 1.0),
        # Volume — base: L
        "mL": UnitDefinition("mL", "volume", 0.001),
        "L": UnitDefinition("L", "volume", 1.0),
        "m3": UnitDefinition("m3", "volume", 1000.0),
        # Energy — base: kWh
        "Wh": UnitDefinition("Wh", "energy", 0.001),
        "kWh": UnitDefinition("kWh", "energy", 1.0),
        "MWh": UnitDefinition("MWh", "energy", 1000.0),
        # Power — base: kW
        "mW": UnitDefinition("mW", "power", 0.000001),
        "W": UnitDefinition("W", "power", 0.001),
        "kW": UnitDefinition("kW", "power", 1.0),
        "MW": UnitDefinition("MW", "power", 1000.0),
        # Time — base: s
        "ms": UnitDefinition("ms", "time", 0.001),
        "s": UnitDefinition("s", "time", 1.0),
        "min": UnitDefinition("min", "time", 60.0),
        "h": UnitDefinition("h", "time", 3600.0),
        # Pressure — base: Pa
        "Pa": UnitDefinition("Pa", "pressure", 1.0),
        "kPa": UnitDefinition("kPa", "pressure", 1000.0),
        "MPa": UnitDefinition("MPa", "pressure", 1000000.0),
        "bar": UnitDefinition("bar", "pressure", 100000.0),
        # Absolute temperature — base: K
        "K": UnitDefinition("K", "temperature", 1.0),
        "degC": UnitDefinition("degC", "temperature", 1.0, 273.15),
        "degF": UnitDefinition(
            "degF",
            "temperature",
            5.0 / 9.0,
            273.15 - 32.0 * (5.0 / 9.0),
        ),
    }
)


_FOOD_UNITS = MappingProxyType({"hL": UnitDefinition("hL", "volume", 100.0)})
_FOOD_ALIASES = MappingProxyType({"hl": "hL", "ton": "t", "hr": "h", "C": "degC"})
_FOOD_MISSING_MEASUREMENT_TOKENS = frozenset({"", "na", "n/a", "null", "none", "nan"})


_UNIT_ALIASES = MappingProxyType(
    {
        "gram": "g",
        "grams": "g",
        "kilogram": "kg",
        "kilograms": "kg",
        "tonne": "t",
        "metric_ton": "t",
        "metric ton": "t",
        "mm²": "mm2",
        "cm²": "cm2",
        "m²": "m2",
        "m³": "m3",
        "ml": "mL",
        "l": "L",
        "liter": "L",
        "litre": "L",
        "second": "s",
        "seconds": "s",
        "minute": "min",
        "minutes": "min",
        "hour": "h",
        "hours": "h",
        "°C": "degC",
        "Celsius": "degC",
        "°F": "degF",
        "Fahrenheit": "degF",
        "Kelvin": "K",
    }
)


# These rules are available only to an explicitly configured measurement profile.
_TEXTILE_UNITS = MappingProxyType(
    {
        "yd": UnitDefinition("yd", "length", 0.9144),
        "in": UnitDefinition("in", "length", 0.0254),
        "CPI": UnitDefinition("CPI", "course_density", 1.0),
        "CPC": UnitDefinition("CPC", "course_density", 2.54),
        "WPI": UnitDefinition("WPI", "wale_density", 1.0),
        "WPC": UnitDefinition("WPC", "wale_density", 2.54),
        "Ne": UnitDefinition("Ne", "english_cotton_count", 1.0),
        "tex": UnitDefinition("tex", "yarn_linear_density", 1.0),
    }
)
# Iron profile units/aliases are enabled only when iron_measurements=True.
_IRON_UNITS = MappingProxyType(
    {
        "%": UnitDefinition("%", "dimensionless_ratio", 0.01),
        "ratio": UnitDefinition("ratio", "dimensionless_ratio", 1.0),
        "Nm3": UnitDefinition("Nm3", "standard_gas_volume", 1.0),
        "m/s": UnitDefinition("m/s", "velocity", 1.0),
        "heats": UnitDefinition("heats", "heat_count", 1.0),
        "strands": UnitDefinition("strands", "strand_count", 1.0),
        "billets": UnitDefinition("billets", "billet_count", 1.0),
    }
)
_IRON_ALIASES = MappingProxyType(
    {
        "ton": "t",
        "tons": "t",
        "mt": "t",
        "metric_tons": "t",
        "tonnes": "t",
        "degc": "degC",
        "c": "degC",
        "celsius": "degC",
        "kwh": "kWh",
        "mwh": "MWh",
        "kw": "kW",
        "mw": "MW",
        "nm3": "Nm3",
        "%": "%",
        "pct": "%",
        "percent": "%",
        "ratio": "ratio",
        "hr": "h",
        "sec": "s",
        "heats": "heats",
        "strands": "strands",
        "billets": "billets",
        "m/s": "m/s",
        "mps": "m/s",
    }
)
_COTTON_COUNT_FACTOR = 590.5
_DECIMAL_MEASUREMENT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_TEMPORAL_SCALARS = (
    date,
    datetime,
    timedelta,
    pd.Timestamp,
    pd.Timedelta,
    np.datetime64,
    np.timedelta64,
)


@dataclass(frozen=True, slots=True)
class UnitConversion:
    """Resolved affine conversion between compatible units."""

    source_unit: str
    canonical_unit: str
    dimension: str
    scale: float
    offset: float
    reciprocal: bool = False

    @property
    def is_identity(self) -> bool:
        """Return whether numeric transformation is unnecessary."""

        return not self.reciprocal and self.scale == 1.0 and self.offset == 0.0


class UnitConverter:
    """Resolve and execute explicitly supported unit conversions."""

    VERSION = "1.1.0"

    def __init__(
        self,
        *,
        textile_measurements: bool = False,
        iron_measurements: bool = False,
        food_measurements: bool = False,
    ) -> None:
        if type(textile_measurements) is not bool:
            raise ValueError("Textile unit profile must be explicitly enabled with a boolean.")
        if type(iron_measurements) is not bool:
            raise ValueError("Iron unit profile must be explicitly enabled with a boolean.")
        if type(food_measurements) is not bool:
            raise ValueError("Food unit profile must be explicitly enabled with a boolean.")
        if sum((textile_measurements, iron_measurements, food_measurements)) > 1:
            raise ValueError("Measurement profiles are mutually exclusive.")
        self.__textile_measurements = textile_measurements
        self.__iron_measurements = iron_measurements
        self.__food_measurements = food_measurements

    @property
    def _textile_measurements(self) -> bool:
        """Return the profile selected when this converter was constructed."""
        return self.__textile_measurements

    @property
    def _iron_measurements(self) -> bool:
        """Return whether the Iron measurement profile was enabled at construction."""
        return self.__iron_measurements

    @property
    def _food_measurements(self) -> bool:
        return self.__food_measurements

    def _definitions(self) -> dict[str, UnitDefinition]:
        if (
            type(self._textile_measurements) is not bool
            or type(self._iron_measurements) is not bool
            or type(self._food_measurements) is not bool
        ):
            raise ValueError("Invalid runtime unit profile.")
        extra: dict[str, UnitDefinition] = {}
        if self._textile_measurements:
            extra = dict(_TEXTILE_UNITS)
        elif self._iron_measurements:
            extra = dict(_IRON_UNITS)
        elif self._food_measurements:
            extra = dict(_FOOD_UNITS)
        return dict(_UNIT_DEFINITIONS) | extra

    @classmethod
    def rules_sha256(cls) -> str:
        """Compute the unchanged canonical identity of the baseline unit rules."""
        return cls().effective_rules_sha256()

    def effective_rules_sha256(self) -> str:
        """Compute canonical SHA-256 over the configured unit profile."""
        payload: dict[str, object] = {
            "version": self.VERSION,
            "definitions": {k: asdict(v) for k, v in sorted(self._definitions().items())},
            "aliases": dict(sorted(_UNIT_ALIASES.items())),
        }
        if self._textile_measurements:
            payload["english_cotton_count_to_tex"] = {
                "operation": "reciprocal",
                "factor": _COTTON_COUNT_FACTOR,
            }
            payload["numeric_policy"] = "textile_decimal_and_signed_int64_v1"
        elif self._iron_measurements:
            payload["iron_aliases"] = dict(sorted(_IRON_ALIASES.items()))
            payload["numeric_policy"] = "iron_physical_strict_v1"
        elif self._food_measurements:
            payload["food_aliases"] = dict(sorted(_FOOD_ALIASES.items()))
            payload["food_missing_measurement_tokens"] = sorted(_FOOD_MISSING_MEASUREMENT_TOKENS)
            payload["numeric_policy"] = "food_physical_strict_v2"
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @staticmethod
    def normalize_unit(unit: str) -> str:
        """Normalize one unit against the baseline profile."""
        return UnitConverter()._normalize_effective_unit(unit)

    def _normalize_effective_unit(self, unit: str) -> str:
        """Normalize explicitly registered aliases without case folding baseline symbols."""

        cleaned = unit.strip()

        if not cleaned:
            raise UnknownUnitError("Unit cannot be empty.")

        normalized = _UNIT_ALIASES.get(cleaned, cleaned)
        if self._iron_measurements and normalized not in self._definitions():
            normalized = _IRON_ALIASES.get(cleaned.casefold(), normalized)
        elif self._food_measurements:
            normalized = _FOOD_ALIASES.get(cleaned, normalized)

        if normalized not in self._definitions():
            raise UnknownUnitError(f"Unsupported or ambiguous unit: '{unit}'.")

        return normalized

    def resolve(
        self,
        *,
        source_unit: str,
        canonical_unit: str,
    ) -> UnitConversion:
        """Resolve a compatible unit conversion."""

        source_symbol = self._normalize_effective_unit(source_unit)
        canonical_symbol = self._normalize_effective_unit(canonical_unit)

        definitions = self._definitions()
        source = definitions[source_symbol]
        target = definitions[canonical_symbol]
        if (source_symbol, canonical_symbol) == ("Ne", "tex"):
            return UnitConversion(
                source_symbol,
                canonical_symbol,
                target.dimension,
                _COTTON_COUNT_FACTOR,
                0.0,
                reciprocal=True,
            )

        if source.dimension != target.dimension:
            raise IncompatibleUnitError(
                f"Cannot convert '{source_unit}' ({source.dimension}) "
                f"to '{canonical_unit}' ({target.dimension})."
            )

        return UnitConversion(
            source_unit=source_symbol,
            canonical_unit=canonical_symbol,
            dimension=source.dimension,
            scale=source.scale / target.scale,
            offset=(source.offset - target.offset) / target.scale,
        )

    def convert_series(
        self,
        series: pd.Series,
        *,
        source_unit: str,
        canonical_unit: str,
    ) -> pd.Series:
        """Convert numeric values while preserving missing values and index."""

        conversion = self.resolve(
            source_unit=source_unit,
            canonical_unit=canonical_unit,
        )

        if self._food_measurements:
            series = series.mask(
                series.map(
                    lambda value: (
                        isinstance(value, str)
                        and value.strip().casefold() in _FOOD_MISSING_MEASUREMENT_TOKENS
                    )
                )
            )
        missing_mask = series.isna()
        observed = series.loc[~missing_mask]

        boolean_mask = observed.map(lambda value: isinstance(value, (bool, np.bool_)))

        if bool(boolean_mask.any()):
            raise InvalidConversionValueError(
                "Boolean values cannot be converted as numeric measurements."
            )

        if self._iron_measurements or self._food_measurements:
            if pd.api.types.is_complex_dtype(series.dtype):
                raise InvalidConversionValueError(
                    "Complex numbers cannot be converted as physical unit measurements."
                )
            non_scalar_mask = observed.map(
                lambda value: (
                    isinstance(value, (complex, *_TEMPORAL_SCALARS))
                    or not pd.api.types.is_scalar(value)
                )
            )
            if bool(non_scalar_mask.any()):
                raise InvalidConversionValueError(
                    "Temporal, complex, or non-scalar values cannot be converted as numeric units."
                )

        try:
            numeric = pd.to_numeric(series, errors="coerce")
        except OverflowError as exc:
            if not self._food_measurements:
                raise
            raise InvalidConversionValueError(
                "Food unit conversion received a measurement outside the numeric range."
            ) from exc

        invalid_mask = ~missing_mask & numeric.isna()

        if bool(invalid_mask.any()):
            raise InvalidConversionValueError("Unit conversion received non-numeric values.")

        values = numeric.to_numpy(dtype=float, na_value=np.nan)

        if bool(np.isinf(values).any()):
            raise InvalidConversionValueError("Unit conversion received non-finite values.")

        if self._textile_measurements or self._iron_measurements or self._food_measurements:
            zeros = series.loc[(~missing_mask & numeric.eq(0)).fillna(False)]
            for value in zeros:
                try:
                    original = Decimal(str(value))
                except (InvalidOperation, ValueError) as exc:
                    raise InvalidConversionValueError("Invalid zero-valued measurement.") from exc
                if original != 0:
                    raise InvalidConversionValueError("Unit source underflowed to zero.")

        if conversion.reciprocal and bool((values[~missing_mask.to_numpy()] <= 0.0).any()):
            raise InvalidConversionValueError("English cotton count must be strictly positive.")
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            converted = (
                conversion.scale / values
                if conversion.reciprocal
                else values * conversion.scale + conversion.offset
            )
        if (
            self._textile_measurements or self._iron_measurements or self._food_measurements
        ) and bool(((values != 0.0) & (converted == 0.0)).any()):
            raise InvalidConversionValueError("Unit conversion underflowed to zero.")

        if bool((~np.isfinite(converted) & ~missing_mask.to_numpy()).any()):
            raise InvalidConversionValueError("Unit conversion produced non-finite values.")

        return pd.Series(
            converted,
            index=series.index,
            name=series.name,
        )

    def convert_integer_series(
        self,
        series: pd.Series,
        *,
        source_unit: str,
        canonical_unit: str,
    ) -> pd.Series:
        """Convert to nullable integers without rounding fractional results."""
        conversion = self.resolve(source_unit=source_unit, canonical_unit=canonical_unit)

        def coefficients(symbol: str) -> tuple[Fraction, Fraction]:
            if symbol == "degF":
                return Fraction(5, 9), Fraction("273.15") - 32 * Fraction(5, 9)
            definition = self._definitions()[symbol]
            return Fraction(str(definition.scale)), Fraction(str(definition.offset))

        if conversion.reciprocal:
            raise InvalidConversionValueError(
                "English cotton count requires a decimal tex feature."
            )
        source_scale, source_offset = coefficients(conversion.source_unit)
        target_scale, target_offset = coefficients(conversion.canonical_unit)
        strict_measurements = (
            self._textile_measurements or self._iron_measurements or self._food_measurements
        )
        output = []
        for value in series:
            if strict_measurements and not pd.api.types.is_scalar(value):
                raise InvalidConversionValueError("Integer measurement must be a scalar.")
            if pd.isna(value):
                output.append(pd.NA)
                continue
            if isinstance(value, (bool, np.bool_)):
                raise InvalidConversionValueError("Boolean measurement is not numeric.")
            token = str(value).strip()
            if strict_measurements:
                if isinstance(value, (float, np.floating)):
                    precision = np.finfo(type(value)).nmant + 1
                    if not np.isfinite(value) or abs(value) >= 2**precision:
                        raise InvalidConversionValueError(
                            "Integer source float precision cannot be verified."
                        )
                if not _DECIMAL_MEASUREMENT.fullmatch(token):
                    raise InvalidConversionValueError("Invalid decimal integer measurement.")
            try:
                number = Decimal(token)
            except (InvalidOperation, ValueError) as exc:
                raise InvalidConversionValueError("Invalid integer measurement.") from exc
            if not number.is_finite():
                raise InvalidConversionValueError("Non-finite integer measurement.")
            # Conservative bounds also prevent huge rational allocations.
            if (not strict_measurements and number.copy_abs() >= 2**53) or abs(
                number.as_tuple().exponent
            ) > 100:
                raise InvalidConversionValueError(
                    "Integer source exceeds supported precision range."
                )
            result = (
                Fraction(number) * source_scale + source_offset - target_offset
            ) / target_scale
            if result.denominator != 1:
                raise InvalidConversionValueError("Unit conversion produced fractional values.")
            if strict_measurements and not -(2**63) <= result <= 2**63 - 1:
                raise InvalidConversionValueError("Integer result exceeds signed 64-bit bounds.")
            if not strict_measurements and abs(result) >= 2**53:
                raise InvalidConversionValueError(
                    "Integer result exceeds supported precision range."
                )
            output.append(result.numerator)
        return pd.Series(output, dtype="Int64", index=series.index, name=series.name)

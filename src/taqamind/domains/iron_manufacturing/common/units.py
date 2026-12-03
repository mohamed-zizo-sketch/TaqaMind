"""Verified deterministic physical unit conversions for iron_manufacturing.

Only dimensionally compatible SI / industrial conversions with exact factors
are permitted. Never invent material density values or convert mass <-> volume.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction

import numpy as np
import pandas as pd


class UnitConversionError(ValueError):
    """Raised when a requested unit conversion is unsupported or incompatible."""


# Canonical unit aliases normalized to a standard key.
_UNIT_ALIASES: Mapping[str, str] = {
    "t": "metric_ton",
    "ton": "metric_ton",
    "tons": "metric_ton",
    "mt": "metric_ton",
    "metric_ton": "metric_ton",
    "metric_tons": "metric_ton",
    "tonne": "metric_ton",
    "tonnes": "metric_ton",
    "kg": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "g": "g",
    "gram": "g",
    "grams": "g",
    "mm": "mm",
    "cm": "cm",
    "m": "m",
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
    "min": "min",
    "minutes": "min",
    "hr": "hr",
    "hours": "hr",
    "sec": "s",
    "s": "s",
    "heats": "heats",
    "strands": "strands",
    "billets": "billets",
    "m/s": "m/s",
    "mps": "m/s",
}

# Verified exact multiplicative factors: target_value = source_value * factor
SUPPORTED_UNIT_CONVERSIONS: Mapping[tuple[str, str], float] = {
    ("kg", "metric_ton"): 0.001,
    ("metric_ton", "kg"): 1000.0,
    ("g", "kg"): 0.001,
    ("kg", "g"): 1000.0,
    ("g", "metric_ton"): 1e-6,
    ("metric_ton", "g"): 1e6,
    ("mm", "m"): 0.001,
    ("m", "mm"): 1000.0,
    ("cm", "m"): 0.01,
    ("m", "cm"): 100.0,
    ("mm", "cm"): 0.1,
    ("cm", "mm"): 10.0,
    ("MWh", "kWh"): 1000.0,
    ("kWh", "MWh"): 0.001,
    ("MW", "kW"): 1000.0,
    ("kW", "MW"): 0.001,
    ("%", "ratio"): 0.01,
    ("ratio", "%"): 100.0,
    ("s", "min"): 1.0 / 60.0,
    ("min", "s"): 60.0,
    ("hr", "min"): 60.0,
    ("min", "hr"): 1.0 / 60.0,
}

_TEMPORAL_SCALAR_TYPES = (
    date,
    datetime,
    timedelta,
    pd.Timestamp,
    pd.Timedelta,
    np.datetime64,
    np.timedelta64,
)
_UNSUPPORTED_CONTAINER_TYPES = (
    list,
    tuple,
    dict,
    set,
    frozenset,
    np.ndarray,
    pd.Series,
    pd.DataFrame,
)


def normalize_unit_name(unit: str) -> str:
    """Normalize common unit spellings without guessing incompatible units."""
    cleaned = unit.strip()
    return _UNIT_ALIASES.get(cleaned.casefold(), cleaned)


def is_conversion_supported(source_unit: str, target_unit: str) -> bool:
    """Return True when an exact verified conversion factor exists."""
    src = normalize_unit_name(source_unit)
    dst = normalize_unit_name(target_unit)
    return src == dst or (src, dst) in SUPPORTED_UNIT_CONVERSIONS


def get_conversion_factor(source_unit: str, target_unit: str) -> float:
    """Return the verified multiplicative factor from source_unit to target_unit."""
    src = normalize_unit_name(source_unit)
    dst = normalize_unit_name(target_unit)
    if src == dst:
        return 1.0
    factor = SUPPORTED_UNIT_CONVERSIONS.get((src, dst))
    if factor is None:
        raise UnitConversionError(
            f"Unsupported or dimensionally incompatible unit conversion: "
            f"'{source_unit}' -> '{target_unit}'."
        )
    return factor


def _reject_unsupported_dtype(dtype: object) -> None:
    """Reject non-physical scalar dtypes before numeric coercion."""
    if pd.api.types.is_bool_dtype(dtype):
        raise UnitConversionError("Boolean values cannot be converted as numeric measurements.")
    if pd.api.types.is_complex_dtype(dtype):
        raise UnitConversionError(
            "Complex numbers cannot be converted as physical unit measurements."
        )
    if (
        pd.api.types.is_datetime64_any_dtype(dtype)
        or isinstance(dtype, pd.DatetimeTZDtype)
        or pd.api.types.is_timedelta64_dtype(dtype)
        or isinstance(dtype, (pd.PeriodDtype, pd.IntervalDtype))
    ):
        raise UnitConversionError(
            "Datetime, timedelta, period, or interval values cannot be converted as "
            "physical unit measurements."
        )


def _validate_object_elements(
    series: pd.Series,
    *,
    source_unit: str,
    target_unit: str,
) -> np.ndarray:
    """Validate object/mixed elements positionally and return a boolean missing mask."""
    raw_items = series.to_numpy(dtype=object)
    missing_flags = np.zeros(len(raw_items), dtype=bool)
    for pos, value in enumerate(raw_items):
        if isinstance(value, _UNSUPPORTED_CONTAINER_TYPES):
            raise UnitConversionError(
                f"Unit conversion '{source_unit}' -> '{target_unit}' received nested "
                "container value."
            )
        if isinstance(value, Decimal) and value.is_snan():
            raise UnitConversionError(
                f"Unit conversion '{source_unit}' -> '{target_unit}' received signaling NaN "
                "Decimal value."
            )
        na_flag = pd.isna(value)
        if isinstance(na_flag, (bool, np.bool_)) and bool(na_flag):
            missing_flags[pos] = True
            continue
        if isinstance(value, (bool, np.bool_)):
            raise UnitConversionError("Boolean values cannot be converted as numeric measurements.")
        if isinstance(value, (complex, np.complexfloating)):
            raise UnitConversionError(
                "Complex numbers cannot be converted as physical unit measurements."
            )
        if isinstance(value, _TEMPORAL_SCALAR_TYPES):
            raise UnitConversionError(
                "Datetime or timedelta values cannot be converted as physical unit measurements."
            )
        if isinstance(value, (int, np.integer)):
            try:
                as_float = float(value)
            except OverflowError as exc:
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received an integer "
                    "exceeding finite float64 range."
                ) from exc
            if not math.isfinite(as_float):
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received a non-finite "
                    "integer value."
                )
    return missing_flags


def _verify_no_pre_conversion_underflow(
    series: pd.Series,
    values: np.ndarray,
    non_missing_np: np.ndarray,
    *,
    source_unit: str,
    target_unit: str,
) -> None:
    """Reject nonzero lexical/Decimal/Fraction values that underflowed to 0.0 during parsing.

    Only inspects positions where parsed float64 == 0.0, keeping ordinary nonzero vectorized
    conversions fast while catching positive/negative pre-conversion underflow (`"1e-400"`,
    `"-1e-400"`, `Decimal("1e-400")`, etc.) without rejecting genuine zeros (`"0"`, `"-0.0"`,
    `"0e-400"`, `Decimal("0")`).
    """
    zero_positions = np.flatnonzero(non_missing_np & (values == 0.0))
    if len(zero_positions) == 0:
        return

    for pos in zero_positions:
        raw_val = series.iloc[int(pos)]
        if isinstance(raw_val, Decimal):
            if not raw_val.is_finite():
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received non-finite "
                    "Decimal value."
                )
            if raw_val != 0:
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received nonzero "
                    "Decimal value that underflowed to zero during float64 conversion."
                )
        elif isinstance(raw_val, str):
            token = raw_val.strip()
            try:
                dec = Decimal(token)
            except InvalidOperation as exc:
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received non-numeric "
                    f"value: {raw_val!r}."
                ) from exc
            if not dec.is_finite():
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received non-finite "
                    f"value: {raw_val!r}."
                )
            if dec != 0:
                raise UnitConversionError(
                    f"Unit conversion '{source_unit}' -> '{target_unit}' received nonzero "
                    f"lexical value {raw_val!r} that underflowed to zero during float64 parsing."
                )
        elif isinstance(raw_val, Fraction) and raw_val != 0:
            raise UnitConversionError(
                f"Unit conversion '{source_unit}' -> '{target_unit}' received nonzero "
                "Fraction value that underflowed to zero during float64 conversion."
            )


def convert_series_unit(
    series: pd.Series,
    source_unit: str,
    target_unit: str,
) -> pd.Series:
    """Convert a numeric Series using an exact verified conversion factor.

    Hardened numerical safety (IR-R06 / IR-C05):
    - Rejects Python/NumPy booleans, complex numbers, datetime/timedelta/period/interval
      dtypes or scalars (including inside object and Categorical Series), nested containers,
      and oversized Python integers (`10**400`).
    - Rejects non-numeric strings rather than silently coercing them to NaN (approved missing
      values are genuine nulls such as `None`, `np.nan`, `pd.NA`, and CSV empty fields parsed
      to `pd.NA` by Core `SafeCsvReader`).
    - Rejects nonzero lexical/Decimal/Fraction values that underflow to zero during float64
      parsing (`"1e-400"`, `"-1e-400"`, `Decimal("1e-400")`) while preserving genuine positive
      and negative zero (`0`, `0.0`, `-0.0`, `"0"`, `"-0.0"`, `"0e-400"`, `Decimal("0")`).
    - Rejects positive/negative infinity, conversion overflow, and scientifically material
      underflow to exact zero during multiplication.
    - Uses positional indexing safely so duplicate Series/DataFrame indexes never misalign or fail,
      preserving missing values, row index, and input immutability.
    """
    factor = get_conversion_factor(source_unit, target_unit)

    _reject_unsupported_dtype(series.dtype)

    needs_zero_underflow_check = False
    if isinstance(series.dtype, pd.CategoricalDtype):
        cat_dtype = series.cat.categories.dtype
        _reject_unsupported_dtype(cat_dtype)
        cat_is_object = pd.api.types.is_object_dtype(cat_dtype)
        if cat_is_object:
            _validate_object_elements(
                pd.Series(series.cat.categories),
                source_unit=source_unit,
                target_unit=target_unit,
            )
        missing_np = series.isna().to_numpy(dtype=bool, na_value=True)
        needs_zero_underflow_check = cat_is_object or isinstance(cat_dtype, pd.StringDtype)
    elif pd.api.types.is_object_dtype(series.dtype):
        missing_np = _validate_object_elements(
            series, source_unit=source_unit, target_unit=target_unit
        )
        needs_zero_underflow_check = True
    elif isinstance(series.dtype, pd.StringDtype):
        missing_np = series.isna().to_numpy(dtype=bool, na_value=True)
        needs_zero_underflow_check = True
    else:
        missing_np = series.isna().to_numpy(dtype=bool, na_value=True)

    try:
        numeric = pd.to_numeric(series, errors="coerce")
        if pd.api.types.is_complex_dtype(numeric.dtype):
            raise UnitConversionError(
                "Complex numbers cannot be converted as physical unit measurements."
            )
        values = numeric.to_numpy(dtype=np.float64, na_value=np.nan)
    except UnitConversionError:
        raise
    except (OverflowError, TypeError, ValueError) as exc:
        raise UnitConversionError(
            f"Unit conversion '{source_unit}' -> '{target_unit}' received unconvertible "
            f"values: {exc}."
        ) from exc

    invalid_np = (~missing_np) & numeric.isna().to_numpy(dtype=bool, na_value=True)
    if bool(invalid_np.any()):
        bad_positions = np.flatnonzero(invalid_np)[:5]
        bad_samples = series.iloc[bad_positions].tolist()
        raise UnitConversionError(
            f"Unit conversion '{source_unit}' -> '{target_unit}' received non-numeric "
            f"values: {bad_samples}."
        )

    if bool(np.isinf(values).any()):
        raise UnitConversionError(
            f"Unit conversion '{source_unit}' -> '{target_unit}' received non-finite values."
        )

    non_missing_np = ~missing_np
    if needs_zero_underflow_check:
        _verify_no_pre_conversion_underflow(
            series,
            values,
            non_missing_np,
            source_unit=source_unit,
            target_unit=target_unit,
        )

    if factor == 1.0:
        converted = values.copy()
    else:
        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            converted = values * factor

    if bool((~np.isfinite(converted) & non_missing_np).any()):
        raise UnitConversionError(
            f"Unit conversion '{source_unit}' -> '{target_unit}' produced non-finite "
            "or overflowed values."
        )

    if bool((non_missing_np & (values != 0.0) & (converted == 0.0)).any()):
        raise UnitConversionError(
            f"Unit conversion '{source_unit}' -> '{target_unit}' produced underflow to zero "
            "for non-zero measurement(s)."
        )

    return pd.Series(converted, index=series.index, name=series.name, dtype="float64")

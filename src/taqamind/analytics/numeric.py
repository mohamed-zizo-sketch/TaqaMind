"""Context-independent Decimal financial authority and physical float safety primitives."""

from __future__ import annotations

import math
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from types import MappingProxyType

FINANCIAL_WORKING_PRECISION = 34
EXACT_COMPARISON_PRECISION = 80
MAX_FINANCIAL_COEFFICIENT_DIGITS = 64
MIN_FINANCIAL_EXPONENT = -36
MAX_FINANCIAL_EXPONENT = 36
MAX_FINANCIAL_MAGNITUDE = Decimal("1e24")
MAX_PHYSICAL_FLOAT_MAGNITUDE = 1e150
PHYSICAL_RELATIVE_TOLERANCE = 1e-12
CONSERVATION_TOLERANCE = 1e-9

# Explicit supported currency minor-unit decimal places (never universally assume 2dp).
CURRENCY_PRECISION: MappingProxyType[str, int] = MappingProxyType(
    {
        "BHD": 3,
        "CUR": 2,
        "EGP": 2,
        "EUR": 2,
        "GBP": 2,
        "JOD": 3,
        "JPY": 0,
        "KRW": 0,
        "KWD": 3,
        "OMR": 3,
        "SAR": 2,
        "USD": 2,
    }
)


def financial_decimal_context() -> Context:
    """Return an isolated deterministic Decimal context independent of caller ambient settings."""

    return Context(
        prec=FINANCIAL_WORKING_PRECISION,
        rounding=ROUND_HALF_UP,
        Emin=-999,
        Emax=999,
        clamp=0,
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


def exact_comparison_decimal_context() -> Context:
    """Return high-precision isolated Decimal context for exact inequality bounds."""

    return Context(
        prec=EXACT_COMPARISON_PRECISION,
        rounding=ROUND_HALF_UP,
        Emin=-999,
        Emax=999,
        clamp=0,
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


@contextmanager
def isolated_financial_context() -> Iterator[Context]:
    """Execute financial arithmetic inside an isolated ROUND_HALF_UP Decimal context."""

    with localcontext(financial_decimal_context()) as ctx:
        yield ctx


def validate_currency_code(currency: object) -> str:
    """Validate and return a supported three-letter ISO/analytic currency code."""

    if (
        not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isupper()
        or not currency.isalpha()
    ):
        raise ValueError(f"INVALID_CURRENCY_CODE:{currency!r}")
    if currency not in CURRENCY_PRECISION:
        raise ValueError(f"UNSUPPORTED_CURRENCY_PRECISION:{currency}")
    return currency


def get_currency_scale(currency: str) -> int:
    """Return minor-unit decimal places configured for a validated currency."""

    code = validate_currency_code(currency)
    return CURRENCY_PRECISION[code]


def normalize_decimal_zero(value: Decimal) -> Decimal:
    """Normalize any zero (including -0.0 or 0E-N) context-independently to Decimal(0)."""

    if value.is_zero():
        return Decimal(0)
    return value


def exact_decimal_compare(left: Decimal, right: Decimal) -> int:
    """Compare two finite Decimals completely independently of caller ambient context."""

    if not left.is_finite() or not right.is_finite():
        raise ValueError("NON_FINITE_DECIMAL_COMPARISON")
    cmp_val = left.compare(right)
    if cmp_val.is_zero():
        return 0
    return -1 if cmp_val.is_signed() else 1


def parse_financial_decimal(
    value: object,
    *,
    allow_negative: bool = True,
    allow_zero: bool = True,
    max_magnitude: Decimal = MAX_FINANCIAL_MAGNITUDE,
    min_exponent: int = MIN_FINANCIAL_EXPONENT,
    max_exponent: int = MAX_FINANCIAL_EXPONENT,
) -> Decimal:
    """Parse finite Decimal inputs completely independent of caller ambient context."""

    if isinstance(value, bool):
        raise ValueError("INVALID_FINANCIAL_INPUT:bool")
    if isinstance(value, float):
        raise ValueError("INVALID_FINANCIAL_INPUT:binary_float_not_admitted_directly")
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("INVALID_FINANCIAL_INPUT:empty_string")
        # Construct inside high-precision context so Decimal(str) cannot round under low prec.
        with localcontext(exact_comparison_decimal_context()):
            try:
                parsed = Decimal(stripped)
            except InvalidOperation as exc:
                raise ValueError(f"INVALID_FINANCIAL_INPUT:unparseable_decimal:{value!r}") from exc
    else:
        raise ValueError(f"INVALID_FINANCIAL_INPUT:unsupported_type:{type(value).__name__}")

    if not parsed.is_finite():
        raise ValueError("NON_FINITE_FINANCIAL_INPUT")

    tup = parsed.as_tuple()
    if len(tup.digits) > MAX_FINANCIAL_COEFFICIENT_DIGITS:
        raise ValueError(f"FINANCIAL_COEFFICIENT_LENGTH_EXCEEDED:{len(tup.digits)}")

    exp = tup.exponent
    if isinstance(exp, int) and (exp < min_exponent or exp > max_exponent):
        raise ValueError(f"FINANCIAL_EXPONENT_OUT_OF_BOUNDS:{exp}")

    # Context-independent magnitude check: copy_abs() + compare() never rounds.
    if exact_decimal_compare(parsed.copy_abs(), max_magnitude) > 0:
        raise ValueError("FINANCIAL_MAGNITUDE_OUT_OF_BOUNDS")

    normalized = normalize_decimal_zero(parsed)
    if not allow_negative and exact_decimal_compare(normalized, Decimal(0)) < 0:
        raise ValueError("NEGATIVE_FINANCIAL_VALUE_NOT_ALLOWED")
    if not allow_zero and normalized.is_zero():
        raise ValueError("ZERO_FINANCIAL_VALUE_NOT_ALLOWED")
    return normalized


def admit_physical_to_decimal(
    value: object,
    *,
    allow_negative: bool = True,
    max_decimal_places: int = 12,
) -> Decimal:
    """Admit a validated physical measurement into Decimal for exact monetary multiplication."""

    if isinstance(value, bool):
        raise ValueError("INVALID_PHYSICAL_INPUT:bool")
    if isinstance(value, (Decimal, int, str)):
        return parse_financial_decimal(value, allow_negative=allow_negative)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("NON_FINITE_PHYSICAL_FLOAT")
        if abs(value) > MAX_PHYSICAL_FLOAT_MAGNITUDE:
            raise ValueError("PHYSICAL_FLOAT_MAGNITUDE_OUT_OF_BOUNDS")
        with isolated_financial_context():
            text = repr(0.0 if value == 0.0 else value)
            dec = Decimal(text)
            if exact_decimal_compare(dec.copy_abs(), MAX_FINANCIAL_MAGNITUDE) > 0:
                raise ValueError("FINANCIAL_MAGNITUDE_OUT_OF_BOUNDS")
            exp = dec.as_tuple().exponent
            if isinstance(exp, int) and exp < -max_decimal_places:
                dec = dec.quantize(Decimal(10) ** -max_decimal_places, rounding=ROUND_HALF_UP)
        dec = normalize_decimal_zero(dec)
        if not allow_negative and exact_decimal_compare(dec, Decimal(0)) < 0:
            raise ValueError("NEGATIVE_PHYSICAL_VALUE_NOT_ALLOWED")
        return dec
    raise ValueError(f"INVALID_PHYSICAL_INPUT:unsupported_type:{type(value).__name__}")


def quantize_currency_amount(amount: Decimal, currency: str) -> Decimal:
    """Quantize a monetary amount at its final output boundary using ROUND_HALF_UP."""

    validated_amount = parse_financial_decimal(amount, allow_negative=True)
    scale = get_currency_scale(currency)
    with isolated_financial_context():
        quantum = Decimal(1) if scale == 0 else Decimal((0, (1,), -scale))
        quantized = validated_amount.quantize(quantum, rounding=ROUND_HALF_UP)
    return normalize_decimal_zero(quantized)


def canonical_decimal_str(value: Decimal) -> str:
    """Serialize any finite Decimal cleanly without arithmetic or caller Decimal context.

    Directly formats the exact (sign, digits, exponent) tuple so caller ambient
    precision, rounding mode, clamp, Emin/Emax, or traps can never alter identity.
    """

    validated = parse_financial_decimal(value, allow_negative=True)
    if validated.is_zero():
        return "0"
    tup = validated.as_tuple()
    sign_prefix = "-" if tup.sign else ""
    digits_str = "".join(str(d) for d in tup.digits).lstrip("0") or "0"
    exp = tup.exponent
    if not isinstance(exp, int):
        raise ValueError("NON_FINITE_CANONICAL_DECIMAL")

    if exp >= 0:
        return f"{sign_prefix}{digits_str}{'0' * exp}"

    frac_len = -exp
    if len(digits_str) <= frac_len:
        padded = digits_str.rjust(frac_len, "0")
        frac_part = padded.rstrip("0")
        return f"{sign_prefix}0.{frac_part}" if frac_part else "0"

    int_part = digits_str[:-frac_len]
    frac_part = digits_str[-frac_len:].rstrip("0")
    if frac_part:
        return f"{sign_prefix}{int_part}.{frac_part}"
    return f"{sign_prefix}{int_part}"


def format_noncurrency_display(value: Decimal) -> str:
    """Format non-currency quantities (4dp with scientific fallback for <1e-4 nonzero)."""

    validated = parse_financial_decimal(value, allow_negative=True)
    if validated.is_zero():
        return "0"
    with isolated_financial_context():
        if exact_decimal_compare(validated.copy_abs(), Decimal("0.0001")) < 0:
            return f"{validated:.4e}"
        rounded = validated.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return canonical_decimal_str(rounded)


def validate_physical_float(value: object, *, allow_negative: bool = True) -> float:
    """Validate finite numeric scalar for physical aggregations (rejects bool, str, NaN, Inf)."""

    if isinstance(value, bool) or isinstance(value, str):
        raise ValueError(f"INVALID_PHYSICAL_NUMERIC_TYPE:{type(value).__name__}")
    if not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"INVALID_PHYSICAL_NUMERIC_TYPE:{type(value).__name__}")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ValueError("PHYSICAL_FLOAT_OVERFLOW") from exc
    if not math.isfinite(numeric):
        raise ValueError("NON_FINITE_PHYSICAL_INPUT")
    if numeric == 0.0:
        numeric = 0.0
    if not allow_negative and numeric < 0.0:
        raise ValueError("NEGATIVE_PHYSICAL_VALUE_NOT_ALLOWED")
    return numeric


def scaled_fsum(values: Iterable[float]) -> float:
    """Overflow-resistant finite compensated summation matching Food BA precision policy."""

    items = [validate_physical_float(v, allow_negative=True) for v in values]
    if not items:
        return 0.0
    max_abs = max(abs(v) for v in items)
    if max_abs == 0.0:
        return 0.0
    if max_abs <= MAX_PHYSICAL_FLOAT_MAGNITUDE:
        total = math.fsum(items)
    else:
        scaled = math.fsum(v / max_abs for v in items)
        if abs(scaled) > sys.float_info.max / max_abs:
            raise ValueError("PHYSICAL_SUM_OVERFLOW")
        total = scaled * max_abs
    if not math.isfinite(total):
        raise ValueError("NON_FINITE_PHYSICAL_SUM")
    return 0.0 if total == 0.0 else total

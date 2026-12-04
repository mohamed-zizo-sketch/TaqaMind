"""Production Numerical Authority Primitives (OR-WP02-B hardened + OR-WP03-A).

Bounded production hardening:
- Exact Decimal operations execute under an explicitly constructed fresh
  decimal.Context (controlling prec, rounding, Emin, Emax, clamp=0, and
  traps=[InvalidOperation, DivisionByZero, Overflow, Underflow, Inexact,
  Rounded]) rather than inheriting ambient context properties.
- Provides reusable exact_decimal_add / sub / mul / sum primitives for
  OR-WP03-B verifiers.
"""

from __future__ import annotations

import decimal
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

from .canonical import MAX_CANONICAL_DECIMAL_EXPANDED_LEN, format_exact_decimal_canonical
from .contracts import (
    MAX_INT_EXTRACTION_TOL,
    NumericalPolicyDescriptor,
    NumericalPolicyId,
)

IRON_INT64_QUARTER_CAP = (2**63 - 1) // 4
MAX_EXACT_INT_CANDIDATE = 2**63 - 1
MAX_EXACT_FLOAT_INT = 2**53
DEC_EXACT_MAX_QTY = 10**12
DEC_EXACT_MAX_OBJ = 10**18
DEFAULT_INT_EXTRACTION_TOL = 1e-6
DEFAULT_LP_FEASIBILITY_TOL = 1e-7
DEFAULT_MIN_SUPPORTED_DEMAND = 1e-6
EXACT_ARITH_PREC = MAX_CANONICAL_DECIMAL_EXPANDED_LEN * 2 + 16
EXACT_ARITH_EMIN = -10000
EXACT_ARITH_EMAX = 10000

_EXACT_POLICIES = {
    NumericalPolicyId.IRON_KL_EXACT,
    NumericalPolicyId.DEC_1E12_1E18_EXACT,
    NumericalPolicyId.INT_TICKS_V1,
}


def build_exact_decimal_context() -> decimal.Context:
    """Create a fresh, fully explicit Decimal context independent of ambient state."""
    return decimal.Context(
        prec=EXACT_ARITH_PREC,
        rounding=decimal.ROUND_HALF_EVEN,
        Emin=EXACT_ARITH_EMIN,
        Emax=EXACT_ARITH_EMAX,
        clamp=0,
        traps=[
            decimal.InvalidOperation,
            decimal.DivisionByZero,
            decimal.Overflow,
            decimal.Underflow,
            decimal.Inexact,
            decimal.Rounded,
        ],
    )


class NumericalValidationError(ValueError):
    """Raised when a numerical value or operation violates policy bounds."""


@dataclass(frozen=True)
class IntegerExtractionResult:
    accepted: bool
    extracted_int: int | None
    raw_value: int | float
    raw_residual: float
    tolerance: float
    is_exact_int_input: bool
    reason: str


@dataclass(frozen=True)
class ResidualComparisonResult:
    feasible: bool
    raw_residual: Decimal | int | float
    tolerance: float
    exact_mode: bool
    reason: str


@dataclass(frozen=True)
class DemandFulfillmentResult:
    admissible: bool
    fulfilled: bool
    raw_shortfall: Decimal | int | float
    reason: str


def exact_decimal_add(lhs: Decimal, rhs: Decimal) -> Decimal:
    """Exact Decimal addition under explicit non-inherited Decimal context."""
    with decimal.localcontext(build_exact_decimal_context()):
        try:
            res = lhs + rhs
        except decimal.DecimalException as exc:
            raise NumericalValidationError(f"Exact Decimal addition failed: {exc}") from exc
    if not res.is_finite():
        raise NumericalValidationError(f"Non-finite exact Decimal sum: {res}")
    return res


def exact_decimal_sub(lhs: Decimal, rhs: Decimal) -> Decimal:
    """Exact Decimal subtraction under explicit non-inherited Decimal context."""
    with decimal.localcontext(build_exact_decimal_context()):
        try:
            res = lhs - rhs
        except decimal.DecimalException as exc:
            raise NumericalValidationError(f"Exact Decimal subtraction failed: {exc}") from exc
    if not res.is_finite():
        raise NumericalValidationError(f"Non-finite exact Decimal residual: {res}")
    return res


def exact_decimal_mul(lhs: Decimal, rhs: Decimal) -> Decimal:
    """Exact Decimal multiplication under explicit non-inherited Decimal context."""
    with decimal.localcontext(build_exact_decimal_context()):
        try:
            res = lhs * rhs
        except decimal.DecimalException as exc:
            raise NumericalValidationError(f"Exact Decimal multiplication failed: {exc}") from exc
    if not res.is_finite():
        raise NumericalValidationError(f"Non-finite exact Decimal product: {res}")
    return res


def exact_decimal_sum(values: Iterable[Decimal]) -> Decimal:
    """Exact Decimal summation under explicit non-inherited Decimal context."""
    acc = Decimal(0)
    with decimal.localcontext(build_exact_decimal_context()):
        try:
            for v in values:
                acc = acc + v
        except decimal.DecimalException as exc:
            raise NumericalValidationError(f"Exact Decimal summation failed: {exc}") from exc
    if not acc.is_finite():
        raise NumericalValidationError(f"Non-finite exact Decimal sum: {acc}")
    return acc


def validate_finite_real(
    val: Any,
    *,
    field_name: str = "value",
    allow_negative: bool = True,
    allow_zero: bool = True,
) -> float:
    """Validate strict finite real (int or float; rejects bool, NaN, Inf)."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise NumericalValidationError(
            f"{field_name} must be finite int/float (got {type(val).__name__})."
        )
    try:
        fval = float(val)
    except OverflowError as exc:
        raise NumericalValidationError(f"{field_name} overflows float64.") from exc
    if not math.isfinite(fval):
        raise NumericalValidationError(f"{field_name} must be finite (got {val!r}).")
    if not allow_negative and fval < 0.0:
        raise NumericalValidationError(f"{field_name} must be non-negative (got {fval}).")
    if not allow_zero and fval == 0.0:
        raise NumericalValidationError(f"{field_name} must be non-zero.")
    return fval


def validate_exact_decimal(
    val: Any,
    *,
    field_name: str = "value",
    allow_negative: bool = True,
    allow_zero: bool = True,
) -> Decimal:
    """Validate exact bounded Decimal or int (strictly rejects float & bool)."""
    if isinstance(val, bool) or isinstance(val, float) or not isinstance(val, (int, Decimal)):
        raise NumericalValidationError(
            f"{field_name} requires exact int/Decimal (got {type(val).__name__})."
        )
    dec = Decimal(val) if isinstance(val, int) else val
    if not dec.is_finite():
        raise NumericalValidationError(f"{field_name} must be finite Decimal (got {val!r}).")
    try:
        format_exact_decimal_canonical(dec)
    except ValueError as exc:
        raise NumericalValidationError(f"{field_name} exceeds exact bounds: {exc}") from exc
    if not allow_negative and dec < 0:
        raise NumericalValidationError(f"{field_name} must be >= 0 (got {dec}).")
    if not allow_zero and dec == 0:
        raise NumericalValidationError(f"{field_name} must be non-zero.")
    return dec


def validate_integer_tick(
    val: Any,
    *,
    field_name: str = "tick",
    allow_negative: bool = False,
    allow_zero: bool = True,
) -> int:
    """Validate strict integer tick (rejects bool, float, Decimal)."""
    if isinstance(val, bool) or not isinstance(val, int):
        raise NumericalValidationError(
            f"{field_name} requires strict int tick (got {type(val).__name__})."
        )
    if abs(val) > MAX_EXACT_INT_CANDIDATE:
        raise NumericalValidationError(f"{field_name} magnitude {abs(val)} exceeds int64 bound.")
    if not allow_negative and val < 0:
        raise NumericalValidationError(f"{field_name} must be >= 0 (got {val}).")
    if not allow_zero and val == 0:
        raise NumericalValidationError(f"{field_name} must be > 0 (got {val}).")
    return val


def scale_exact_decimal(
    val: Decimal | int,
    scale_decimals: int,
    *,
    max_abs_scaled: int = DEC_EXACT_MAX_QTY,
    field_name: str = "value",
) -> int:
    """Scale an exact Decimal/int by 10**scale_decimals without context rounding."""
    if (
        isinstance(scale_decimals, bool)
        or not isinstance(scale_decimals, int)
        or scale_decimals < 0
    ):
        raise NumericalValidationError("scale_decimals must be a non-negative int.")
    if scale_decimals > MAX_CANONICAL_DECIMAL_EXPANDED_LEN:
        raise NumericalValidationError(
            f"scale_decimals={scale_decimals} exceeds bound ({MAX_CANONICAL_DECIMAL_EXPANDED_LEN})."
        )
    if (
        isinstance(max_abs_scaled, bool)
        or not isinstance(max_abs_scaled, int)
        or max_abs_scaled < 1
    ):
        raise NumericalValidationError("max_abs_scaled must be a positive int.")
    dec = validate_exact_decimal(val, field_name=field_name)
    sign, digits, exp = dec.as_tuple()
    if not isinstance(exp, int):
        raise NumericalValidationError(f"{field_name} has non-integer exponent.")
    start = 0
    while start < len(digits) and digits[start] == 0:
        start += 1
    end = len(digits)
    while end > start and digits[end - 1] == 0:
        end -= 1
        exp += 1
    if start == end:
        return 0
    shift = exp + scale_decimals
    if shift < 0:
        raise NumericalValidationError(
            f"{field_name}={dec} has fractional precision finer than 10^-{scale_decimals}."
        )
    sig_len = end - start
    max_digits = len(str(max_abs_scaled))
    if sig_len + shift > max_digits:
        raise NumericalValidationError(
            f"{field_name} scaled digits ({sig_len + shift}) exceed cap digits ({max_digits})."
        )
    mag = int("".join(str(d) for d in digits[start:end])) * (10**shift)
    if mag > max_abs_scaled:
        raise NumericalValidationError(
            f"{field_name} scaled magnitude {mag} exceeds cap {max_abs_scaled}."
        )
    return -mag if sign else mag


def scale_iron_kl_exact(
    values: Sequence[Decimal | int],
    *,
    max_abs_scaled: int = IRON_INT64_QUARTER_CAP,
) -> tuple[int, tuple[int, ...]]:
    """Iron OR01.B1 K/L LCM exact integer scaling capped at (2**63 - 1) // 4."""
    if not values:
        raise NumericalValidationError("scale_iron_kl_exact requires a non-empty sequence.")
    if (
        isinstance(max_abs_scaled, bool)
        or not isinstance(max_abs_scaled, int)
        or max_abs_scaled < 1
    ):
        raise NumericalValidationError("max_abs_scaled must be a positive int.")

    fracs: list[Fraction] = []
    lcm_den = 1
    for idx, v in enumerate(values):
        dec = validate_exact_decimal(v, field_name=f"values[{idx}]")
        fr = Fraction(dec)
        fracs.append(fr)
        lcm_den = math.lcm(lcm_den, fr.denominator)
        if lcm_den > max_abs_scaled:
            raise NumericalValidationError(
                f"Iron K/L LCM denominator {lcm_den} exceeds int64/4 cap {max_abs_scaled}."
            )

    scaled: list[int] = []
    for idx, fr in enumerate(fracs):
        num = fr.numerator * (lcm_den // fr.denominator)
        if abs(num) > max_abs_scaled:
            raise NumericalValidationError(
                f"Iron K/L scaled value[{idx}]={num} exceeds cap {max_abs_scaled}."
            )
        scaled.append(num)
    return lcm_den, tuple(scaled)


def extract_integer_candidate(
    raw_val: int | float,
    *,
    int_tol: float = DEFAULT_INT_EXTRACTION_TOL,
) -> IntegerExtractionResult:
    """Check integer extraction admissibility without lossy int->float cast."""
    tol = validate_finite_real(int_tol, field_name="int_tol", allow_negative=False, allow_zero=True)
    if tol > MAX_INT_EXTRACTION_TOL:
        raise NumericalValidationError(
            f"int_tol={tol} exceeds maximum admissible tolerance ({MAX_INT_EXTRACTION_TOL})."
        )
    if isinstance(raw_val, bool):
        raise NumericalValidationError("Boolean is not a valid integer candidate.")
    if isinstance(raw_val, int):
        if abs(raw_val) > MAX_EXACT_INT_CANDIDATE:
            raise NumericalValidationError(
                f"Exact integer candidate {raw_val} exceeds bound (+/-{MAX_EXACT_INT_CANDIDATE})."
            )
        return IntegerExtractionResult(
            accepted=True,
            extracted_int=raw_val,
            raw_value=raw_val,
            raw_residual=0.0,
            tolerance=tol,
            is_exact_int_input=True,
            reason="EXACT_INTEGER_INPUT_PRESERVED",
        )
    if not isinstance(raw_val, float):
        raise NumericalValidationError(
            f"raw_val must be int or float (got {type(raw_val).__name__})."
        )
    if not math.isfinite(raw_val):
        raise NumericalValidationError(f"raw_val must be finite (got {raw_val!r}).")
    if abs(raw_val) > float(MAX_EXACT_FLOAT_INT):
        raise NumericalValidationError(
            f"Float candidate {raw_val} exceeds exact float64 integer precision (2**53)."
        )
    rounded = round(raw_val)
    residual = abs(raw_val - rounded)
    if residual <= tol:
        return IntegerExtractionResult(
            accepted=True,
            extracted_int=int(rounded),
            raw_value=raw_val,
            raw_residual=residual,
            tolerance=tol,
            is_exact_int_input=False,
            reason="ACCEPTED_WITHIN_INT_EXTRACTION_TOL",
        )
    return IntegerExtractionResult(
        accepted=False,
        extracted_int=None,
        raw_value=raw_val,
        raw_residual=residual,
        tolerance=tol,
        is_exact_int_input=False,
        reason="REJECTED_MATERIALLY_FRACTIONAL_CANDIDATE",
    )


def compute_physical_residual(
    lhs: Decimal | int | float,
    rhs: Decimal | int | float,
    *,
    exact_mode: bool,
) -> Decimal | float:
    """Compute raw physical-unit residual (lhs - rhs), rejecting overflow."""
    if exact_mode:
        d_lhs = validate_exact_decimal(lhs, field_name="lhs")
        d_rhs = validate_exact_decimal(rhs, field_name="rhs")
        return exact_decimal_sub(d_lhs, d_rhs)
    f_lhs = validate_finite_real(lhs, field_name="lhs")
    f_rhs = validate_finite_real(rhs, field_name="rhs")
    res = f_lhs - f_rhs
    if not math.isfinite(res):
        raise NumericalValidationError(
            f"Non-finite aggregate float residual from ({f_lhs} - {f_rhs}): {res!r}."
        )
    return res


def compare_feasibility_le(
    lhs: Decimal | int | float,
    rhs: Decimal | int | float,
    *,
    policy: NumericalPolicyDescriptor,
) -> ResidualComparisonResult:
    """Evaluate lhs <= rhs under explicit policy semantics (exact vs bounded tol)."""
    if policy.policy_id == NumericalPolicyId.INT_TICKS_V1:
        i_lhs = validate_integer_tick(lhs, field_name="lhs", allow_negative=True)
        i_rhs = validate_integer_tick(rhs, field_name="rhs", allow_negative=True)
        diff = i_lhs - i_rhs
        ok = diff <= 0
        return ResidualComparisonResult(
            feasible=ok,
            raw_residual=diff,
            tolerance=0.0,
            exact_mode=True,
            reason="EXACT_INT_TICK_FEASIBLE" if ok else "EXACT_INT_TICK_VIOLATION",
        )
    exact = policy.policy_id in _EXACT_POLICIES
    if exact:
        if policy.feasibility_tol != 0.0:
            raise NumericalValidationError("Exact policy requires feasibility_tol == 0.0.")
        residual = compute_physical_residual(lhs, rhs, exact_mode=True)
        if not isinstance(residual, Decimal):
            raise NumericalValidationError("Expected Decimal residual in exact mode.")
        ok = residual <= Decimal(0)
        return ResidualComparisonResult(
            feasible=ok,
            raw_residual=residual,
            tolerance=0.0,
            exact_mode=True,
            reason="EXACT_FEASIBLE" if ok else "EXACT_VIOLATION",
        )
    residual_f = compute_physical_residual(lhs, rhs, exact_mode=False)
    if not isinstance(residual_f, float):
        raise NumericalValidationError("Expected float residual in float tolerance mode.")
    ok = residual_f <= policy.feasibility_tol
    return ResidualComparisonResult(
        feasible=ok,
        raw_residual=residual_f,
        tolerance=policy.feasibility_tol,
        exact_mode=False,
        reason="FLOAT_TOL_FEASIBLE" if ok else "FLOAT_TOL_VIOLATION",
    )


def check_mandatory_positive_demand(
    demand: Decimal | int | float,
    delivered: Decimal | int | float,
    *,
    policy: NumericalPolicyDescriptor,
) -> DemandFulfillmentResult:
    """Verify mandatory positive demand fulfillment without context rounding."""
    if policy.policy_id == NumericalPolicyId.INT_TICKS_V1:
        i_dem = validate_integer_tick(demand, field_name="demand", allow_negative=False)
        i_del = validate_integer_tick(delivered, field_name="delivered", allow_negative=False)
        shortfall_i = i_dem - i_del
        if i_dem > 0 and i_del == 0:
            return DemandFulfillmentResult(
                admissible=True,
                fulfilled=False,
                raw_shortfall=shortfall_i,
                reason="UNFULFILLED_POSITIVE_MANDATORY_DEMAND",
            )
        ok = shortfall_i == 0
        return DemandFulfillmentResult(
            admissible=True,
            fulfilled=ok,
            raw_shortfall=shortfall_i,
            reason="EXACT_DEMAND_FULFILLED" if ok else "EXACT_DEMAND_MISMATCH",
        )

    exact = policy.policy_id in _EXACT_POLICIES
    if exact:
        d_dem = validate_exact_decimal(demand, field_name="demand", allow_negative=False)
        d_del = validate_exact_decimal(delivered, field_name="delivered", allow_negative=False)
        shortfall = exact_decimal_sub(d_dem, d_del)
        if d_dem > 0 and d_del == 0:
            return DemandFulfillmentResult(
                admissible=True,
                fulfilled=False,
                raw_shortfall=shortfall,
                reason="UNFULFILLED_POSITIVE_MANDATORY_DEMAND",
            )
        ok = shortfall == Decimal(0)
        return DemandFulfillmentResult(
            admissible=True,
            fulfilled=ok,
            raw_shortfall=shortfall,
            reason="EXACT_DEMAND_FULFILLED" if ok else "EXACT_DEMAND_MISMATCH",
        )

    f_dem = validate_finite_real(demand, field_name="demand", allow_negative=False)
    f_del = validate_finite_real(delivered, field_name="delivered", allow_negative=False)
    shortfall_f = f_dem - f_del
    if not math.isfinite(shortfall_f):
        raise NumericalValidationError("Non-finite float demand shortfall overflow.")
    min_dem = policy.min_supported_demand or DEFAULT_MIN_SUPPORTED_DEMAND
    if 0.0 < f_dem < min_dem:
        return DemandFulfillmentResult(
            admissible=False,
            fulfilled=False,
            raw_shortfall=shortfall_f,
            reason="DEMAND_BELOW_MIN_SUPPORTED_THRESHOLD",
        )
    if f_dem > 0.0 and f_del <= 0.0:
        return DemandFulfillmentResult(
            admissible=True,
            fulfilled=False,
            raw_shortfall=shortfall_f,
            reason="UNFULFILLED_POSITIVE_MANDATORY_DEMAND",
        )
    ok = abs(shortfall_f) <= policy.feasibility_tol
    return DemandFulfillmentResult(
        admissible=True,
        fulfilled=ok,
        raw_shortfall=shortfall_f,
        reason="FLOAT_TOL_DEMAND_FULFILLED" if ok else "FLOAT_TOL_DEMAND_VIOLATION",
    )


def validate_objective_magnitude(
    value: Decimal | int | float,
    *,
    policy: NumericalPolicyDescriptor,
    scale_decimals: int = 0,
) -> Decimal | int | float:
    """Validate objective finiteness and policy-declared max_scaled_obj bound."""
    if policy.policy_id == NumericalPolicyId.INT_TICKS_V1:
        return validate_integer_tick(value, field_name="objective", allow_negative=True)
    exact = policy.policy_id in _EXACT_POLICIES
    if exact:
        dec = validate_exact_decimal(value, field_name="objective")
        if policy.max_scaled_obj is not None:
            scale_exact_decimal(
                dec, scale_decimals, max_abs_scaled=policy.max_scaled_obj, field_name="objective"
            )
        return dec
    fval = validate_finite_real(value, field_name="objective")
    if policy.max_scaled_obj is not None and abs(fval) > float(policy.max_scaled_obj):
        raise NumericalValidationError(
            f"Objective magnitude {abs(fval)} exceeds cap {policy.max_scaled_obj}."
        )
    return fval

"""Portable final analytical reference for Food & Beverage Business Analytics (FB-BA-F-R02)."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation, Overflow
from enum import StrEnum


class ResultStatus(StrEnum):
    VALID = "VALID"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    UNDEFINED = "UNDEFINED"
    INVALID = "INVALID"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    PENDING = "PENDING"


def validate_finite_number(val: object, *, allow_negative: bool = True) -> float:
    """Reject bool, str, non-numeric types, NaN, Inf, and disallowed negatives."""
    if isinstance(val, bool) or isinstance(val, str):
        raise ValueError(f"INVALID_NUMERIC_TYPE:{type(val).__name__}")
    if isinstance(val, (int, float, Decimal)):
        f = float(val)
    else:
        raise ValueError(f"INVALID_NUMERIC_TYPE:{type(val).__name__}")
    if not math.isfinite(f):
        raise ValueError("NON_FINITE_INPUT")
    if not allow_negative and f < 0.0:
        raise ValueError("NEGATIVE_QUANTITY_INVALID")
    return f


@dataclass(frozen=True)
class MixNormalizationResultFinal:
    status: ResultStatus
    policy: str
    observed_aggregate: float | None
    matched_cohort_aggregate: float | None
    fixed_weight_standardized: float | None
    mix_effect: float | None
    within_group_delta: float | None
    disclosed_excluded_groups: tuple[str, ...]
    unit: str
    reason_code: str = "OK"


def _scaled_sum(values: list[float]) -> float | None:
    """Compute finite sum using math.fsum for ordinary magnitudes and scaling for huge magnitudes."""
    if not values:
        return 0.0
    max_abs = max(abs(v) for v in values)
    if max_abs == 0.0:
        return 0.0
    if not math.isfinite(max_abs):
        return None
    if max_abs <= 1e150:
        total = math.fsum(values)
        return total if math.isfinite(total) else None
    scaled = math.fsum(v / max_abs for v in values)
    if scaled == 0.0:
        return 0.0
    if abs(scaled) > sys.float_info.max / max_abs:
        return None
    total = scaled * max_abs
    return total if math.isfinite(total) else None


def _all_finite(*vals: float | None) -> bool:
    return all(v is not None and math.isfinite(v) for v in vals)


def _safe_decimal_ratio(num: float, den: float) -> tuple[float | None, str | None]:
    """Divide num/den via Decimal, rejecting overflow and nonzero underflow-to-zero."""
    try:
        dn = Decimal(str(num))
        dd = Decimal(str(den))
        dr = dn / dd
    except (InvalidOperation, Overflow, DivisionByZero):
        return None, "NUMERIC_OVERFLOW"
    f = float(dr)
    if not math.isfinite(f):
        return None, "NUMERIC_OVERFLOW"
    if dr != 0 and f == 0.0:
        return None, "NUMERIC_UNDERFLOW"
    return f, None


def _safe_mul(a: float, b: float) -> tuple[float | None, str | None]:
    """Multiply two finite floats, rejecting overflow and nonzero underflow-to-zero."""
    prod = a * b
    if not math.isfinite(prod):
        return None, "NUMERIC_OVERFLOW"
    if a != 0.0 and b != 0.0 and prod == 0.0:
        return None, "NUMERIC_UNDERFLOW"
    return prod, None


def product_mix_normalization(
    current_groups: dict[str, tuple[object, object]],
    ref_intensities: dict[str, object],
    ref_weights: dict[str, object],
    *,
    unit: str,
    policy: str = "complete_population",
) -> MixNormalizationResultFinal:
    """Overflow- and underflow-safe mix normalization requiring finite, nonzero-preserving outputs."""
    if policy not in ("complete_population", "matched_cohort"):
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, (), unit, f"UNKNOWN_POLICY:{policy}"
        )
    if not ref_weights or set(ref_weights) != set(ref_intensities):
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, (), unit, "INVALID_REFERENCE_BASE"
        )

    clean_w: dict[str, float] = {}
    clean_r: dict[str, float] = {}
    try:
        for grp in ref_weights:
            clean_w[grp] = validate_finite_number(ref_weights[grp], allow_negative=False)
            clean_r[grp] = validate_finite_number(ref_intensities[grp], allow_negative=False)
    except ValueError as exc:
        code = "NEGATIVE_REFERENCE_WEIGHT" if "NEGATIVE_QUANTITY_INVALID" in str(exc) else str(exc)
        return MixNormalizationResultFinal(ResultStatus.INVALID, policy, None, None, None, None, None, (), unit, code)

    w_sum = _scaled_sum(list(clean_w.values()))
    if w_sum is None or not math.isclose(w_sum, 1.0, rel_tol=1e-6, abs_tol=1e-6):
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, (), unit, "WEIGHTS_MUST_SUM_TO_1"
        )

    clean_cur: dict[str, tuple[float, float]] = {}
    try:
        for grp, (num, den) in current_groups.items():
            fn = validate_finite_number(num, allow_negative=False)
            fd = validate_finite_number(den, allow_negative=False)
            if fd == 0.0:
                return MixNormalizationResultFinal(
                    ResultStatus.UNDEFINED, policy, None, None, None, None, None, (), unit, f"ZERO_DENOMINATOR:{grp}"
                )
            clean_cur[grp] = (fn, fd)
    except ValueError as exc:
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, (), unit, str(exc)
        )

    missing = sorted(set(clean_w) - set(clean_cur))
    if missing:
        return MixNormalizationResultFinal(
            ResultStatus.UNAVAILABLE, policy, None, None, None, None, None, (), unit, f"MISSING_COMPARISON_GROUPS:{missing}"
        )

    extra = tuple(sorted(set(clean_cur) - set(clean_w)))
    if policy == "complete_population" and extra:
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit,
            f"EXTRA_GROUPS_IN_COMPLETE_POPULATION:{list(extra)}",
        )

    full_num = _scaled_sum([v[0] for v in clean_cur.values()])
    full_den = _scaled_sum([v[1] for v in clean_cur.values()])
    matched_num = _scaled_sum([clean_cur[g][0] for g in clean_w])
    matched_den = _scaled_sum([clean_cur[g][1] for g in clean_w])

    if full_num is None or full_den is None or matched_num is None or matched_den is None:
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, "NUMERIC_OVERFLOW"
        )
    if full_den == 0.0 or matched_den == 0.0:
        return MixNormalizationResultFinal(
            ResultStatus.UNDEFINED, policy, None, None, None, None, None, extra, unit, "ZERO_AGGREGATE_DENOMINATOR"
        )

    full_agg, err = _safe_decimal_ratio(full_num, full_den)
    if err:
        return MixNormalizationResultFinal(ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, err)
    matched_agg, err = _safe_decimal_ratio(matched_num, matched_den)
    if err:
        return MixNormalizationResultFinal(ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, err)

    weighted_cur_terms: list[float] = []
    weighted_ref_terms: list[float] = []
    for g in clean_w:
        gr, err = _safe_decimal_ratio(clean_cur[g][0], clean_cur[g][1])
        if err or gr is None:
            return MixNormalizationResultFinal(
                ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, f"{err}:{g}"
            )
        w_gr, err = _safe_mul(clean_w[g], gr)
        if err or w_gr is None:
            return MixNormalizationResultFinal(
                ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, f"{err}:{g}"
            )
        w_rr, err = _safe_mul(clean_w[g], clean_r[g])
        if err or w_rr is None:
            return MixNormalizationResultFinal(
                ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, f"{err}:{g}"
            )
        weighted_cur_terms.append(w_gr)
        weighted_ref_terms.append(w_rr)

    std_cur = _scaled_sum(weighted_cur_terms)
    ref_agg = _scaled_sum(weighted_ref_terms)
    if not _all_finite(full_agg, matched_agg, std_cur, ref_agg):
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, "NON_FINITE_RESULT"
        )

    mix_effect = matched_agg - std_cur  # type: ignore[operator]
    within_delta = std_cur - ref_agg  # type: ignore[operator]
    if not _all_finite(mix_effect, within_delta):
        return MixNormalizationResultFinal(
            ResultStatus.INVALID, policy, None, None, None, None, None, extra, unit, "NON_FINITE_RESULT"
        )

    return MixNormalizationResultFinal(
        status=ResultStatus.VALID,
        policy=policy,
        observed_aggregate=full_agg,
        matched_cohort_aggregate=matched_agg,
        fixed_weight_standardized=std_cur,
        mix_effect=mix_effect,
        within_group_delta=within_delta,
        disclosed_excluded_groups=extra,
        unit=unit,
        reason_code="OK",
    )

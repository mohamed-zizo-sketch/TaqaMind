"""Portable final research-only Presentation Contract for Food & Beverage Business Analytics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum


class DisplayStatus(StrEnum):
    VALID = "VALID"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    UNDEFINED = "UNDEFINED"
    INVALID = "INVALID"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    PENDING = "PENDING"


@dataclass(frozen=True)
class PresentationDefinition:
    metric_id: str
    canonical_label: str
    expected_unit: str
    expected_quantity_kind: str
    expected_value_origin: str
    coverage_policy: str  # "complete_required_population" | "matched_cohort" | "selected_subtotal"
    decimal_places: int = 2
    is_financial: bool = False


@dataclass(frozen=True)
class RenderedCard:
    metric_id: str
    label: str
    status: DisplayStatus
    display_text: str
    unit: str
    value_origin: str
    coverage_badge: str
    as_of_ts: str | None
    reason_code: str = "OK"


SUPPORTED_MIN_NONZERO = Decimal("1e-12")
SUPPORTED_MAX_ABS = Decimal("1e18")


def _parse_tz_ts(val: str) -> str:
    dt = datetime.fromisoformat(val)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("NAIVE_TIMESTAMP")
    return dt.isoformat()


def _to_supported_decimal(val: object) -> Decimal:
    """Enforce strict numeric input contract: allow int/float/Decimal, reject bool/str/NaN/Inf."""
    if isinstance(val, bool):
        raise ValueError("BOOLEAN_NUMERIC_INPUT_REJECTED")
    if isinstance(val, str):
        raise ValueError("STRING_NUMERIC_INPUT_REJECTED")
    if isinstance(val, Decimal):
        d = val
    elif isinstance(val, int):
        d = Decimal(val)
    elif isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError("NON_FINITE_FLOAT")
        d = Decimal(str(val))
    else:
        raise ValueError(f"UNSUPPORTED_NUMERIC_TYPE:{type(val).__name__}")

    if not d.is_finite():
        raise ValueError("NON_FINITE_DECIMAL")
    if d != 0:
        abs_d = abs(d)
        if abs_d < SUPPORTED_MIN_NONZERO:
            raise ValueError("NUMERIC_DOMAIN_UNDERFLOW")
        if abs_d > SUPPORTED_MAX_ABS:
            raise ValueError("NUMERIC_DOMAIN_OVERFLOW")
    return d


def _format_nonzero_safe(val: object, dp: int, *, is_financial: bool) -> str:
    """Format strictly validated Decimal without lossy float() conversion."""
    d = _to_supported_decimal(val)
    q = Decimal("1." + "0" * dp) if dp > 0 else Decimal("1")
    if d == 0:
        return str(Decimal("0").quantize(q))
    rounded = d.quantize(q, rounding=ROUND_HALF_UP)
    if rounded == 0:
        return f"{d:.2e}" if is_financial else f"{d:.3e}"
    return str(rounded)


def render_metric_card(
    defn: PresentationDefinition,
    *,
    status: DisplayStatus,
    value: int | float | Decimal | None,
    unit: str,
    quantity_kind: str,
    value_origin: str,
    coverage_kind: str = "complete_required_population",
    as_of_ts: str | None = None,
    reason_code: str = "OK",
) -> RenderedCard:
    if unit != defn.expected_unit:
        return RenderedCard(
            defn.metric_id, defn.canonical_label, DisplayStatus.INVALID, "Invalid unit",
            unit, value_origin, coverage_kind, as_of_ts, f"INCOMPATIBLE_UNIT:{unit}!={defn.expected_unit}",
        )
    if quantity_kind != defn.expected_quantity_kind:
        return RenderedCard(
            defn.metric_id, defn.canonical_label, DisplayStatus.INVALID, "Invalid quantity kind",
            unit, value_origin, coverage_kind, as_of_ts, f"INCOMPATIBLE_QUANTITY_KIND:{quantity_kind}!={defn.expected_quantity_kind}",
        )
    if value_origin != defn.expected_value_origin:
        return RenderedCard(
            defn.metric_id, defn.canonical_label, DisplayStatus.INVALID, "Origin mismatch",
            unit, value_origin, coverage_kind, as_of_ts, f"VALUE_ORIGIN_CONFLICT:{value_origin}!={defn.expected_value_origin}",
        )

    norm_ts: str | None = None
    if as_of_ts is not None:
        try:
            norm_ts = _parse_tz_ts(as_of_ts)
        except ValueError:
            return RenderedCard(
                defn.metric_id, defn.canonical_label, DisplayStatus.INVALID, "Invalid timestamp",
                unit, value_origin, coverage_kind, as_of_ts, "INVALID_AS_OF_TIMESTAMP",
            )

    if status != DisplayStatus.VALID or value is None:
        eff_status = status if status != DisplayStatus.VALID else DisplayStatus.UNAVAILABLE
        return RenderedCard(
            defn.metric_id, defn.canonical_label, eff_status, f"{eff_status.value}: {reason_code}",
            unit, value_origin, coverage_kind, norm_ts, reason_code,
        )

    if defn.coverage_policy == "complete_required_population" and coverage_kind != "complete_required_population":
        return RenderedCard(
            defn.metric_id, defn.canonical_label, DisplayStatus.PARTIAL, f"PARTIAL ({coverage_kind})",
            unit, value_origin, coverage_kind, norm_ts, "INCOMPLETE_REQUIRED_COVERAGE",
        )

    try:
        txt = _format_nonzero_safe(value, defn.decimal_places, is_financial=defn.is_financial)
    except ValueError as exc:
        return RenderedCard(
            defn.metric_id, defn.canonical_label, DisplayStatus.INVALID, "Invalid number",
            unit, value_origin, coverage_kind, norm_ts, str(exc),
        )

    return RenderedCard(
        defn.metric_id, defn.canonical_label, DisplayStatus.VALID, txt,
        unit, value_origin, coverage_kind, norm_ts, reason_code,
    )

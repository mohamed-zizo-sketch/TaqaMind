"""Stable regression metrics shared by Core training and protected evaluation."""

import math

import numpy as np

from taqamind.core.interfaces.candidates import ValidationMetric
from taqamind.core.interfaces.training import RegressionMetric

METRIC_PROTOCOL = "stable_regression_v3"
_MIN_NORMAL = np.finfo(float).tiny


def _scaled_ratio(numerator: tuple[float, ...], denominator: tuple[float, ...]) -> float:
    """Combine factors before rounding to binary64, including subnormal results."""
    if not all(numerator):
        return 0.0
    mantissa, exponent = 1.0, 0
    for value in numerator:
        fraction, power = math.frexp(value)
        mantissa *= fraction
        exponent += power
    for value in denominator:
        fraction, power = math.frexp(value)
        mantissa /= fraction
        exponent -= power
    try:
        return math.ldexp(mantissa, exponent)
    except OverflowError:
        return math.inf


def _squared_ratio(true, residual, residual_unit, magnitudes, peak, target_peak):
    # Shift first, so rounding the mean of nearly equal huge targets cannot erase
    # their midpoint. Normalize the difference only when subtraction overflows.
    offsets = true - true[0]
    target_unit = 1.0
    if not np.isfinite(offsets).all():
        target_unit = target_peak
        offsets = true / target_unit - true[0] / target_unit
    centered = offsets - np.mean(offsets)
    total = float(np.sum(centered**2))
    error = float(np.sum(residual**2))
    if (
        residual_unit == target_unit == 1
        and math.isfinite(total)
        and total >= _MIN_NORMAL
        and math.isfinite(error)
        and (error >= _MIN_NORMAL or not peak)
    ):
        return error / total
    if not peak:
        return 0.0
    spread = float(np.max(np.abs(offsets)))
    scaled = offsets / spread
    target_square = float(np.mean((scaled - np.mean(scaled)) ** 2))
    residual_square = float(np.mean((magnitudes / peak) ** 2))
    return _scaled_ratio(
        (residual_square, peak, peak, residual_unit, residual_unit),
        (target_square, spread, spread, target_unit, target_unit),
    )


def compute_regression_metrics(
    *,
    y_true: np.ndarray,
    y_pred: np.ndarray,
    metrics: tuple[RegressionMetric, ...],
) -> tuple[ValidationMetric, ...]:
    """Use ordinary reductions where safe, with a scale-aware fallback."""
    true = np.asarray(y_true, dtype=float)
    pred = np.asarray(y_pred, dtype=float)
    if true.ndim != 1 or true.shape != pred.shape or not true.size:
        raise ValueError("Targets and predictions must be non-empty aligned vectors.")
    if not np.isfinite(true).all() or not np.isfinite(pred).all():
        raise ValueError("Target and prediction values must be finite.")
    if len(set(metrics)) != len(metrics):
        raise ValueError("Regression metrics must be unique.")

    with np.errstate(over="ignore", under="ignore", divide="ignore", invalid="ignore"):
        residual = true - pred
        residual_unit = 1.0
        if not np.isfinite(residual).all():
            residual_unit = float(max(np.max(np.abs(true)), np.max(np.abs(pred))))
            residual = np.where(
                np.isfinite(residual),
                residual / residual_unit,
                true / residual_unit - pred / residual_unit,
            )
        magnitudes = np.abs(residual)
        peak = float(magnitudes.max())
        target_peak = float(np.max(np.abs(true)))
        output = []
        for metric in metrics:
            reason = None
            value = None
            if metric == RegressionMetric.MAE:
                value = float(magnitudes.mean()) * residual_unit
                if peak and (not math.isfinite(value) or residual_unit != 1):
                    value = _scaled_ratio(
                        (float((magnitudes / peak).mean()), peak, residual_unit), ()
                    )
                if not math.isfinite(value):
                    raise ValueError("Required MAE is not numerically representable.")
            elif metric == RegressionMetric.RMSE:
                square = float(np.mean(residual**2))
                value = math.sqrt(square) * residual_unit
                if peak and (not math.isfinite(value) or square < _MIN_NORMAL):
                    value = _scaled_ratio(
                        (math.sqrt(float(np.mean((magnitudes / peak) ** 2))), peak, residual_unit),
                        (),
                    )
            elif metric == RegressionMetric.WAPE:
                if target_peak == 0:
                    reason = "ZERO_ACTUAL_SUM"
                else:
                    numerator = float(magnitudes.sum())
                    denominator = float(np.abs(true).sum())
                    if (
                        math.isfinite(numerator)
                        and math.isfinite(denominator)
                        and residual_unit == 1
                    ):
                        value = numerator / denominator
                    elif peak:
                        value = _scaled_ratio(
                            (float((magnitudes / peak).mean()), peak, residual_unit),
                            (float((np.abs(true) / target_peak).mean()), target_peak),
                        )
                    else:
                        value = 0.0
            elif metric == RegressionMetric.R2:
                if true.size < 2:
                    reason = "INSUFFICIENT_SAMPLES_FOR_R2"
                elif np.all(true == true[0]):
                    reason = "CONSTANT_TARGET_VALUES"
                else:
                    value = 1.0 - _squared_ratio(
                        true,
                        residual,
                        residual_unit,
                        magnitudes,
                        peak,
                        target_peak,
                    )
            if value is not None and not math.isfinite(value):
                reason, value = "UNREPRESENTABLE_METRIC", None
            output.append(ValidationMetric(metric=metric, value=value, undefined_reason=reason))
    return tuple(output)

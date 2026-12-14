"""Frozen lab-only R4B point estimator. No feedback, model registry or publication."""

import hashlib
import json
import math
from datetime import datetime

from .bakery_shadow_weights import WEIGHTS as W

VERSION = "R4B-static-" + hashlib.sha256(json.dumps(W, sort_keys=True).encode()).hexdigest()[:16]


def project(inputs):
    coef = W["coef"]
    prev = {}
    results = []
    order = []
    for row in inputs:
        try:
            dt = datetime.fromisoformat(row["production_timestamp"].replace("Z", "+00:00"))
            if dt.tzinfo is None:
                raise ValueError
            order.append(dt)
        except (ValueError, KeyError, TypeError):
            return [None] * len(inputs)
    if any(b <= a for a, b in zip(order, order[1:], strict=False)):
        return [None] * len(inputs)
    for row, date in zip(inputs, order, strict=True):
        product = row.get("product_category", "")
        line = row.get("production_line_id", "")
        shift = row.get("planned_shift", "")
        changed = float(prev.get(line, product) != product)
        prev[line] = product
        try:
            keys = ["line_" + line, "product_" + product, "shift_" + shift]
            if not all(k in coef for k in keys):
                raise ValueError
            kg = float(row["planned_batch_quantity_kg"])
            low, high, a, b = W["limits"]
            if not low <= kg <= high:
                raise ValueError
            ratio = float(row["planned_raw_material_kg"]) / kg
            if not a <= ratio <= b:
                raise ValueError
            angle = 2 * math.pi * date.timetuple().tm_yday / 365.25
            x = dict(
                kg=kg,
                material_ratio=ratio,
                changeover=changed,
                season_sin=math.sin(angle),
                season_cos=math.cos(angle),
            )
            for k, name in [
                ("temp", "planned_processing_temp_c"),
                ("minutes", "planned_processing_duration_min"),
            ]:
                bounds = W["bounds"][k][product]
                x[k] = float(row[name])
                if not bounds["min"] <= x[k] <= bounds["max"]:
                    raise ValueError
                x[k + "_distance"] = abs(x[k] - bounds["median"])
            rate = (
                W["intercept"] + sum(coef[k] * v for k, v in x.items()) + sum(coef[k] for k in keys)
            )
            if not 0 <= rate <= 1:
                raise ValueError
            results.append(round(rate * kg, 6))
        except (KeyError, ValueError, TypeError, OverflowError):
            results.append(None)
    return results


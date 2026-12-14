"""Isolated Bakery lab. Read-only factory telemetry over sealed phase-five records."""

import csv
import hmac
import io
import json
import math
from collections import Counter
from datetime import UTC, datetime, timedelta
from statistics import fmean, median
from types import SimpleNamespace

from sqlalchemy import text

from .bakery_investigation import CAPS, investigate, prices
from .bakery_performance import VERSION, Measure, Row, signed
from .bakery_profile import TASK_ID
from .bakery_shadow import W
from .services import BackendError

# R4B fitting partition only (first 5040 batches). Reference composition, not observations.
REFERENCE = dict(zip([f"SKU-{i}" for i in range(6)], [1150, 902, 934, 691, 729, 634], strict=True))
DIM = ("line", "product", "shift")


def signals(days):
    recent = [x for day in days[-3:] for x in day]
    result = dict(
        samples=len(recent),
        days=sum(bool(d) for d in days[-3:]),
        alerts=[],
        checks={"line": 0, "shift": 0},
        warnings=[],
        bias=None,
        state="insufficient",
        mix=False,
    )
    if len(recent) < 45 or len(days[-1]) < 12 or result["days"] != 3:
        return result
    counts = Counter(x.product for x in recent)
    result["mix"] = (
        sum(
            abs(counts[k] / len(recent) - REFERENCE.get(k, 0) / 5040)
            for k in counts.keys() | REFERENCE.keys()
        )
        / 2
        > 0.28
    )
    flagged = set()
    for dim in DIM:
        for value in sorted({getattr(x, dim) for x in recent}):
            pool = recent
            fresh = [x.error for x in recent if getattr(x, dim) == value]
            sparse = dim == "product" and 3 <= len(fresh) < 10
            if sparse:
                pool = [x for day in days[-7:] for x in day]
            group = [x.error for x in pool if getattr(x, dim) == value]
            if len(group) < (12 if sparse else 10) or len(pool) - len(group) < (
                48 if sparse else 24
            ):
                continue
            med = median(group)
            delta = med - median(x.error for x in pool if getattr(x, dim) != value)
            sign = 1 if delta > 0 else -1
            # A lower, advisory threshold only. Do not feed warnings back into R4B tiers.
            if dim in ("line", "shift") and value and str(value).strip():
                result["checks"][dim] += 1
                aligned = sum(x * sign > 0.002 for x in group)
                if abs(med) >= 0.0035 and abs(delta) >= 0.004 and aligned >= 0.65 * len(group):
                    result["warnings"].append(
                        dict(
                            dim=dim,
                            value=value,
                            n=len(group),
                            peers=len(pool) - len(group),
                            pp=round(100 * med, 3),
                            gap=round(100 * delta, 3),
                            aligned=aligned,
                            severity="alert"
                            if abs(med) >= 0.005 and abs(delta) >= 0.0055
                            else "watch",
                        )
                    )
            if (
                abs(med) >= 0.005
                and abs(delta) >= 0.0055
                and fmean(x * sign > 0.002 for x in group) >= 0.65
                and (not sparse or median(fresh) * sign > 0.004)
            ):
                flagged.add((dim, value))
                result["alerts"].append(
                    dict(
                        dim=dim,
                        value=value,
                        n=len(group),
                        pp=round(100 * med, 3),
                        window=7 if sparse else 3,
                    )
                )
    rest = [x.error for x in recent if not any((k, getattr(x, k)) in flagged for k in DIM)]
    if len(rest) < 32:
        rest = [x.error for x in recent]
    bias = median(rest)
    result["bias"] = round(bias * 100, 3)
    result["state"] = (
        "bias"
        if abs(bias) >= 0.007
        else "noise"
        if median(abs(x - bias) for x in rest) >= 0.007
        else "local"
        if flagged
        else "warning"
        if abs(bias) >= 0.0045
        else "mix"
        if result["mix"]
        else "stable"
    )
    return result


def summarize(items, now):
    # First sealed forecast per batch. Never move a label from a later run to it.
    unique = {}
    for item in items:
        unique.setdefault(item.label, item)
    rows = list(unique.values())
    valid = [x for x in rows if x.eligible and x.shadow is not None and x.official is not None]
    today = now.astimezone(UTC).date()
    days = [[x for x in valid if x.date == today - timedelta(days=i)] for i in range(9, 0, -1)]
    trend = [signals(days[:i]) for i in (7, 8, 9)]
    current = trend[-1]
    # Count consecutive overlapping windows only in the same direction.
    warnings = current["warnings"]
    for w in warnings:
        w["streak"] = 1
        for previous in trend[-2::-1]:
            if not any(
                a["dim"] == w["dim"] and a["value"] == w["value"] and a["gap"] * w["gap"] > 0
                for a in previous["warnings"]
            ):
                break
            w["streak"] += 1
    warnings.sort(
        key=lambda w: (w["severity"] != "alert", -w["streak"], -abs(w["gap"]), w["dim"], w["value"])
    )
    state = current["state"]
    levels = dict(high=0, moderate=0, low=0, blocked=0, recalibrate=0, unknown=0)
    prior = sorted(abs(x.error) for day in days[-7:] for x in day)
    radius = W["radius"]
    if len(prior) >= 60:
        radius = max(radius, 0.3 * radius + 0.7 * prior[math.ceil(0.91 * (len(prior) + 1)) - 1])
    # Current monitoring bands, not historical grades or permission to publish.
    for r in rows:
        if r.shadow is None or r.official is None:
            level = "blocked"
        elif state == "insufficient":
            level = "unknown"
        elif state in ("bias", "noise"):
            level = "recalibrate" if all(t["state"] == state for t in trend) else "blocked"
        else:
            local = [a for a in current["alerts"] if getattr(r, a["dim"]) == a["value"]]
            repeated = any(
                all(
                    any((a["dim"], a["value"]) == (b["dim"], b["value"]) for b in t["alerts"])
                    for t in trend[:-1]
                )
                for a in local
            )
            if repeated or radius > 0.015:
                level = "recalibrate"
            elif any(abs(a["pp"]) >= 0.9 for a in local):
                level = "blocked"
            elif local or abs(current["bias"]) >= 0.45:
                level = "low"
            elif (
                current["mix"]
                or abs(current["bias"]) >= 0.28
                or radius > 0.009
                or 2 * radius * r.kg > 16
            ):
                level = "moderate"
            else:
                level = "high"
        levels[level] += 1
    return dict(
        batches=len(rows),
        duplicates=len(items) - len(rows),
        exercises=sum(x.exercise for x in rows),
        measured=sum(x.measured for x in rows),
        paired=len(valid),
        models=len({x.model for x in rows}),
        official=sum(x.official is not None for x in rows),
        shadow=sum(x.shadow is not None for x in rows),
        mae=[
            round(fmean(abs(getattr(x, k) - x.actual) for x in valid), 4) if valid else None
            for k in ("official", "shadow")
        ],
        levels=levels,
        drift=current,
        investigation=investigate(valid, today),
        asOf=now.isoformat(),
        version=VERSION,
    )


QUERY = text("""
WITH recent AS (
 SELECT p.prediction_id,p.model_version_id,p.row_count,p.issued_at,r.canonical_content_sha256,
 b.content_sha256,b.storage_bucket,b.storage_key,b.storage_generation,b.byte_size
 FROM ml.prediction_executions p
 JOIN industrial.dataset_revisions r
 ON (r.organization_id,r.factory_id,r.revision_id,r.parent_revision_id)=
 (p.organization_id,p.factory_id,p.engineered_revision_id,p.request_revision_id)
 LEFT JOIN industrial.artifact_blobs b ON (b.organization_id,b.factory_id,b.artifact_id)=
 (r.organization_id,r.factory_id,r.artifact_id)
 AND b.scan_status='clean' AND b.lifecycle_state='admitted'
 WHERE p.organization_id=:o AND p.factory_id=:f AND p.task_id=:task
 AND p.sector_code='food_beverage' AND p.process_code='bakery'
 ORDER BY p.issued_at DESC,p.prediction_id DESC LIMIT 101
)
SELECT r.*,s.actor_id,s.row_position,s.saved_at,s.document,s.seal,statement_timestamp() AS ts
FROM recent r LEFT JOIN integration.bakery_performance s
 ON s.organization_id=:o AND s.factory_id=:f AND s.prediction_id=r.prediction_id
ORDER BY r.issued_at DESC,r.prediction_id DESC,s.row_position LIMIT 10201
""")


def read(auth, call, credential):
    org, factory = call.organization_id, call.factory_id

    def require(scope):
        for cap in ("ml:read", "dataset:read", "artifact:read"):
            scope.require_factory(call, cap)

    with auth._scoped(call, credential) as scope:
        require(scope)
        records = scope.conn.execute(QUERY, dict(o=org, f=factory, task=TASK_ID)).all()
        plans = {}
        for r in records:
            plans.setdefault(r.prediction_id, []).append(r)
        now = records[0].ts if records else datetime.now(UTC)
        rates = prices(
            scope, auth._key, org, factory, [group[0] for group in list(plans.values())[:100]]
        )
    snapshots = used = 0
    items = []
    for group in list(plans.values())[:100]:
        first = group[0]
        if first.row_position is None:
            continue
        if (
            first.row_position != -1
            or not first.content_sha256
            or first.content_sha256 != first.canonical_content_sha256
        ):
            raise ValueError
        params = dict(o=org, f=factory, p=first.prediction_id, m=first.model_version_id)
        for r in group:
            if not hmac.compare_digest(
                signed(auth._key, params, r.actor_id, r.row_position, r.document), r.seal
            ):
                raise ValueError
        doc = json.loads(first.document)
        if doc["version"] != VERSION or doc["artifact"] != first.content_sha256:
            raise ValueError
        used += first.byte_size
        if used > 16 * 1024**2:
            raise ValueError
        raw = auth.training.custody.read_input(first)
        inputs = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True))
        if not 0 < len(inputs) == first.row_count <= 100:
            raise ValueError
        snapshots += 1
        weights = {
            r.row_position: (Measure.model_validate_json(r.document), r.saved_at) for r in group[1:]
        }
        if any(not 0 <= pos < len(inputs) for pos in weights):
            raise ValueError
        for i, (data, base) in enumerate(zip(inputs, doc["rows"], strict=True)):
            row = Row.model_validate(base)
            if (
                i != row.position
                or data["batch_id"] != row.label
                or data["factory_id"] != str(factory)
                or data["production_timestamp"] != row.planned_at
            ):
                raise ValueError
            planned = datetime.fromisoformat(row.planned_at.replace("Z", "+00:00"))
            x = SimpleNamespace(
                label=row.label,
                model=first.model_version_id,
                price=rates.get(first.prediction_id),
                started=first.saved_at,
                date=planned.astimezone(UTC).date() if planned.tzinfo else None,
                line=data.get("production_line_id"),
                product=data.get("product_category"),
                shift=data.get("planned_shift"),
                official=row.official,
                shadow=row.shadow,
                exercise=False,
                measured=False,
                eligible=False,
            )
            if row.shadow is not None:
                x.kg = float(data["planned_batch_quantity_kg"])
            if i in weights:
                w, at = weights[i]
                if w.position != i or w.observation != row.observation:
                    raise ValueError
                x.exercise = w.source == "exercise"
                x.measured = w.source == "measured"
                x.eligible = bool(
                    x.measured and planned.tzinfo and first.saved_at < planned <= at <= now
                )
                if x.eligible and row.shadow is not None:
                    x.actual = float(w.kg)
                    x.error = (x.actual - row.shadow) / x.kg
            items.append(x)
    result = summarize(sorted(items, key=lambda x: x.started), now)
    with auth._scoped(call, credential) as scope:
        require(scope)
        if rates:
            for cap in CAPS:
                scope.require_factory(call, cap)
    return dict(**result, runs=min(100, len(plans)), more=len(plans) > 100, snapshots=snapshots)


def run(auth, call, credential):
    try:
        return read(auth, call, credential)
    except (KeyError, TypeError, ValueError, OSError, csv.Error, ArithmeticError):
        raise BackendError(409) from None

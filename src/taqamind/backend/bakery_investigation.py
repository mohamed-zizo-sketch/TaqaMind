"""Exploratory screening for the isolated bakery, never causal attribution."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import text

from taqamind.analytics.numeric import quantize_currency_amount

from .bakery_history import verified

CAPS = ("ml:execute", "job:read", "analytics:create", "optimization:execute", "integration:execute")


def prices(scope, key, org, factory, records):
    # Same RLS and signed evidence as the saved report. No note or price sent to the UI.
    ids = {r.prediction_id: r.model_version_id for r in records if r.row_position == -1}
    if not ids:
        return {}
    rows = scope.conn.execute(
        text("""
        SELECT DISTINCT ON (prediction_id) prediction_id,actor_id,revision,document,seal,saved_at
        FROM integration.bakery_reports
        WHERE organization_id=:o AND factory_id=:f AND prediction_id=ANY(CAST(:ids AS uuid[]))
        ORDER BY prediction_id,revision DESC LIMIT 101
    """),
        dict(o=org, f=factory, ids=list(ids)),
    )
    values = {}
    for row in rows:
        p = row.prediction_id
        report = verified(key, dict(o=org, f=factory, p=p, m=ids[p]), row, p)
        values[p] = Decimal(report.rates.material) + Decimal(report.rates.current)
    return values


DIM = ("line", "shift", "product")


def investigate(valid, today):
    rows = [
        r
        for r in valid
        if today - timedelta(days=28) <= r.date < today
        and all(str(getattr(r, d) or "").strip() for d in DIM)
    ]
    result = dict(
        samples=len(rows),
        priced=sum(getattr(r, "price", None) is not None for r in rows),
        checks=0,
        findings=[],
        days=28,
        order="kg",
    )
    if len(rows) < 45:
        return result
    findings = result["findings"]
    for dim in DIM:
        strata = defaultdict(lambda: defaultdict(list))
        for r in rows:
            strata[tuple(getattr(r, d) for d in DIM if d != dim)][getattr(r, dim)].append(r)
        candidates = defaultdict(list)
        peers = defaultdict(int)
        for groups in strata.values():
            for label, items in groups.items():
                if not label:
                    continue
                others = [x.error for k, v in groups.items() if k != label for x in v]
                if len(others) < 3:
                    continue
                ref = median(others)
                peers[label] += len(others)
                candidates[label].extend((x, x.error - ref) for x in items)
        for label, pairs in candidates.items():
            n = len(pairs)
            days = len({x.date for x, _ in pairs})
            if n < 10 or peers[label] < 24 or days < 2:
                continue
            result["checks"] += 1
            aligned = sum(delta > 0.002 for _, delta in pairs)
            gap = median(delta for _, delta in pairs)
            if gap < 0.004 or aligned < 0.65 * n:
                continue
            # Matched peers screen the hypothesis. Price net vs own forecast only.
            amounts = [
                (Decimal(str(x.actual)) - Decimal(str(x.shadow)), getattr(x, "price", None))
                for x, _ in pairs
            ]
            kg = sum(q for q, _ in amounts)
            if kg < Decimal("0.001"):
                continue
            priced = sum(rate is not None for _, rate in amounts)
            money = None
            if priced == n:
                money = format(
                    quantize_currency_amount(sum(q * rate for q, rate in amounts), "EGP"), ".2f"
                )
            findings.append(
                dict(
                    dim=dim,
                    value=label,
                    n=n,
                    peers=peers[label],
                    aligned=aligned,
                    pp=round(gap * 100, 3),
                    dates=days,
                    kg=format(kg, ".3f"),
                    priced=priced,
                    egp=money,
                )
            )
    use_cost = bool(findings) and all(a["egp"] is not None for a in findings)
    findings.sort(
        key=lambda a: (-Decimal(a["egp" if use_cost else "kg"]), -a["pp"], a["dim"], a["value"])
    )
    result["order"] = "egp" if use_cost else "kg"
    return result

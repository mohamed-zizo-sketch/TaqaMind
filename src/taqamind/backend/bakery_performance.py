"""Local-only, append-only self reports. No authoritative monitoring or financial writes."""

import csv
import hmac
import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, StrictBool, model_validator
from sqlalchemy import text

from . import bakery_workspace as ws
from .bakery_shadow import VERSION, project
from .contracts import Contract, UTCDateTime
from .services import BackendError


class Measure(Contract):
    position: int = Field(strict=True, ge=0, le=99)
    observation: str = Field(min_length=1, max_length=256)
    kg: str = Field(pattern=r"^(0|[1-9][0-9]{0,5})(\.[0-9]{1,3})?$")
    source: Literal["exercise", "measured"]
    confirmed: StrictBool

    @model_validator(mode="after")
    def valid(self):
        if not self.confirmed:
            raise ValueError("Confirmation required")
        return self


class Row(Contract):
    position: int
    observation: str
    label: str
    planned_at: str
    official: float | None
    shadow: float | None
    actual: str | None = None
    source: str | None = None
    recorded: UTCDateTime | None = None
    eligible: bool = False


class Dashboard(Contract):
    version: str
    started: UTCDateTime
    rows: tuple[Row, ...]


def signed(key, params, actor, position, raw):
    prefix = "p5-v1:" + ":".join(map(str, [*params.values(), actor, position]))
    return hmac.digest(key, (prefix + "\n" + raw).encode(), "sha256").hex()


def run(auth, call, credential):
    with auth._scoped(call, credential) as scope:
        for cap in ["ml:execute", "dataset:update"]:
            scope.require_factory(call, cap)
        view, detail = ws.read(scope, call)
    if not detail or view.prediction != call.report_id or view.selected != call.resource_id:
        raise BackendError(404)
    factory, _, artifact, result = detail
    if result.prediction_id != call.report_id:
        raise BackendError(409)
    try:
        inputs = list(
            csv.DictReader(
                io.StringIO(auth.training.custody.read_input(artifact).decode("utf-8-sig")),
                strict=True,
            )
        )
        if not inputs or len(inputs) != len(result.rows) or len(inputs) > 100:
            raise ValueError
        if any(r["factory_id"] != str(factory) or "waste_quantity_kg" in r for r in inputs):
            raise ValueError
        shadows = project(inputs)
        rows = []
        for i, (r, item) in enumerate(zip(inputs, result.rows, strict=True)):
            if item.row_position != i or item.unit != "kg" or not item.observation_id:
                raise ValueError
            rows.append(
                Row(
                    position=i,
                    observation=str(item.observation_id),
                    label=r["batch_id"],
                    planned_at=r["production_timestamp"],
                    official=item.value if item.status == "issued" else None,
                    shadow=shadows[i] if item.status == "issued" and item.new_observation else None,
                )
            )
        if len({r.observation for r in rows}) != len(rows):
            raise ValueError
    except (KeyError, TypeError, ValueError, OSError, csv.Error):
        raise BackendError(409) from None
    params = dict(o=call.organization_id, f=factory, p=view.prediction, m=view.selected)
    with auth._scoped(call, credential, write=True) as scope:
        for cap in ["ml:read", "dataset:read", "artifact:read", "ml:execute", "dataset:update"]:
            scope.require_factory(call, cap)
        actor = scope.claims.user_id

        def fetch():
            records = {}
            for r in scope.conn.execute(
                text("""
                SELECT row_position,document,seal,actor_id,saved_at
                FROM integration.bakery_performance
                WHERE organization_id=:o AND factory_id=:f AND prediction_id=:p
                ORDER BY row_position LIMIT 101"""),
                params,
            ):
                if not hmac.compare_digest(
                    r.seal, signed(auth._key, params, r.actor_id, r.row_position, r.document)
                ):
                    raise BackendError(409)
                records[r.row_position] = (json.loads(r.document), r.saved_at)
            return records

        def store(pos, obj):
            raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)
            scope.conn.execute(
                text("""INSERT INTO integration.bakery_performance
                (organization_id,factory_id,prediction_id,row_position,document,seal)
                VALUES (:o,:f,:p,:pos,:raw,:seal) ON CONFLICT DO NOTHING"""),
                dict(**params, pos=pos, raw=raw, seal=signed(auth._key, params, actor, pos, raw)),
            )
            records = fetch()
            if pos not in records or records[pos][0] != obj:
                raise BackendError(409)
            return records

        records = fetch()
        body = call.scenario
        snapshot = dict(
            version=VERSION,
            artifact=artifact.content_sha256,
            rows=[r.model_dump(mode="json") for r in rows],
        )
        if -1 not in records:
            if body or records:
                raise BackendError(409)
            records = store(-1, snapshot)
        if records[-1][0] != snapshot:
            raise BackendError(409)
        started = records[-1][1]
        if body:
            if body.position >= len(rows):
                raise BackendError(422)
            row = rows[body.position]
            if row.observation != body.observation:
                raise BackendError(409)
            if body.source == "measured":
                when = datetime.fromisoformat(row.planned_at.replace("Z", "+00:00"))
                if when.tzinfo is None or when > datetime.now(UTC):
                    raise BackendError(422)
            obj = body.model_dump()
            obj["kg"] = format(Decimal(body.kg), ".3f")
            records = store(row.position, obj)
        for pos, (obj, at) in records.items():
            if pos == -1:
                continue
            if pos >= len(rows) or rows[pos].observation != obj["observation"]:
                raise BackendError(409)
            row = rows[pos]
            planned = datetime.fromisoformat(row.planned_at.replace("Z", "+00:00"))
            rows[pos] = row.model_copy(
                update=dict(
                    actual=obj["kg"],
                    recorded=at,
                    source=obj["source"],
                    eligible=bool(
                        obj["source"] == "measured"
                        and planned.tzinfo
                        and started < planned <= at
                        and result.rows[pos].new_observation
                    ),
                )
            )
        return Dashboard(version=VERSION, started=started, rows=tuple(rows))

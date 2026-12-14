"""Append-only factory reports. These are estimates, never operating approvals."""

import hmac
from datetime import datetime

from pydantic import Field
from sqlalchemy import text

from .bakery_decision import Cost, Decision, Options, Rates, inspect
from .contracts import Contract
from .services import BackendError


class Note(Contract):
    note: str = Field(max_length=450, pattern=r"^[^\x00]*$")


class Saved(Contract):
    revision: int
    rates: Rates
    cost: Cost
    options: Options | None = None
    decision: Decision | None = None
    note: str = ""


class Report(Saved):
    saved_at: datetime


class SavedCost(Cost):
    revision: int
    saved_at: datetime


class SavedDecision(Decision):
    revision: int
    saved_at: datetime


def seal(key, params, document):
    prefix = "taqamind:factory-report:v1:" + ":".join(
        str(params[k]) for k in ("o", "f", "m", "p", "actor", "rev")
    )
    return hmac.digest(key, (prefix + "\n" + document).encode(), "sha256").hex()


def history(scope, key, org, factory, model, prediction, *, expanded=False):
    args = dict(o=org, f=factory, m=model, p=prediction)
    rows = scope.conn.execute(
        text("""
        SELECT actor_id, revision, document, seal, saved_at FROM integration.bakery_reports
        WHERE organization_id=:o AND factory_id=:f AND prediction_id=:p
        ORDER BY revision DESC LIMIT :count
    """),
        dict(**args, count=25 if expanded else 1),
    ).all()
    return tuple(verified(key, args, row, prediction) for row in rows)


def verified(key, args, row, prediction):
    args.update(actor=row.actor_id, rev=row.revision)
    if not hmac.compare_digest(seal(key, args, row.document), row.seal):
        raise BackendError(409)
    saved = Saved.model_validate_json(row.document)
    if saved.revision != row.revision or saved.cost.prediction != prediction:
        raise BackendError(409)
    return Report(**saved.model_dump(), saved_at=row.saved_at)


def save(authority, call, credential):
    from . import bakery_workspace

    body = call.scenario
    result = None if isinstance(body, Note) else inspect(authority, call, credential)
    o, f, m, p = call.organization_id, call.factory_id, call.resource_id, call.report_id
    with authority._scoped(call, credential, write=True) as scope:
        scope.require_factory(call, "integration:execute")
        scope.conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
            {"scope": f"bakery-report:{o}:{f}:{p}"},
        )
        scope.conn.execute(
            text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:epoch,0))"),
            {"epoch": f"taqamind.authz_epoch:{o}"},
        )
        summary, detail = bakery_workspace.read(scope, call)
        if (
            not summary.can_plan
            or not detail
            or summary.prediction != p
            or summary.selected != m
            or not any(v.id == m and v.active for v in summary.versions)
        ):
            raise BackendError(404)
        prior = next(iter(history(scope, authority._key, o, f, m, p)), None)
        rev = prior.revision if prior else 0
        if rev != call.expected_revision:
            raise BackendError(409)
        if isinstance(body, Note):
            if not prior or not prior.decision:
                raise BackendError(409)
            if prior.note == body.note:
                return prior
            saved = Saved(
                **prior.model_dump(exclude={"saved_at", "revision", "note"}),
                revision=rev + 1,
                note=body.note,
            )
        elif isinstance(result, Cost):
            saved = Saved(revision=rev + 1, rates=body, cost=result)
        elif isinstance(result, Decision):
            rates = Rates(material=body.material, current=body.current)
            if (
                not prior
                or prior.rates != rates
                or result.baseline != prior.cost.total
                or result.kg != prior.cost.kg
            ):
                raise BackendError(409)
            saved = Saved(
                revision=rev + 1, rates=rates, cost=prior.cost, options=body, decision=result
            )
        else:
            raise BackendError(409)
        args = dict(o=o, f=f, m=m, p=p, actor=scope.claims.user_id, rev=saved.revision)
        doc = saved.model_dump_json()
        when = scope.conn.execute(
            text("""
            INSERT INTO integration.bakery_reports
                (organization_id,factory_id,prediction_id,revision,document,seal)
            VALUES (:o,:f,:p,:rev,:doc,:seal) RETURNING saved_at
        """),
            dict(**args, doc=doc, seal=seal(authority._key, args, doc)),
        ).scalar_one()
        if isinstance(result, Cost):
            return SavedCost(**result.model_dump(), revision=saved.revision, saved_at=when)
        if isinstance(result, Decision):
            return SavedDecision(**result.model_dump(), revision=saved.revision, saved_at=when)
        return Report(**saved.model_dump(), saved_at=when)

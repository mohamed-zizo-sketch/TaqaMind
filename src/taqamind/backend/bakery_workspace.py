"""Factory-scoped manager read model for the isolated Bakery lab only."""

import csv
import io
import math
from statistics import median
from uuid import UUID

from sqlalchemy import text

from taqamind.backend.bakery_history import Report
from taqamind.backend.bakery_profile import TASK_ID
from taqamind.backend.contracts import Contract, UTCDateTime
from taqamind.backend.postgres_activation import local_owner, resolve_model_evidence
from taqamind.backend.postgres_science_reads import read_scientific_result
from taqamind.backend.services import BackendError, Call, Operation
from taqamind.core.persistence import ArtifactLifecycleRepository


class Version(Contract):
    id: UUID
    number: int
    active: bool
    reviewable: bool


class Run(Contract):
    id: UUID
    issued: UTCDateTime
    count: int


class Comparison(Contract):
    peers: int
    medians: tuple[float, ...]
    raw: float | None
    minutes: float | None
    temperature: float | None
    product: str
    line: str
    new_observation: bool
    label: str
    estimate: float | None
    historical: float | None
    status: str
    planned: float | None


class Overview(Contract):
    saved: Report | None = None
    history: tuple[Report, ...] = ()
    can_plan: bool
    can_run: bool
    can_review: bool
    versions: tuple[Version, ...]
    selected: UUID | None = None
    counts: tuple[int, ...] = ()
    baseline: dict[str, float | None] = {}
    metrics: dict[str, float | None] = {}
    runs: tuple[Run, ...] = ()
    prediction: UUID | None = None
    rows: tuple[Comparison, ...] = ()


def read(scope, call):
    org = scope.claims.active_organization_id
    factory = scope.require_factory(call, "ml:read")
    for cap in ("artifact:read", "dataset:read"):
        scope.require_factory(call, cap)
    conn = scope.conn
    params = dict(o=org, f=factory, task=TASK_ID, actor=scope.claims.user_id)
    run, review, plan = conn.execute(
        text("""
        SELECT identity.has_factory_capability(:o,:f,'ml:execute') AND
          identity.has_factory_capability(:o,:f,'dataset:create') AND
          identity.has_factory_capability(:o,:f,'dataset:update') AND
          identity.has_factory_capability(:o,:f,'job:execute') AND
          identity.has_factory_capability(:o,:f,'job:read') AND
          identity.has_factory_capability(:o,:f,'artifact:create'),
          identity.has_factory_capability(:o,:f,'ml:approve') AND
          identity.has_factory_capability(:o,:f,'artifact:create'),
          identity.has_factory_capability(:o,:f,'analytics:create') AND
          identity.has_factory_capability(:o,:f,'optimization:execute') AND
          identity.has_factory_capability(:o,:f,'integration:execute')
    """),
        params,
    ).one()
    records = conn.execute(
        text("""
        SELECT m.model_version_id,m.version_number,m.status,a.active_model_version_id,
               u.uploaded_by_user_id<>:actor
               AND original.uploaded_by_user_id<>:actor AS independent,
               u.uploaded_by_user_id=:actor AND original.uploaded_by_user_id=:actor AS own_upload,
               r.artifact_id, r.canonical_content_sha256
        FROM ml.model_versions m
        JOIN industrial.dataset_revisions r ON (r.organization_id,r.factory_id,r.revision_id)=
            (m.organization_id,m.factory_id,m.training_dataset_revision_id)
        JOIN industrial.upload_records u ON (u.organization_id,u.factory_id,u.upload_id)=
            (r.organization_id,r.factory_id,r.upload_id)
        JOIN industrial.dataset_revisions raw ON
            (raw.organization_id,raw.factory_id,raw.dataset_id,raw.revision_id)=
            (r.organization_id,r.factory_id,r.dataset_id,r.parent_revision_id)
        JOIN industrial.upload_records original ON
            (original.organization_id,original.factory_id,original.upload_id)=
            (raw.organization_id,raw.factory_id,raw.upload_id)
        LEFT JOIN ml.active_model_pointers a ON
          (a.organization_id,a.factory_id,a.sector_code,a.process_code,a.task_id)=
          (m.organization_id,m.factory_id,m.sector_code,m.process_code,m.task_id)
        WHERE m.organization_id=:o AND m.factory_id=:f AND m.task_id=:task
          AND m.sector_code='food_beverage' AND m.process_code='bakery'
          AND NOT r.is_synthetic_reference
        ORDER BY (a.active_model_version_id=m.model_version_id) DESC NULLS LAST,
          m.version_number DESC LIMIT 25
    """),
        params,
    ).all()
    versions = tuple(
        Version(
            id=r.model_version_id,
            number=r.version_number,
            active=r.active_model_version_id == r.model_version_id,
            reviewable=bool(
                review
                and (r.independent or (r.own_upload and local_owner(org, factory, scope.claims.user_id)))
                and not r.active_model_version_id
                and r.status == "evaluated"
            ),
        )
        for r in records
    )
    summary = Overview(
        can_plan=bool(run and plan), can_run=bool(run), can_review=bool(review), versions=versions
    )
    if not records and not call.resource_id and not call.report_id:
        return summary, None
    model = next(
        (r for r in records if not call.resource_id or r.model_version_id == call.resource_id), None
    )
    if not model:
        raise BackendError(404)
    mid = model.model_version_id
    evidence = resolve_model_evidence(conn, org, factory, mid).evidence.evaluation
    split = evidence.split_manifest

    def metrics(result):
        return {m.metric.value: m.value for m in result.metrics}

    recent = None
    if plan and run and not call.report_id and not call.resource_id:
        recent = conn.execute(text("""
            SELECT prediction_id, saved_at FROM integration.bakery_reports
            WHERE organization_id=:o AND factory_id=:f
            ORDER BY saved_at DESC, prediction_id, revision DESC LIMIT 1
        """), params).first()
    runs = conn.execute(
        text("""
        SELECT p.prediction_id,p.issued_at,p.row_count,r.artifact_id,r.canonical_content_sha256
        FROM ml.prediction_executions p JOIN industrial.dataset_revisions r
          ON (r.organization_id,r.factory_id,r.revision_id,r.parent_revision_id)=
             (p.organization_id,p.factory_id,p.engineered_revision_id,p.request_revision_id)
        WHERE p.organization_id=:o AND p.factory_id=:f AND p.model_version_id=:model
          AND p.task_id=:task AND p.sector_code='food_beverage' AND p.process_code='bakery'
        ORDER BY (p.prediction_id=CAST(:wanted AS uuid)) DESC, p.issued_at DESC, p.prediction_id DESC LIMIT 25
    """),
        {**params, "model": mid, "wanted": call.report_id or (recent.prediction_id if recent else None)},
    ).all()
    runs.sort(key=lambda r: r.issued_at, reverse=True)
    summary = Overview(
        can_plan=bool(run and plan),
        can_run=bool(run),
        can_review=bool(review),
        versions=versions,
        selected=mid,
        counts=tuple(len(part.record_ids) for part in (split.train, split.validation, split.test)),
        baseline=metrics(evidence.baseline_result),
        metrics=metrics(evidence.selected_result),
        runs=tuple(Run(id=r.prediction_id, issued=r.issued_at, count=r.row_count) for r in runs),
    )
    if not runs and not call.report_id:
        return summary, None
    wanted = call.report_id
    if recent and runs and recent.saved_at > runs[0].issued_at:
        if any(r.prediction_id == recent.prediction_id for r in runs):
            wanted = recent.prediction_id
    entry = next((r for r in runs if not wanted or r.prediction_id == wanted), None)
    if not entry:
        raise BackendError(404)
    result = read_scientific_result(
        conn,
        org,
        factory,
        Call(Operation.PREDICTION, call.access, org, factory, entry.prediction_id, limit=100),
    )

    def artifact(row):
        blob = ArtifactLifecycleRepository.get_artifact(
            conn, organization_id=org, artifact_id=row.artifact_id
        )
        if (
            not blob
            or blob.factory_id != factory
            or blob.lifecycle_state != "admitted"
            or blob.scan_status != "clean"
            or blob.content_sha256 != row.canonical_content_sha256
        ):
            raise BackendError(409)
        return blob

    if result.model_id != mid or len(result.rows) != entry.row_count:
        raise BackendError(409)
    return summary.model_copy(update={"prediction": entry.prediction_id}), (
        factory,
        artifact(model),
        artifact(entry),
        result,
    )


def compare(custody, detail):
    factory, train, pred, result = detail

    def records(blob):
        data = custody.read_input(blob).decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(data), strict=True))

    def number(value):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    history = records(train)
    inputs = records(pred)
    if len(inputs) != len(result.rows) or not inputs:
        raise BackendError(409)
    # Compare only exact canonical feature tuples. Ambiguous matches stay withheld.
    fields = set(inputs[0])
    if (
        not {"batch_id", "factory_id", "production_timestamp"} <= fields
        or "waste_quantity_kg" in fields
    ):
        raise BackendError(409)

    def key(row):
        if row["factory_id"] != str(factory):
            raise BackendError(409)
        return tuple(row.get(k) for k in sorted(fields))

    cohorts = {}

    def peer_key(row):
        return row.get("product_category"), row.get("production_line_id")

    def factors(row):
        raw = number(row.get("planned_raw_material_kg"))
        planned = number(row.get("planned_batch_quantity_kg"))
        minutes = number(row.get("planned_processing_duration_min"))
        temperature = number(row.get("planned_processing_temp_c"))
        if raw is None or not planned or planned <= 0 or minutes is None or temperature is None:
            return None
        return (100 * raw / planned, minutes, temperature)

    lookup = {}
    for r in history:
        k = key(r)
        values = factors(r)
        if values and all(peer_key(r)):
            cohorts.setdefault(peer_key(r), []).append(values)
        lookup[k] = None if k in lookup else number(r.get("waste_quantity_kg"))
    references = {
        k: tuple(median(col) for col in zip(*v, strict=True))
        for k, v in cohorts.items()
        if len(v) >= 5
    }
    rows = []
    for i, (item, x) in enumerate(zip(result.rows, inputs, strict=True)):
        identity = key(x)
        if item.new_observation is None or item.row_position != i or item.unit != "kg":
            raise BackendError(409)
        rows.append(
            Comparison(
                label=x["batch_id"],
                peers=len(cohorts.get(peer_key(x), ())),
                medians=references.get(peer_key(x), ()),
                raw=number(x.get("planned_raw_material_kg")),
                minutes=number(x.get("planned_processing_duration_min")),
                temperature=number(x.get("planned_processing_temp_c")),
                product=x.get("product_category", ""),
                line=x.get("production_line_id", ""),
                estimate=item.value if item.status == "issued" else None,
                status=item.status,
                new_observation=item.new_observation,
                historical=None if item.new_observation else lookup.get(identity),
                planned=number(x.get("planned_batch_quantity_kg")),
            )
        )
    return tuple(rows)

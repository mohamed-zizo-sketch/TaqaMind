"""Signed APPLICATION admission using the frozen CEI and optimization repositories."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.cei_execution import SyntheticPlanningAuthority
from taqamind.backend.financial_execution import SyntheticEconomicAuthority
from taqamind.backend.postgres_finance import resolve_financial_inputs
from taqamind.backend.postgres_jobs import JobReference, submitted_status
from taqamind.backend.services import BackendError, Call
from taqamind.core.persistence import IntegrationRepository, MLRepository, OperationsRepository
from taqamind.optimization import canonical_sha256


def submit_cei(
    conn: Connection,
    organization: UUID,
    factory: UUID,
    actor: UUID,
    call: Call,
    references: JobReference,
    economics: SyntheticEconomicAuthority,
    planning: SyntheticPlanningAuthority,
):
    command = call.job
    assert command is not None and call.idempotency_key is not None
    if command.prediction_id is None or command.price_id is None or command.scenario_id is None:
        raise BackendError(422)
    if (factory, command.prediction_id, command.scenario_id) != (
        planning.factory_id,
        planning.source_prediction_id,
        planning.scenario_id,
    ):
        raise BackendError(404)
    if not (
        planning.material_price.effective_start <= economics.as_of
        and planning.material_price.effective_end is not None
        and economics.as_of < planning.material_price.effective_end
    ):
        raise BackendError(409)
    prediction, payload = resolve_financial_inputs(conn, organization, factory, call, economics)
    source_fields = ("mapping_approval_id", "execution_scope_time", "execution_id")
    source_proof = {name: prediction["payload_jsonb"].get(name) for name in source_fields}
    if not all(isinstance(value, str) and value for value in source_proof.values()):
        raise BackendError(409)
    payload.pop("payload_sha256")
    payload.pop("receipt_sha256")
    payload.update(
        {
            "planning": planning.model_dump(mode="json"),
            **source_proof,
        }
    )
    request_sha = canonical_sha256(payload)
    conn.execute(
        text("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:scope, 0))"),
        {"scope": f"taqamind:cei:{organization}:{actor}:{call.idempotency_key}"},
    )
    replay = conn.execute(
        text("""
            SELECT job_id,payload_jsonb->>'request_sha256' FROM operations.durable_jobs
            WHERE organization_id=:org AND factory_id=:factory AND job_type='integrated_cei'
              AND requested_by_user_id=:actor AND idempotency_key=:key
        """),
        {"org": organization, "factory": factory, "actor": actor, "key": call.idempotency_key},
    ).one_or_none()
    if replay is not None:
        if replay[1] != request_sha:
            raise BackendError(409)
        return submitted_status(conn, organization, factory, references, replay.job_id)
    active = MLRepository.get_active_model_pointer(
        conn,
        organization_id=organization,
        factory_id=factory,
        sector_code="food_beverage",
        process_code="bakery",
        task_id=command.task_id,
    )
    if active is None or active.active_model_version_id != prediction["model_version_id"]:
        raise BackendError(409)
    opt_request_id = conn.execute(
        text("""
            SELECT s.opt_request_id FROM optimization.optimization_scenarios s
            JOIN optimization.optimization_requests r
                USING (organization_id,factory_id,opt_request_id)
            WHERE s.organization_id=:org AND s.factory_id=:factory AND s.scenario_id=:scenario
              AND r.sector_code='food_beverage' AND r.process_code='bakery'
              AND r.task_id=:task AND r.operation_type='allocation'
        """),
        {
            "org": organization,
            "factory": factory,
            "scenario": planning.scenario_id,
            "task": command.task_id,
        },
    ).scalar_one_or_none()
    if opt_request_id is None:
        raise BackendError(404)
    scope = {"organization_id": organization, "factory_id": factory}
    IntegrationRepository.reserve_idempotency(
        conn,
        **scope,
        workflow_kind="customer_decision",
        scope_fingerprint_sha256=canonical_sha256(
            {"factory_id": str(factory), "task": command.task_id}
        ),
        idempotency_key=call.idempotency_key,
        request_sha256=request_sha,
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    request_id = uuid4()
    workflow = IntegrationRepository.create_integrated_workflow(
        conn,
        **scope,
        sector_code="food_beverage",
        process_code="bakery",
        workflow_kind="customer_decision",
        request_id=request_id,
        requested_by_user_id=actor,
    )
    receipt = OperationsRepository.submit_durable_job(
        conn,
        factory_id=factory,
        job_type="integrated_cei",
        idempotency_key=call.idempotency_key,
        workflow_id=workflow.workflow_id,
        model_version_id=prediction["model_version_id"],
        dataset_revision_id=prediction["request_revision_id"],
        engineered_revision_id=prediction["engineered_revision_id"],
        opt_request_id=opt_request_id,
        scenario_id=planning.scenario_id,
        price_id=economics.database_price_id,
        payload=payload | {"request_sha256": request_sha, "request_id": str(request_id)},
        deadline_seconds=300,
    )
    return submitted_status(conn, organization, factory, references, receipt.job_id)

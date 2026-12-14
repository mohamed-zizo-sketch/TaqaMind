"""Signed application admission for scoped indicative Bakery valuation."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.financial_execution import SyntheticEconomicAuthority
from taqamind.backend.postgres_jobs import JobReference, submitted_status
from taqamind.backend.services import BackendError, Call
from taqamind.core.persistence.operations_repository import OperationsRepository
from taqamind.core.persistence.scientific_worker_repository import scientific_worker_payload
from taqamind.domains.food_beverage.processes.bakery import TASK_ID


def resolve_financial_inputs(
    conn: Connection,
    organization: UUID,
    factory: UUID,
    call: Call,
    authority: SyntheticEconomicAuthority,
):
    command = call.job
    assert command is not None and call.idempotency_key is not None
    if command.task_id != TASK_ID:
        raise BackendError(422)
    if (factory, command.price_id) != (authority.factory_id, authority.database_price_id):
        raise BackendError(404)
    price = authority.price
    approved_price = conn.execute(
        text("""
            SELECT price_id FROM analytics.approved_material_prices
            WHERE organization_id=:org AND factory_id=:factory AND price_id=:price
              AND material_code=:material AND price_kind='disposal_cost'
              AND unit_price=:rate AND unit_code=:unit AND currency_code=:currency
              AND policy_version=:version AND content_sha256=:digest
              AND lower(effective_range)=:start_at AND upper(effective_range)=:end_at
              AND effective_range @> CAST(:as_of AS timestamptz)
        """),
        {
            "org": organization,
            "factory": factory,
            "price": authority.database_price_id,
            "material": price.material_or_scrap_code,
            "rate": price.unit_price,
            "unit": price.denominator_unit,
            "currency": price.currency,
            "version": price.policy_version,
            "digest": authority.price_sha256,
            "start_at": price.effective_start,
            "end_at": price.effective_end,
            "as_of": authority.as_of,
        },
    ).scalar_one_or_none()
    if approved_price is None:
        raise BackendError(409)
    prediction = (
        conn.execute(
            text("""
                SELECT p.receipt_sha256,p.payload_sha256,p.model_version_id,p.request_revision_id,
                       p.engineered_revision_id,j.payload_jsonb
                FROM ml.prediction_executions p
                JOIN operations.durable_jobs j
                  ON (j.organization_id,j.factory_id,j.job_id) =
                     (p.organization_id,p.factory_id,p.source_job_id)
                WHERE p.organization_id=:org AND p.factory_id=:factory AND p.prediction_id=:pred
                  AND p.is_synthetic_reference AND p.task_id=:task
                  AND j.job_type='ml_predict' AND j.status='succeeded'
            """),
            {
                "org": organization,
                "factory": factory,
                "pred": command.prediction_id,
                "task": command.task_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if prediction is None:
        raise BackendError(404)
    proof = {
        key: prediction["payload_jsonb"].get(key) for key in ("model_evidence", "observation_proof")
    }
    if not all(isinstance(value, str) and value for value in proof.values()):
        raise BackendError(409)
    return prediction, scientific_worker_payload(
        proof
        | {
            "authority": authority.model_dump(mode="json"),
            "receipt_sha256": prediction["receipt_sha256"],
            "payload_sha256": prediction["payload_sha256"],
        }
    )


def submit_valuation(
    conn: Connection,
    organization: UUID,
    factory: UUID,
    call: Call,
    references: JobReference,
    authority: SyntheticEconomicAuthority,
):
    _, payload = resolve_financial_inputs(conn, organization, factory, call, authority)
    command = call.job
    assert command is not None and call.idempotency_key is not None
    receipt = OperationsRepository.submit_durable_job(
        conn,
        factory_id=factory,
        job_type="financial_valuation",
        idempotency_key=call.idempotency_key,
        prediction_id=command.prediction_id,
        price_id=authority.database_price_id,
        payload=payload,
        deadline_seconds=300,
    )
    return submitted_status(conn, organization, factory, references, receipt.job_id)

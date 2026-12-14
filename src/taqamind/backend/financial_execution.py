"""Trusted local synthetic economic authority and the qualified waste valuation workflow."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import model_validator

from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.backend.contracts import Contract, Digest, UTCDateTime
from taqamind.backend.model_evidence import ModelEvidence
from taqamind.backend.prediction_execution import decode_observations
from taqamind.backend.scientific_custody import MAX_CUSTODY_BYTES, read_bounded
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.core.interfaces.prediction import PredictionBatchResult
from taqamind.domains.food_beverage.domain import build_food_beverage_domain
from taqamind.integration import PredictionIssuance
from taqamind.integration.contracts import ApprovedDisposition, Outcome, WasteValuationRequest
from taqamind.integration.waste import WasteValuationWorkflow
from taqamind.optimization import canonical_sha256


class SyntheticEconomicAuthority(Contract):
    profile: Literal["local_synthetic_bakery"] = "local_synthetic_bakery"
    factory_id: UUID
    database_price_id: UUID
    price: EffectivePriceSpec
    disposition: ApprovedDisposition
    as_of: UTCDateTime

    @model_validator(mode="after")
    def validate_bound_policy(self) -> SyntheticEconomicAuthority:
        if (
            self.price.factory_id != self.factory_id
            or self.price.price_kind != PriceBasisKind.DISPOSAL_RATE
            or self.as_of < self.price.effective_start
            or self.price.effective_end is None
            or self.as_of >= self.price.effective_end
            or self.price.denominator_unit != "kg"
        ):
            raise ValueError("Unsupported local synthetic economic policy")
        return self

    @property
    def price_sha256(self) -> str:
        return canonical_sha256(self.price.model_dump(mode="json"))


class ValuationInput(Contract):
    reference: UUID
    database_prediction_id: UUID
    receipt_sha256: Digest
    payload_sha256: Digest
    model_evidence: str
    observation_proof: str
    authority: SyntheticEconomicAuthority


class ValuationOutput(Contract):
    reference: UUID
    database_prediction_id: UUID
    database_price_id: UUID
    price_sha256: Digest
    currency: str
    amount: Decimal
    accounting_scope: str
    as_of: UTCDateTime


class ScopedProducerProof:
    def __init__(self, evidence, observations):
        self.evidence = evidence
        self.observations = observations

    def get(self, *, scope, model_version_id):
        entry = self.evidence.entry
        if entry.version.scope == scope and entry.version.model_version_id == model_version_id:
            return entry
        raise LookupError("Unrelated model evidence")

    def get_prediction_observations(self, *, scope, dataset_revision_id):
        proof = self.observations
        if (proof.scope, proof.prediction_dataset_revision_id) == (scope, dataset_revision_id):
            return proof
        raise LookupError("Unrelated observation evidence")


def prediction_issuance(batch):
    return PredictionIssuance.capture(
        IssuedPrediction(batch, "authorized_waste"),
        issuer_id="backend-local-bakery",
        issued_at=batch.timing.finished_at + timedelta(microseconds=1),
        synthetic_reference=True,
    )


def workflow_for(batch, evidence, observations, authority):
    scope = ModelScope.from_identity(batch.model)
    if scope.factory_id != authority.factory_id:
        raise ValueError("Approved economics are outside the scoped model")
    proof = ScopedProducerProof(evidence, observations)
    issue = prediction_issuance(batch)
    _, receipt = issue.resolve()
    task = build_food_beverage_domain().get_task(scope.process, scope.task_id)
    price = authority.price
    principal = str(authority.factory_id)
    valuation = WasteValuationWorkflow(
        authorize=lambda actor, request: (
            actor == principal
            and request.scope == scope
            and request.accounting_scope == price.accounting_scope
        ),
        resolve_issuance=lambda candidate, key: (
            issue if candidate == scope and key == batch.prediction_id else None
        ),
        resolve_task=lambda _: task,
        models=proof,
        observations=proof,
        prices_for=lambda _: EffectivePriceBook((price,)),
        resolve_disposition=lambda candidate: (
            authority.disposition
            if candidate.disposition_policy_ref == authority.disposition.policy_ref
            else None
        ),
    )
    return principal, scope, receipt, valuation


def compute(directory: Path) -> None:
    request = ValuationInput.model_validate_json((directory / "input.json").read_bytes())
    payload = read_bounded(directory / "prediction.json", MAX_CUSTODY_BYTES)
    if hashlib.sha256(payload).hexdigest() != request.payload_sha256:
        raise ValueError("Admitted prediction bytes failed custody verification")
    batch = PredictionBatchResult.model_validate_json(payload)
    proof = decode_observations(request.observation_proof)
    evidence = ModelEvidence.decode(request.model_evidence)
    authority = request.authority
    principal, scope, receipt, valuation = workflow_for(batch, evidence, proof, authority)
    if receipt.receipt_sha256 != request.receipt_sha256:
        raise ValueError("Authoritative prediction issuance did not match")
    price = authority.price
    result = valuation.execute(
        principal,
        WasteValuationRequest(
            request_id=request.reference,
            scope=scope,
            prediction_id=batch.prediction_id,
            contract_version=batch.model.contract_version,
            accounting_scope=price.accounting_scope,
            material_code=price.material_or_scrap_code,
            price_kind=price.price_kind,
            as_of=authority.as_of,
            disposition_policy_ref=authority.disposition.policy_ref,
        ),
    )
    estimate = result.indicative_estimate
    if (
        result.status not in {Outcome.COMPLETED, Outcome.PARTIAL}
        or estimate is None
        or estimate.amount is None
        or result.dependencies is None
    ):
        raise ValueError("Qualified financial workflow did not produce an indicative amount")
    amount = estimate.amount
    summary = ValuationOutput(
        reference=request.reference,
        database_prediction_id=request.database_prediction_id,
        database_price_id=authority.database_price_id,
        price_sha256=authority.price_sha256,
        currency=amount.currency,
        amount=amount.amount.quantize(Decimal("0.000001")),
        accounting_scope=price.accounting_scope,
        as_of=authority.as_of,
    )
    (directory / "evidence.json").write_text(
        json.dumps(
            {
                "synthetic_reference": True,
                "realized_savings": False,
                "valuation_status": result.status.value,
                "valuation": summary.model_dump(mode="json", exclude={"reference"}),
                "authorized_price": price.model_dump(mode="json"),
                "approved_disposition": authority.disposition.model_dump(mode="json"),
                "issuance_receipt_sha256": receipt.receipt_sha256,
                "scientific_prediction_id": str(batch.prediction_id),
                "dependency_sha256": result.dependencies.sha256,
            },
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    (directory / "outcome.json").write_text(summary.model_dump_json(), encoding="utf-8")
    (directory / "staged-reference.json").write_text(
        json.dumps({"reference": str(request.reference)}), encoding="utf-8"
    )


def main() -> None:
    compute(Path.cwd())

"""Construct paired Canonical V2 manifest entries and repository callbacks."""

from __future__ import annotations

from taqamind.backend.model_evidence import EVIDENCE_FIELD
from taqamind.backend.worker import ScientificExecutionFailed
from taqamind.core.persistence import MLRepository
from taqamind.core.persistence.analytics_repository import AnalyticsRepository
from taqamind.core.persistence.industrial_repository import IndustrialDataRepository
from taqamind.core.persistence.models import SolverPolicyRecord
from taqamind.core.persistence.optimization_repository import OptimizationRepository
from taqamind.core.persistence.scientific_publication import (
    scientific_manifest_entry,
)

READINESS_KIND = "dataset_validation_readiness"
OPTIMIZATION_KIND = "optimization_result"
TRAINING_KIND = "model_version"
PREDICTION_KIND = "prediction_execution"
VALUATION_KIND = "indicative_financial_outcome"
CEI_KIND = "integrated_decision_evidence"


def readiness_publication(inputs, summary, handle, digest):
    dataset = inputs.dataset
    assert dataset is not None and inputs.mapping is not None
    arguments = {
        "revision_id": dataset.revision_id,
        "readiness_status": summary.readiness_status,
        "blocking_issue_count": summary.blocking_issue_count,
        "warning_count": summary.warning_count,
        "evidence_artifact_id": handle.artifact_id,
    }
    profile = {
        "rows": dataset.row_count,
        "synthetic_reference": dataset.is_synthetic_reference,
        "approval_id":str(inputs.mapping.approval_id),
        "contract_sha256": dataset.contract_sha256,
        "approved_mapping_sha256": inputs.mapping.spec_sha256,
        "engineered_sha256": summary.engineered_sha256,
    }
    entry = scientific_manifest_entry(
        READINESS_KIND,
        arguments | {"profile_summary_jsonb": profile, "evidence_artifact_sha256": digest},
    )

    def publish(conn, lease):
        return IndustrialDataRepository.publish_validation_readiness(
            conn,
            **lease.publication_arguments(),
            **arguments,
            profile_summary=profile,
            evidence_sha256=digest,
        )

    return entry, publish

def optimization_publication(inputs, summary, handle, digest):
    scenario = inputs.scenario
    request = inputs.optimization_request
    assert scenario is not None and request is not None and inputs.solver_policy is not None
    policy = SolverPolicyRecord.model_validate(inputs.solver_policy)
    arguments = {
        "opt_request_id": request.opt_request_id,
        "scenario_id": scenario.scenario_id,
        "solver_status": summary.solver_status,
        "objective_value": summary.objective_value,
        "effective_policy_consistent": True,
        "operation_digest_sha256": summary.operation_digest,
        "attestation_digest_sha256": summary.attestation_digest,
        "canonical_attestation_artifact_id": handle.artifact_id,
    }
    requested_policy = policy.model_dump(
        exclude={"organization_id", "solver_policy_id", "created_at", "is_active"}
    )
    entry = scientific_manifest_entry(
        OPTIMIZATION_KIND,
        arguments
        | {
            "is_approved_operational_decision": False,
            "attestation_artifact_sha256": digest,
            "request_payload_sha256": request.request_payload_sha256,
            "operation_type": request.operation_type,
            "problem_digest_sha256": scenario.problem_digest_sha256,
            "solver_policy_id": policy.solver_policy_id,
            "requested_policy": requested_policy,
        },
    )

    def publish(conn, lease):
        return OptimizationRepository.publish_optimization_result(
            conn, **lease.publication_arguments(), **arguments
        )

    return entry, publish

def training_publication(inputs, summary, handle):
    training = inputs.training
    dataset = inputs.dataset
    assert training is not None and dataset is not None
    arguments = {
        "training_run_id": training.training_run_id,
        "model_artifact_id": handle.artifact_id,
        "contract_sha256": summary.contract_sha256,
        "implementation_sha256": summary.implementation_sha256,
        "preparation_semantic_sha256": summary.preparation_sha256,
        "primary_metric_name": "mae",
        "primary_metric_value": summary.primary_mae,
    }
    entry = scientific_manifest_entry(
        TRAINING_KIND,
        arguments
        | {
            "training_dataset_revision_id": dataset.revision_id,
            "split_id": training.split_id,
            "metrics_jsonb": {
                "mae": summary.primary_mae,
                EVIDENCE_FIELD: summary.model_evidence,
            },
            "previous_model_version_id": None,
        },
    )

    def publish(conn, lease):
        return MLRepository.publish_model_version(
            conn,
            **lease.publication_arguments(),
            **arguments,
            metrics={"mae": float(summary.primary_mae), EVIDENCE_FIELD: summary.model_evidence},
        )

    return entry, publish

def prediction_publication(inputs, summary, handle):
    assert (
        inputs.model is not None
        and inputs.dataset is not None
        and inputs.engineered is not None
    )
    if summary.model_id != inputs.model.model_version_id:
        raise ScientificExecutionFailed("Prediction output does not match the admitted model")
    arguments = {
        "model_version_id": summary.model_id,
        "request_revision_id": inputs.dataset.revision_id,
        "engineered_revision_id": inputs.engineered.revision_id,
        "receipt_sha256": summary.receipt_sha256,
        "payload_sha256": summary.payload_sha256,
        "canonical_payload_artifact_id": handle.artifact_id,
        "is_synthetic_reference": inputs.dataset.is_synthetic_reference,
    }
    entries = (
        scientific_manifest_entry(
            PREDICTION_KIND, arguments | {"row_count": len(summary.rows)}
        ),
        *(
            scientific_manifest_entry(
                "prediction_row", row.model_dump() | {"drift_score": None}
            )
            for row in summary.rows
        ),
    )

    def publish(conn, lease):
        return MLRepository.publish_prediction_execution(
            conn,
            **lease.publication_arguments(),
            **arguments,
            rows=[row.model_dump(mode="json") for row in summary.rows],
        )

    return entries, publish

def valuation_publication(inputs, summary, handle, digest, *, prediction_id=None):
    assert inputs.price is not None
    if prediction_id is None:
        assert inputs.prediction is not None
        prediction_id = inputs.prediction["prediction_id"]
    if (
        str(summary.database_prediction_id) != str(prediction_id)
        or str(summary.database_price_id) != str(inputs.price["price_id"])
        or summary.price_sha256 != inputs.price["content_sha256"]
        or summary.currency != inputs.price["currency_code"]
    ):
        raise ScientificExecutionFailed("Valuation output disagrees with the bound inputs")
    arguments = {
        "prediction_id": summary.database_prediction_id,
        "platform_module": "waste",
        "accounting_scope": summary.accounting_scope,
        "price_id": summary.database_price_id,
        "tariff_id": None,
        "currency_code": summary.currency,
        "indicative_amount": summary.amount,
        "is_synthetic_reference": True,
        "canonical_evidence_artifact_id": handle.artifact_id,
        "evidence_sha256": digest,
        "as_of": summary.as_of,
    }

    def publish(conn, lease):
        return AnalyticsRepository.publish_indicative_financial_outcome(
            conn, **lease.publication_arguments(), **arguments
        )

    return scientific_manifest_entry(
        VALUATION_KIND, arguments | {"is_realized_savings": False}
    ), publish

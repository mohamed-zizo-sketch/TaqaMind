"""Shared fixture projections for live broker tests."""

import json
from decimal import Decimal

from taqamind.core.persistence import OperationsRepository, scientific_manifest_entry


def begin_with_entries(conn, claim, worker, *expected):
    attempt = {
        "job_id": claim.job_id,
        "fencing_token": claim.fencing_token,
        "worker_id": worker,
    }
    binding = OperationsRepository.get_job_request_binding(conn, **attempt)
    return OperationsRepository.begin_scientific_publication_v2(
        conn,
        **attempt,
        organization_id=binding.organization_id,
        factory_id=binding.factory_id,
        canonical_request_sha256=binding.canonical_request_sha256,
        expected=expected,
    )


def prediction_entries(parent, rows):
    return [
        scientific_manifest_entry("prediction_execution", {**parent, "row_count": len(rows)}),
        *(
            scientific_manifest_entry(
                "prediction_row",
                {
                    **row,
                    "predicted_value": (
                        Decimal(row["predicted_value"])
                        if row["predicted_value"] is not None
                        else None
                    ),
                    "drift_score": Decimal(row["drift_score"]) if row.get("drift_score") else None,
                },
            )
            for row in rows
        ),
    ]


def precise_json(value):
    return json.loads(json.dumps(value), parse_float=Decimal)


def model_entry(args, training, metrics, previous=None):
    return scientific_manifest_entry(
        "model_version",
        {
            **args,
            "training_dataset_revision_id": training.dataset_revision_id,
            "split_id": training.split_id,
            "metrics_jsonb": precise_json(metrics),
            "previous_model_version_id": previous,
        },
    )


def optimization_entry(args, request, scenario, policy, artifact_sha256):
    return scientific_manifest_entry(
        "optimization_result",
        {
            **args,
            "is_approved_operational_decision": False,
            "attestation_artifact_sha256": artifact_sha256,
            "request_payload_sha256": request.request_payload_sha256,
            "operation_type": request.operation_type,
            "problem_digest_sha256": scenario.problem_digest_sha256,
            "solver_policy_id": policy.solver_policy_id,
            "requested_policy": {
                **policy.model_dump(
                    exclude={
                        "organization_id",
                        "solver_policy_id",
                        "created_at",
                        "is_active",
                        "policy_config_jsonb",
                    }
                ),
                "policy_config_jsonb": precise_json(policy.policy_config_jsonb),
            },
        },
    )

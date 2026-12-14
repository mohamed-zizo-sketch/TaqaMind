"""Execute scoped Bakery allocation and scheduling through qualified native solvers."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID

from taqamind.backend.contracts import Contract, Digest
from taqamind.core.persistence.models import SolverPolicyRecord
from taqamind.optimization import (
    NativeTerminationStatus,
    OptimizationConsumerService,
    OptimizationExecutionRequest,
    OptimizationInstance,
    ProvenanceOrigin,
    ResultPublicationStatus,
    SolverConfigurationDescriptor,
    build_default_six_formulation_registry,
    canonical_sha256,
)


class OptimizationInput(Contract):
    reference: UUID
    factory_id: UUID
    scenario_id: UUID
    problem_sha256: Digest
    operation_type: Literal["allocation", "scheduling"]
    policy: SolverPolicyRecord


class OptimizationOutput(Contract):
    reference: UUID
    scenario_id: UUID
    solver_status: Literal["optimal", "feasible"]
    objective_value: Decimal
    operation_digest: Digest
    attestation_digest: Digest


def compute(directory: Path) -> None:
    scope = OptimizationInput.model_validate_json((directory / "input.json").read_bytes())
    request = OptimizationExecutionRequest.from_canonical_json(
        (directory / "request.json").read_text(encoding="utf-8")
    )
    problem = OptimizationInstance.from_canonical_json(
        (directory / "scenario.json").read_text(encoding="utf-8")
    )
    native = dict(scope.policy.policy_config_jsonb)
    for key in ("requested_time_limit_s", "requested_mip_rel_gap"):
        value = native.get(key)
        if isinstance(value, str):
            precise = Decimal(value)
            number = float(precise)
            if not precise.is_finite() or Decimal(str(number)) != precise:
                raise ValueError("The approved policy cannot be represented exactly")
            native[key] = number
    policy = SolverConfigurationDescriptor.model_validate(native)
    supported_profiles = {
        "allocation": ("highs", "SciPy_HiGHS", "FB-OR01", "OBJ-FOOD-ALLOC-COST"),
        "scheduling": ("cpsat", "OR_Tools_CP_SAT", "FB-OR02", "OBJ-FOOD-TARDINESS"),
    }
    if (
        not scope.policy.is_active
        or (
            scope.policy.solver_engine,
            policy.solver_family,
            problem.formulation_id,
            request.objective_spec.objective_id,
        )
        != supported_profiles[scope.operation_type]
        or policy.requested_time_limit_s > scope.policy.max_time_seconds
        or Decimal(str(policy.requested_mip_rel_gap)) != scope.policy.mip_gap_tolerance
        or policy.requested_seed != scope.policy.deterministic_seed
        or canonical_sha256(policy.model_dump(mode="json")) != scope.policy.policy_sha256
        or request.solver_config != policy
        or request.factory_id != str(scope.factory_id)
        or request.instance_digest != scope.problem_sha256
        or problem.instance_digest != scope.problem_sha256
        or not problem.provenance
        or any(item.origin != ProvenanceOrigin.HYPOTHETICAL_PLANNING for item in problem.provenance)
    ):
        raise ValueError("The approved native Bakery operation scope is invalid")
    engine = OptimizationConsumerService(
        build_default_six_formulation_registry(), authorized_factories=[request.factory_id]
    )
    envelope, receipt, candidate, verification = engine.run_single_objective(request, problem)
    attestation = envelope.operation_attestation
    if (
        envelope.publication_status is not ResultPublicationStatus.PUBLISHED
        or attestation is None
        or not attestation.effective_policy_consistent
        or candidate is None
        or verification is None
        or receipt.recomputed_objective is None
    ):
        raise ValueError("The native execution did not produce a verified publishable result")
    trust = engine.verify_consumer_result(
        envelope, expected_factory_id=request.factory_id, require_operation_attestation=True
    )
    if not trust.trusted:
        raise ValueError("Native optimization evidence could not be verified")
    outcome = OptimizationOutput(
        reference=scope.reference,
        scenario_id=scope.scenario_id,
        solver_status=(
            "optimal"
            if receipt.native_status is NativeTerminationStatus.NATIVE_OPTIMAL
            else "feasible"
        ),
        objective_value=receipt.recomputed_objective,
        operation_digest=attestation.operation_digest,
        attestation_digest=attestation.attestation_digest,
    )
    (directory / "evidence.json").write_text(
        json.dumps(
            {
                "formulation_id": problem.formulation_id,
                "scenario_id": str(scope.scenario_id),
                "synthetic_reference": True,
                "operational_approval": False,
                "outcome": outcome.model_dump(mode="json", exclude={"reference"}),
                "native_receipt": receipt.model_dump(mode="json"),
                "candidate": candidate.model_dump(mode="json"),
                "verification": verification.model_dump(mode="json"),
                "operation_attestation": attestation.model_dump(mode="json"),
            },
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    (directory / "outcome.json").write_text(outcome.model_dump_json(), encoding="utf-8")
    (directory / "staged-reference.json").write_text(
        json.dumps({"reference": str(scope.reference)}), encoding="utf-8"
    )


def main() -> None:
    compute(Path.cwd())

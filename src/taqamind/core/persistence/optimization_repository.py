"""Optimization policies, requests, scenarios, solver attestations, and human approvals."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import (
    HumanOperationalApprovalRecord,
    OptimizationRequestRecord,
    OptimizationResultRecord,
    OptimizationScenarioRecord,
    SolverPolicyRecord,
)
from taqamind.core.persistence.security import raise_mapped_db_error


class OptimizationRepository:
    """Role-separated persistence for OR solver requests, scenarios, and attestations."""

    @staticmethod
    def create_solver_policy(
        conn: Connection,
        *,
        organization_id: UUID,
        solver_engine: str,
        policy_version: str,
        max_time_seconds: int,
        mip_gap_tolerance: Decimal,
        deterministic_seed: int,
        policy_config: dict[str, Any],
        policy_sha256: str,
        is_active: bool = True,
    ) -> SolverPolicyRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO optimization.solver_policies (
                            organization_id, solver_engine, policy_version,
                            max_time_seconds, mip_gap_tolerance, deterministic_seed,
                            policy_config_jsonb, policy_sha256, is_active
                        ) VALUES (
                            :oid, :eng, :pver, :mtime, :gap, :seed,
                            CAST(:cfg AS jsonb), :sha, :active
                        )
                        RETURNING solver_policy_id, organization_id, solver_engine,
                                  policy_version, max_time_seconds, mip_gap_tolerance,
                                  deterministic_seed, policy_config_jsonb, policy_sha256,
                                  is_active, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "eng": solver_engine,
                        "pver": policy_version,
                        "mtime": max_time_seconds,
                        "gap": mip_gap_tolerance,
                        "seed": deterministic_seed,
                        "cfg": json.dumps(policy_config, sort_keys=True),
                        "sha": policy_sha256,
                        "active": is_active,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_solver_policy")
        return SolverPolicyRecord.model_validate(dict(row))

    @staticmethod
    def create_optimization_request(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
        operation_type: str,
        requested_by_user_id: UUID,
        idempotency_key: str,
        request_payload_sha256: str,
        canonical_request_artifact_id: UUID,
        status: str = "queued",
    ) -> OptimizationRequestRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO optimization.optimization_requests (
                            organization_id, factory_id, sector_code, process_code,
                            task_id, operation_type, requested_by_user_id, status,
                            idempotency_key, request_payload_sha256,
                            canonical_request_artifact_id
                        ) VALUES (
                            :oid, :fid, :sec, :proc, :tid, :otype, :uid, :status,
                            :idem, :rsha, :art_id
                        )
                        RETURNING opt_request_id, organization_id, factory_id, sector_code,
                                  process_code, task_id, operation_type,
                                  requested_by_user_id, status, idempotency_key,
                                  request_payload_sha256, canonical_request_artifact_id,
                                  created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                        "otype": operation_type,
                        "uid": requested_by_user_id,
                        "status": status,
                        "idem": idempotency_key,
                        "rsha": request_payload_sha256,
                        "art_id": canonical_request_artifact_id,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_optimization_request")
        return OptimizationRequestRecord.model_validate(dict(row))

    @staticmethod
    def create_optimization_scenario(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        opt_request_id: UUID,
        solver_policy_id: UUID,
        scenario_name: str,
        problem_digest_sha256: str,
        canonical_problem_artifact_id: UUID,
        constraints_summary: dict[str, Any],
    ) -> OptimizationScenarioRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO optimization.optimization_scenarios (
                            organization_id, factory_id, opt_request_id, solver_policy_id,
                            scenario_name, problem_digest_sha256,
                            canonical_problem_artifact_id, constraints_summary_jsonb
                        ) VALUES (
                            :oid, :fid, :orq_id, :pol_id, :sname, :psha, :art_id,
                            CAST(:csum AS jsonb)
                        )
                        RETURNING scenario_id, organization_id, factory_id, opt_request_id,
                                  solver_policy_id, scenario_name, problem_digest_sha256,
                                  canonical_problem_artifact_id,
                                  constraints_summary_jsonb, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "orq_id": opt_request_id,
                        "pol_id": solver_policy_id,
                        "sname": scenario_name,
                        "psha": problem_digest_sha256,
                        "art_id": canonical_problem_artifact_id,
                        "csum": json.dumps(constraints_summary, sort_keys=True),
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_optimization_scenario")
        return OptimizationScenarioRecord.model_validate(dict(row))

    @staticmethod
    def publish_optimization_result(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        opt_request_id: UUID,
        scenario_id: UUID,
        solver_status: str,
        objective_value: Decimal | None,
        effective_policy_consistent: bool,
        operation_digest_sha256: str,
        attestation_digest_sha256: str,
        canonical_attestation_artifact_id: UUID,
    ) -> UUID:
        if objective_value is not None and (
            not isinstance(objective_value, Decimal) or not objective_value.is_finite()
        ):
            raise ValueError("objective_value must be a finite Decimal when provided.")
        try:
            result_id = conn.execute(
                text(
                    """
                    SELECT optimization.publish_optimization_result(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:orq_id AS uuid),
                        CAST(:scen_id AS uuid),
                        CAST(:sstatus AS text),
                        CAST(:obj AS numeric),
                        CAST(:epc AS boolean),
                        CAST(:osha AS text),
                        CAST(:asha AS text),
                        CAST(:art_id AS uuid)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "orq_id": opt_request_id,
                    "scen_id": scenario_id,
                    "sstatus": solver_status,
                    "obj": objective_value,
                    "epc": effective_policy_consistent,
                    "osha": operation_digest_sha256,
                    "asha": attestation_digest_sha256,
                    "art_id": canonical_attestation_artifact_id,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_optimization_result")
        return result_id

    @staticmethod
    def list_optimization_results(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        opt_request_id: UUID | None = None,
        limit: int = 50,
    ) -> list[OptimizationResultRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT opt_result_id, organization_id, factory_id, opt_request_id,
                               scenario_id, solver_status, objective_value,
                               effective_policy_consistent, operation_digest_sha256,
                               attestation_digest_sha256,
                               canonical_attestation_artifact_id,
                               is_approved_operational_decision, source_job_id,
                               published_by_worker_id, published_fencing_token, created_at
                        FROM optimization.optimization_results_and_attestations
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND (CAST(:orq_id AS uuid) IS NULL
                               OR opt_request_id = CAST(:orq_id AS uuid))
                        ORDER BY created_at DESC, opt_result_id DESC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "orq_id": opt_request_id,
                        "lim": lim,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_optimization_results")
        return [OptimizationResultRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def record_human_operational_approval(
        conn: Connection,
        *,
        factory_id: UUID,
        opt_result_id: UUID,
        decision_status: str,
        approval_rationale: str,
        approval_signature_sha256: str,
    ) -> UUID:
        try:
            approval_id = conn.execute(
                text(
                    """
                    SELECT optimization.record_human_operational_approval(
                        CAST(:fid AS uuid),
                        CAST(:res_id AS uuid),
                        CAST(:dstat AS text),
                        CAST(:rat AS text),
                        CAST(:sig AS text)
                    )
                    """
                ),
                {
                    "fid": factory_id,
                    "res_id": opt_result_id,
                    "dstat": decision_status,
                    "rat": approval_rationale,
                    "sig": approval_signature_sha256,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "record_human_operational_approval")
        return approval_id

    @staticmethod
    def list_human_operational_approvals(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, opt_result_id: UUID
    ) -> list[HumanOperationalApprovalRecord]:
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT human_approval_id, organization_id, factory_id,
                               opt_result_id, decision_status, approved_by_user_id,
                               approval_rationale, approval_signature_sha256, decided_at
                        FROM optimization.human_operational_approvals
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND opt_result_id = :res_id
                        ORDER BY decided_at DESC, human_approval_id DESC
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "res_id": opt_result_id},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_human_operational_approvals")
        return [HumanOperationalApprovalRecord.model_validate(dict(r)) for r in rows]

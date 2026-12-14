"""Live HTTP-to-worker verification of the qualified native allocation path."""

import json
import os
from decimal import Decimal
from pathlib import Path
from threading import Event, Thread
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.app import create_app
from taqamind.backend.demo_science import plan_for
from taqamind.backend.postgres_authority import PostgresAuthority
from taqamind.backend.postgres_upload import LocalArtifactIntake
from taqamind.backend.scientific_custody import LocalScientificCustody, LocalScientificScanner
from taqamind.backend.scoped_worker import ScopedScientificWorker
from taqamind.backend.services import BackendService
from taqamind.backend.settings import BackendSettings
from taqamind.core.interfaces import ModelScope
from taqamind.core.persistence import (
    Database,
    DatabaseConfig,
    DatabaseRole,
    OptimizationRepository,
    SessionContextBinder,
)
from taqamind.domains.food_beverage.processes.bakery import TASK_ID
from taqamind.optimization import (
    ConstraintConfiguration,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    SolverConfigurationDescriptor,
    canonical_sha256,
)
from taqamind.optimization.contracts import InputProvenanceRecord, ProvenanceOrigin
from tests.backend.test_live_postgres import ORIGIN, live, login  # noqa: F401
from tests.backend.test_scoped_scientific_execution import pytestmark  # noqa: F401
from tests.core.persistence.test_wp03_scientific_authority_integration import _admit_clean


def test_http_bakery_native_allocation_through_scoped_worker(live, tmp_path):  # noqa: F811
    _exercise_native(live, tmp_path, "allocation")


def test_http_bakery_native_cpsat_through_scoped_worker(live, tmp_path):  # noqa: F811
    _exercise_native(live, tmp_path, "scheduling")


def _exercise_native(database_lab, tmp_path, operation_type):
    _, tenants, roles = database_lab
    tenant = tenants[0]
    org, factory = (UUID(tenant[key]) for key in ("organization_id", "factory_id"))
    base = f"/api/v1/organizations/{org}/factories/{factory}"
    intake = LocalArtifactIntake(roles[DatabaseRole.SCANNER], tmp_path / "blobs")
    authority = PostgresAuthority(
        roles[DatabaseRole.APPLICATION],
        roles[DatabaseRole.AUTH],
        request_key=b"temporary-native-optimization-lab-key" * 2,
        intake=intake,
        scoped_science=True,
    )
    app = create_app(
        BackendSettings(browser_origin=ORIGIN), backend_service=BackendService(authority)
    )
    storage = LocalScientificCustody(intake.store, tmp_path / "scanner")
    scope = ModelScope(
        factory_id=factory, domain="food_beverage", process="bakery", task_id=TASK_ID
    )
    existing = plan_for(scope, "v1.0").operation
    provenance = (
        InputProvenanceRecord(
            origin=ProvenanceOrigin.HYPOTHETICAL_PLANNING,
            external_authority_role="synthetic-reference-owner",
            reference_id="wp03A-synthetic-planning",
        ),
    )
    if operation_type == "allocation":
        instance = existing.instance.model_copy(update={"provenance": provenance})
        solver = existing.solver.model_copy(update={"requested_time_limit_s": 5.0})
        objective = existing.objective
        engine = "highs"
    else:
        instance = OptimizationInstance(
            instance_id="wp03a-bakery-scheduling",
            formulation_id="FB-OR02",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
            unit_declarations={"time": "ticks"},
            constraint_config=ConstraintConfiguration(
                enabled_constraints=(
                    "nonpreemptive",
                    "eligibility",
                    "release",
                    "horizon",
                    "shared_cip_capacity",
                    "prohibited_transitions",
                )
            ),
            parameters={
                "batches": ("B1", "B2"),
                "lines": ("M1", "M2"),
                "eligible_lines": {"B1": ("M1", "M2"), "B2": ("M1",)},
                "proc_ticks": {("B1", "M1"): 4, ("B1", "M2"): 10, ("B2", "M1"): 4},
                "release_ticks": {"B1": 0, "B2": 0},
                "due_ticks": {"B1": 10, "B2": 6},
                "prohibited_transitions": (("B2", "B1", "M1"),),
                "shared_cip_capacity": 1,
                "horizon_ticks": 15,
            },
            provenance=provenance,
        )
        solver = SolverConfigurationDescriptor(
            solver_family="OR_Tools_CP_SAT", requested_time_limit_s=5.0
        )
        objective = ObjectiveSpecification(objective_id="OBJ-FOOD-TARDINESS", unit="ticks")
        engine = "cpsat"
    policy_body = solver.model_dump(mode="json")
    opt = OptimizationExecutionRequest(
        app_job_id=str(uuid4()),
        factory_id=str(factory),
        requested_by=str(tenant["user_id"]),
        instance_digest=instance.instance_digest,
        objective_spec=objective,
        solver_config=solver,
    )
    env = {
        "api": roles[DatabaseRole.APPLICATION],
        "scanner": roles[DatabaseRole.SCANNER],
        "blob_store": intake.store,
    }
    cfg = DatabaseConfig.from_env(
        role=DatabaseRole.WORKER, env_file=os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    )
    with TestClient(app, base_url=ORIGIN) as client, Database(cfg) as worker_db:
        csrf = login(client, tenant).json()["csrf_token"]
        token = client.cookies[COOKIE_NAME]
        req_blob, req_hash = _admit_clean(
            env, tok=token, fac_id=factory, data=opt.to_canonical_json().encode()
        )
        instance_blob, _ = _admit_clean(
            env, tok=token, fac_id=factory, data=instance.to_canonical_json().encode()
        )
        with roles[DatabaseRole.APPLICATION].transaction() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=token)
            policy = OptimizationRepository.create_solver_policy(
                conn,
                organization_id=org,
                solver_engine=engine,
                policy_version=f"wp03-{uuid4().hex[:8]}",
                max_time_seconds=int(solver.requested_time_limit_s),
                mip_gap_tolerance=Decimal(str(solver.requested_mip_rel_gap)),
                deterministic_seed=solver.requested_seed,
                policy_config=policy_body,
                policy_sha256=canonical_sha256(policy_body),
            )
            request = OptimizationRepository.create_optimization_request(
                conn,
                organization_id=org,
                factory_id=factory,
                sector_code="food_beverage",
                process_code="bakery",
                task_id=TASK_ID,
                operation_type=operation_type,
                requested_by_user_id=tenant["user_id"],
                idempotency_key=f"wp03a-native-{operation_type}",
                request_payload_sha256=req_hash,
                canonical_request_artifact_id=req_blob.artifact_id,
            )
            scenario = OptimizationRepository.create_optimization_scenario(
                conn,
                organization_id=org,
                factory_id=factory,
                opt_request_id=request.opt_request_id,
                solver_policy_id=policy.solver_policy_id,
                scenario_name="WP03 Bakery synthetic reference allocation",
                problem_digest_sha256=instance.instance_digest,
                canonical_problem_artifact_id=instance_blob.artifact_id,
                constraints_summary=instance.constraint_config.model_dump(mode="json"),
            )
        submitted = client.post(
            base + "/jobs",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": f"wp03a-native-{operation_type}-v1",
            },
            json={
                "kind": "optimization",
                "task_id": TASK_ID,
                "scenario_id": str(scenario.scenario_id),
            },
        )
        assert submitted.status_code == 202, submitted.text
        worker = ScopedScientificWorker(worker_db, storage, tmp_path / "scratch")
        scanner = LocalScientificScanner(storage, roles[DatabaseRole.SCANNER])
        done = Event()

        def scan():
            while not done.wait(0.02):
                scanner.scan_once()

        scanner_thread = Thread(target=scan)
        scanner_thread.start()
        try:
            assert worker.execute_once()
        finally:
            done.set()
            scanner_thread.join()
            worker.close()
        job = client.get(base + "/jobs/" + submitted.json()["job_id"]).json()
        assert job["state"] == "succeeded", job
        (result,) = job["results"]
        assert result["result_kind"] == "optimization_result"
        fetched = client.get(base + "/optimization-results/" + result["result_id"])
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["approval_required"] is True
        assert fetched.json()["operation_digest"]
        assert fetched.json()["solver_status"] == "optimal"
        if operation_type == "scheduling":
            assert Decimal(str(fetched.json()["objective_value"])) == 0
        if path := os.getenv("TAQAMIND_BE_WP03_JOURNEY_EVIDENCE"):
            (native,) = [
                document
                for blob in storage.store.root_dir.rglob("*.blob")
                if (raw := blob.read_bytes()).startswith(b'{"formulation_id"')
                and (document := json.loads(raw)).get("operation_attestation")
            ]
            target = Path(path).with_name(f"wp03a-native-{operation_type}.json")
            target.write_text(
                json.dumps(
                    {
                        "request": {
                            "kind": "optimization",
                            "task_id": TASK_ID,
                            "scenario_id": str(scenario.scenario_id),
                        },
                        "job": job,
                        "result": fetched.json(),
                        "evidence": native,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

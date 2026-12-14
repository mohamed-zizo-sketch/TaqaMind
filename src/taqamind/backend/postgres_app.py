"""Compose the HTTP Backend with the frozen PostgreSQL authorities."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from taqamind.backend.app import ReadinessProbe, create_app
from taqamind.backend.cei_execution import SyntheticPlanningAuthority
from taqamind.backend.financial_execution import SyntheticEconomicAuthority
from taqamind.backend.postgres_authority import PostgresAuthority
from taqamind.backend.postgres_jobs import JobReference
from taqamind.backend.postgres_training import LocalTrainingPreparation
from taqamind.backend.postgres_upload import LocalArtifactIntake
from taqamind.backend.scientific_custody import LocalScientificCustody, read_bounded
from taqamind.backend.services import BackendService
from taqamind.backend.settings import BackendSettings
from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole

LIVE_VERIFIED_OPERATIONS = frozenset(
    {
        "getLiveness",
        "getReadiness",
        "listScientificTasks",
        "login",
        "getSession",
        "logout",
        "listOrganizations",
        "listFactories",
        "listDatasets",
        "getDataset",
        "listDatasetRevisions",
        "getDatasetReadiness",
        "getModel",
        "getJob",
        "getPrediction",
        "getFinancialResult",
        "getOptimizationResult",
        "getIntegratedDecision",
        "cancelJob",
        "approveDatasetMapping",
        "recordOperationalReview",
    }
)


def describe_postgres_contract(
    app: FastAPI,
    *,
    isolated_artifact_intake: bool,
    customer_intake: bool = False,
    scoped_science: bool = False,
    training_enabled: bool = False,
    economics_enabled: bool = False,
    planning_enabled: bool = False,
) -> None:
    generate = app.openapi

    def openapi() -> dict:
        document = generate()
        document["info"]["x-contract-status"] = "PROVISIONAL_CENTRAL_REVIEW"
        for routes in document["paths"].values():
            for operation in routes.values():
                identifier = operation["operationId"]
                if identifier == "uploadDataset":
                    status = (
                        "IMPLEMENTED_AND_VERIFIED" if isolated_artifact_intake else "UNAVAILABLE"
                    )
                    operation["x-artifact-mode"] = (
                        "isolated_customer_windows_amsi"
                        if customer_intake
                        else "isolated_local_synthetic_only"
                    )
                    if not isolated_artifact_intake:
                        operation["x-availability-reason"] = "approved_artifact_custody_pending"
                elif identifier == "activateModel":
                    status = "IMPLEMENTED_AND_VERIFIED" if training_enabled else "UNAVAILABLE"
                    operation["x-execution-profile"] = "local_bakery" if bp.lab() else "local_synthetic_bakery"
                elif identifier == "submitJob":
                    status = "IMPLEMENTED_AND_VERIFIED" if scoped_science else "UNAVAILABLE"
                    if scoped_science:
                        kinds = ["dataset_readiness"] if bp.lab() else ["dataset_readiness", "optimization"]
                        if training_enabled:
                            kinds.extend(("training", "prediction"))
                            operation["x-prediction-profile"] = ("known_and_new_bakery_batches" if bp.lab() else "known_historical_record_ids_only")
                        if economics_enabled:
                            kinds.append("valuation")
                        if planning_enabled:
                            kinds.append("integrated_decision")
                        operation["x-supported-job-kinds"] = kinds
                        operation["x-execution-profile"] = "local_bakery" if bp.lab() else "local_synthetic_bakery"
                    else:
                        operation["x-availability-reason"] = "worker_artifact_authority_pending"
                else:
                    status = (
                        "IMPLEMENTED_AND_VERIFIED"
                        if identifier in LIVE_VERIFIED_OPERATIONS
                        else "IMPLEMENTED_NOT_VERIFIED"
                    )
                operation["x-implementation-status"] = status
                if identifier in {"getJob", "cancelJob"}:
                    operation["x-result-linkage"] = "canonical_committed_result_collection"
                if identifier == "login":
                    operation["x-mfa"] = "password_only_mfa_enforced_denied"
        login = document["components"]["schemas"]["Login"]
        required = login.setdefault("required", [])
        if "organization_id" not in required:
            required.append("organization_id")
        login["properties"]["organization_id"] = {
            "type": "string",
            "format": "uuid",
            "description": "Exact active organization for the authoritative password sign-in.",
        }
        return document

    app.openapi = openapi


def create_postgres_app() -> FastAPI:
    """Bind production-style roles from deployment settings; no implicit local credentials."""
    settings = BackendSettings.from_environment()
    if settings.browser_origin is None or not settings.browser_origin.startswith("https://"):
        raise ValueError("The PostgreSQL-backed browser application requires an HTTPS origin")
    if any(origin != settings.browser_origin for origin in settings.cors_origins):
        raise ValueError("The PostgreSQL-backed browser application requires same-origin CORS")
    env_file = os.environ.get("TAQAMIND_BACKEND_DATABASE_ENV_FILE")
    key = os.environ.get("TAQAMIND_BACKEND_REQUEST_KEY", "").encode()
    keyring_file = os.environ.get("TAQAMIND_BACKEND_JOB_REFERENCE_KEYS_FILE")
    references = (
        JobReference.from_keyring_file(keyring_file, request_key=key)
        if keyring_file is not None
        else None
    )
    profile = os.environ.get("TAQAMIND_UPLOAD_PROFILE", "academic")
    intake = None
    artifact_root = os.environ.get("TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT")
    if artifact_root is not None:
        if os.environ.get("TAQAMIND_BACKEND_ENVIRONMENT") != "local_database_verification":
            raise ValueError("Local storage requires explicit isolated verification mode")
        from taqamind.backend.customer_intake import CustomerIntake

        if bp.lab() and (
            settings.browser_origin not in {"https://127.0.0.1:4198","https://127.0.0.1:4199"}
            or os.environ.get("TAQAMIND_BACKEND_LOCAL_ECONOMIC_AUTHORITY_FILE")
            or os.environ.get("TAQAMIND_BACKEND_LOCAL_PLANNING_AUTHORITY_FILE")
            or os.environ.get("TAQAMIND_BACKEND_ENABLE_SCOPED_SCIENCE") != "1"
        ):
            raise ValueError("Invalid isolated Bakery environment")
        if profile not in {"academic", "customer",bp.PROFILE}:
            raise ValueError("Invalid upload profile")
        if profile == "customer" and (
            urlsplit(settings.browser_origin).hostname != "127.0.0.1"
            or os.environ.get("TAQAMIND_BACKEND_ENABLE_SCOPED_SCIENCE") == "1"
        ):
            raise ValueError(
                "Customer intake requires an isolated loopback profile without synthetic execution"
            )
        intake_type = CustomerIntake if profile in {"customer",bp.PROFILE} else LocalArtifactIntake
        intake = intake_type(
            Database(DatabaseConfig.from_env(role=DatabaseRole.SCANNER, env_file=env_file)),
            artifact_root,
        )
    scoped_science = os.environ.get("TAQAMIND_BACKEND_ENABLE_SCOPED_SCIENCE") == "1"
    training = None
    prep_root = os.environ.get("TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH")
    spool = os.environ.get("TAQAMIND_BACKEND_LOCAL_SCANNER_SPOOL")
    if scoped_science and intake is not None and prep_root and spool:
        training = LocalTrainingPreparation(
            LocalScientificCustody(intake.store, Path(spool)), Path(prep_root)
        )
    economics = None
    economic_file = os.environ.get("TAQAMIND_BACKEND_LOCAL_ECONOMIC_AUTHORITY_FILE")
    if economic_file is not None:
        if (
            training is None
            or os.environ.get("TAQAMIND_BACKEND_ENVIRONMENT") != "local_database_verification"
            or urlsplit(settings.browser_origin).hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Synthetic economics require explicit loopback-only verification")
        economics = SyntheticEconomicAuthority.model_validate_json(
            read_bounded(Path(economic_file), 16_384)
        )
    planning = None
    planning_file = os.environ.get("TAQAMIND_BACKEND_LOCAL_PLANNING_AUTHORITY_FILE")
    if planning_file is not None:
        if economics is None:
            raise ValueError("Synthetic planning requires explicit local economic authority")
        planning = SyntheticPlanningAuthority.model_validate_json(
            read_bounded(Path(planning_file), 16_384)
        )
    authority = PostgresAuthority(
        Database(DatabaseConfig.from_env(role=DatabaseRole.APPLICATION, env_file=env_file)),
        Database(DatabaseConfig.from_env(role=DatabaseRole.AUTH, env_file=env_file)),
        request_key=key,
        job_references=references,
        intake=intake,
        scoped_science=scoped_science,
        training=training,
        economics=economics,
        planning=planning,
    )

    async def readiness() -> bool:
        await run_in_threadpool(authority.check_connections)
        return True

    @asynccontextmanager
    async def lifespan() -> AsyncIterator[ReadinessProbe]:
        try:
            yield readiness
        finally:
            await run_in_threadpool(authority.close)

    app = create_app(
        settings, readiness_provider=lifespan, backend_service=BackendService(authority)
    )
    describe_postgres_contract(
        app,
        isolated_artifact_intake=intake is not None,
        customer_intake=profile in {"customer",bp.PROFILE} and intake is not None,
        scoped_science=scoped_science,
        training_enabled=training is not None,
        economics_enabled=economics is not None,
        planning_enabled=planning is not None,
    )
    return app

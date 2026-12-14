"""Actual PostgreSQL and HTTP verification on the disposable BE-WP02 cluster."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from time import perf_counter_ns
from uuid import UUID, uuid4

import psutil
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.app import create_app
from taqamind.backend.postgres_app import create_postgres_app
from taqamind.backend.postgres_authority import PostgresAuthority
from taqamind.backend.postgres_upload import LocalArtifactIntake
from taqamind.backend.services import BackendService
from taqamind.backend.settings import BackendSettings
from taqamind.core.persistence import (
    AuthPersistenceRepository,
    Database,
    DatabaseConfig,
    DatabaseRole,
    OperationsRepository,
    ScientificCatalogReconciler,
    SessionContextBinder,
    SigningKeyLifecycleManager,
    TenancyRepository,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("TAQAMIND_RUN_BE_WP02_DB_TESTS") != "1",
    reason="Requires the explicitly marked PostgreSQL 17.12 BE-WP02 lab",
)
ORIGIN = "https://be-wp02.test"
PASSWORD = "synthetic-reference-only-credential"


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    env = os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    databases = {}
    for role in (
        DatabaseRole.AUTH,
        DatabaseRole.APPLICATION,
        DatabaseRole.MAINTENANCE,
        DatabaseRole.MIGRATOR,
        DatabaseRole.SCANNER,
    ):
        cfg = DatabaseConfig.from_env(role=role, env_file=env)
        if (cfg.host, cfg.port, cfg.database) != ("127.0.0.1", 55439, "taqamind"):
            pytest.fail("Refused to seed an unrecognized database")
        databases[role] = Database(cfg)
    migrator, maintenance, auth, api = (
        databases[DatabaseRole.MIGRATOR],
        databases[DatabaseRole.MAINTENANCE],
        databases[DatabaseRole.AUTH],
        databases[DatabaseRole.APPLICATION],
    )
    with migrator.read_transaction() as conn:
        server = conn.execute(
            text("""
            SELECT current_setting('server_version_num'), inet_server_addr() = inet '127.0.0.1',
                pg_catalog.shobj_description(oid, 'pg_database')
            FROM pg_catalog.pg_database WHERE datname = current_database()
        """)
        ).one()
        if tuple(server) != ("170012", True, "TaqaMind disposable DB-WP01 verification"):
            pytest.fail("Refused to seed an unmarked PostgreSQL environment")
    with maintenance.transaction() as conn:
        SigningKeyLifecycleManager.initialize_key(conn)
    with migrator.transaction() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        ScientificCatalogReconciler.sync_to_database(conn)

    intake = LocalArtifactIntake(
        databases[DatabaseRole.SCANNER], tmp_path_factory.mktemp("wp02-local-store")
    )
    authority = PostgresAuthority(
        api, auth, request_key=b"test-only-backend-key" * 2, intake=intake
    )
    repo = AuthPersistenceRepository()
    records = []
    for index in range(2):
        identifier = f"be-wp02-{uuid4().hex[:14]}@example.test"
        with auth.transaction() as conn:
            user = repo.create_user_with_password(
                conn, email=identifier, display_name="Synthetic operator", raw_password=PASSWORD
            )
            organization, _, _ = repo.bootstrap_organization(
                conn,
                slug=f"be-wp02-{uuid4().hex[:12]}",
                display_name=f"Synthetic tenant {index}",
                kms_key_alias="kms/local/wp02-test",
                initial_admin_user_id=user.user_id,
            )
        records.append(
            {
                "identifier": identifier,
                "organization_id": str(organization),
                "user_id": user.user_id,
            }
        )
    app = create_app(
        BackendSettings(browser_origin=ORIGIN), backend_service=BackendService(authority)
    )
    with TestClient(app, base_url=ORIGIN) as client:
        for tenant in records:
            assert login(client, tenant).status_code == 200
            with api.transaction() as conn:
                claims = SessionContextBinder.bind_verified_session(
                    conn, raw_session_token=client.cookies[COOKIE_NAME]
                )
                factory = TenancyRepository.create_factory(
                    conn,
                    organization_id=claims.active_organization_id,
                    sector_code="food_beverage",
                    factory_code="BAKERY1",
                    display_name="Synthetic Bakery",
                )
                TenancyRepository.enable_factory_process(
                    conn,
                    organization_id=claims.active_organization_id,
                    factory_id=factory.factory_id,
                    sector_code="food_beverage",
                    process_code="bakery",
                )
                tenant["factory_id"] = str(factory.factory_id)
    try:
        yield app, records, databases
    finally:
        for database in databases.values():
            database.dispose()


def login(client, tenant, password=PASSWORD):
    return client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={
            "identifier": tenant["identifier"],
            "organization_id": tenant["organization_id"],
            "password": password,
        },
    )


def test_live_login_scope_csrf_logout_and_revocation(live, request_sql_probe):
    app, tenants, databases = live
    first, second = tenants
    monitored, api_events = request_sql_probe(app, databases[DatabaseRole.APPLICATION].engine)
    monitored, auth_events = request_sql_probe(monitored, databases[DatabaseRole.AUTH].engine)
    with TestClient(monitored, base_url=ORIGIN) as client:
        wrong = login(client, first, password="incorrect")
        unknown = login(client, {**first, "identifier": "unknown@example.test"})
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json()["code"] == unknown.json()["code"] == "AUTHENTICATION_REQUIRED"
        assert client.get("/api/v1/auth/session").status_code == 401
        session = login(client, first)
        assert session.status_code == 200
        assert "Secure" in session.headers["set-cookie"]
        assert client.get("/api/v1/auth/session").json()["display_name"] == "Synthetic operator"
        assert (
            client.get("/api/v1/organizations").json()["items"][0]["organization_id"]
            == first["organization_id"]
        )
        for limit in (1, 10, 50, 100):
            factories = client.get(
                f"/api/v1/organizations/{first['organization_id']}/factories?limit={limit}"
            )
            assert factories.status_code == 200
            assert [item["factory_id"] for item in factories.json()["items"]] == [
                first["factory_id"]
            ]
        assert (
            client.get(f"/api/v1/organizations/{second['organization_id']}/factories").status_code
            == 404
        )
        prefix = f"/api/v1/organizations/{first['organization_id']}/factories"
        assert client.get(f"{prefix}/{second['factory_id']}/datasets").status_code == 404
        assert client.get(f"{prefix}/{first['factory_id']}/datasets").json()["items"] == []
        token = client.cookies[COOKIE_NAME]
        assert (
            client.post(
                "/api/v1/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": "x" * 64}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"Origin": ORIGIN, "X-CSRF-Token": session.json()["csrf_token"]},
            ).status_code
            == 204
        )
    with TestClient(app, base_url=ORIGIN) as replay:
        replay.cookies.set(COOKIE_NAME, token)
        assert replay.get("/api/v1/auth/session").status_code == 401

    for found in (api_events, auth_events):
        assert any(event.observations.cursor_executions > 0 for event in found)
    assert all(
        record.observations.cursor_executions <= 3
        for record in api_events
        if record.operation_id == "listFactories"
    )


def test_password_only_login_with_mfa_fails_closed(live):
    app, tenants, databases = live
    tenant = tenants[1]
    with databases[DatabaseRole.AUTH].transaction() as conn:
        conn.execute(
            text("UPDATE identity.users SET mfa_enforced = true WHERE user_id = :id"),
            {"id": tenant["user_id"]},
        )
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            response = login(client, tenant)
            assert response.status_code == 401
            assert COOKIE_NAME not in response.cookies
    finally:
        with databases[DatabaseRole.AUTH].transaction() as conn:
            conn.execute(
                text("UPDATE identity.users SET mfa_enforced = false WHERE user_id = :id"),
                {"id": tenant["user_id"]},
            )


def test_postgres_factory_readiness(live, monkeypatch):
    monkeypatch.setenv("TAQAMIND_BACKEND_BROWSER_ORIGIN", ORIGIN)
    monkeypatch.setenv(
        "TAQAMIND_BACKEND_DATABASE_ENV_FILE", os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    )
    monkeypatch.setenv("TAQAMIND_BACKEND_REQUEST_KEY", "synthetic-only-local-app-request-key")
    with TestClient(create_postgres_app(), base_url=ORIGIN) as client:
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 200


def test_local_csv_upload_mapping_and_durable_status_controls(live):
    super_app, tenants, databases = live
    first = tenants[0]
    factory = UUID(first["factory_id"])
    org = UUID(first["organization_id"])
    base = f"/api/v1/organizations/{org}/factories/{factory}"
    with TestClient(super_app, base_url=ORIGIN) as client:
        session = login(client, first)
        assert session.status_code == 200
        csrf = session.json()["csrf_token"]
        headers = {
            "Origin": ORIGIN,
            "X-CSRF-Token": csrf,
            "Content-Type": "text/csv",
            "X-Filename": "reference.csv",
            "Idempotency-Key": "synthetic-upload",
        }
        query = "?task_id=pre_production_waste_kg&process_code=bakery&synthetic_reference=true"
        invalid = client.post(base + "/datasets" + query, headers=headers, content=b"a,a\n1,2\n")
        assert invalid.status_code == 422
        body = b"mass,waste\n100,5\n"
        first_upload = client.post(base + "/datasets" + query, headers=headers, content=body)
        assert first_upload.status_code == 201, first_upload.text
        uploaded = first_upload.json()
        same = client.post(base + "/datasets" + query, headers=headers, content=body)
        assert same.status_code == 201 and same.json() == uploaded
        assert (
            client.post(
                base + "/datasets" + query, headers=headers, content=b"mass,waste\n100,6\n"
            ).status_code
            == 409
        )
        assert client.get(base + "/datasets/" + uploaded["dataset_id"]).json() == uploaded
        history = client.get(base + "/datasets/" + uploaded["dataset_id"] + "/revisions")
        assert len(history.json()["items"]) == 1
        revision = uploaded["latest_revision_id"]
        assert client.get(base + f"/revisions/{revision}/readiness").status_code == 404
        approval_path = base + f"/revisions/{revision}/mapping-approvals"
        auth_headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        invalid = client.post(
            approval_path,
            headers=auth_headers,
            json={"column_overrides": {"not_a_header": "waste_quantity_kg"}},
        )
        assert invalid.status_code == 422
        valid = {
            "column_overrides": {"mass": "planned_batch_quantity_kg", "waste": "waste_quantity_kg"},
            "source_units": {"mass": "kg", "waste": "kg"},
        }
        approved = client.post(approval_path, headers=auth_headers, json=valid)
        assert approved.status_code == 200, approved.text
        assert (
            client.post(approval_path, headers=auth_headers, json=valid).json() == approved.json()
        )
        with databases[DatabaseRole.APPLICATION].transaction() as conn:
            SessionContextBinder.bind_verified_session(
                conn, raw_session_token=client.cookies[COOKIE_NAME]
            )
            job = OperationsRepository.submit_durable_job(
                conn,
                factory_id=factory,
                job_type="dataset_validation",
                idempotency_key="verification-job",
                dataset_revision_id=UUID(revision),
                payload={"mapping_approval_id": approved.json()["approval_id"]},
            )
        authority = super_app.state.backend_service.authority
        external = authority.job_references.encode(job.job_id, org, factory)
        assert client.get(base + f"/jobs/{external}").json()["state"] == "queued"
        review_path = base + f"/integrated-decisions/{uuid4()}/review"
        rejected = client.post(
            review_path,
            headers={**auth_headers, "Idempotency-Key": "review"},
            json={"evidence_sha256": "a" * 64, "decision": "approved", "rationale": "Synthetic"},
        )
        assert rejected.status_code == 404
        cancelled = client.post(
            base + f"/jobs/{external}/cancellation",
            headers={**auth_headers, "Idempotency-Key": "cancel-verification-job"},
        )
        assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"


def test_concurrent_sessions_and_factory_pagination_with_actual_sql(live, request_sql_probe):
    original, tenants, databases = live
    api = databases[DatabaseRole.APPLICATION]
    auth = databases[DatabaseRole.AUTH]
    wrapper, api_sql = request_sql_probe(original, api.engine)
    wrapper, auth_sql = request_sql_probe(wrapper, auth.engine)
    with TestClient(wrapper, base_url=ORIGIN) as client:
        tokens = []
        for tenant in tenants:
            response = login(client, tenant)
            assert response.status_code == 200
            tokens.append(client.cookies[COOKIE_NAME])
        with api.transaction() as conn:
            claims = SessionContextBinder.bind_verified_session(conn, raw_session_token=tokens[0])
            for index in range(100):
                TenancyRepository.create_factory(
                    conn,
                    organization_id=claims.active_organization_id,
                    sector_code="food_beverage",
                    factory_code=f"PAGE{index:03d}",
                    display_name=f"Synthetic pagination factory {index}",
                )
        client.cookies.clear()

        def timed(case):
            group, index, limit = case
            tenant = tenants[index]
            url = f"/api/v1/organizations/{tenant['organization_id']}/factories?limit={limit}"
            start = perf_counter_ns()
            response = client.get(url, headers={"Cookie": f"{COOKIE_NAME}={tokens[index]}"})
            elapsed = perf_counter_ns() - start
            assert response.status_code == 200
            rows = response.json()["items"]
            assert len(rows) == (limit if index == 0 else 1)
            assert all(row["organization_id"] == tenant["organization_id"] for row in rows)
            return {
                "workload": group,
                "page_size": limit,
                "result_size": len(rows),
                "duration_ns": elapsed,
                "http_status": response.status_code,
                "request_id": response.headers["X-Request-ID"],
            }

        process = psutil.Process()
        cpu_before = process.cpu_times()
        rss_before = process.memory_info().rss
        started = perf_counter_ns()
        with ThreadPoolExecutor(max_workers=8) as pool:
            cases = [
                (name, index, limit)
                for name, index in (
                    ("same_tenant", 0),
                    ("mixed_tenants", 0),
                    ("mixed_tenants", 1),
                )
                for limit in (1, 10, 50, 100)
                for _ in range(8)
            ]
            samples = list(pool.map(timed, cases))
        duration = perf_counter_ns() - started
        cpu_after = process.cpu_times()
        rss_after = process.memory_info().rss
        last = client.get(
            f"/api/v1/organizations/{tenants[0]['organization_id']}/factories",
            params={"limit": 100},
            headers={"Cookie": f"{COOKIE_NAME}={tokens[0]}"},
        )
        first_page = last.json()
        assert first_page["next_cursor"] is not None
        following = client.get(
            f"/api/v1/organizations/{tenants[0]['organization_id']}/factories",
            params={"limit": 100, "cursor": first_page["next_cursor"]},
            headers={"Cookie": f"{COOKIE_NAME}={tokens[0]}"},
        ).json()
        assert len(following["items"]) == 1 and following["next_cursor"] is None
        assert following["items"][0]["factory_id"] not in {
            item["factory_id"] for item in first_page["items"]
        }

    captured = {record.request_id: record for record in api_sql}
    for sample in samples:
        observation = captured[sample.pop("request_id")].observations
        assert observation.business_cursor_executions == 1
        assert observation.session_binding_cursor_executions == 1
        sample["api_sqlalchemy"] = asdict(observation)
    auth_counts = [asdict(row.observations) for row in auth_sql if row.operation_id == "login"]
    assert len(auth_counts) == 2 and all(
        row["business_cursor_executions"] == 4 for row in auth_counts
    )
    if output := os.getenv("TAQAMIND_BE_WP02_MEASUREMENTS"):
        values = sorted(row["duration_ns"] for row in samples)

        def percentile(p):
            return values[(len(values) * p + 99) // 100 - 1]

        report = {
            "environment": "Local PostgreSQL 17.12 with in-process HTTP transport",
            "samples": samples,
            "login_auth_role": auth_counts,
            "client_threads": 8,
            "duration_ns": duration,
            "requests_per_second": len(samples) * 1e9 / duration,
            "p50_ns": percentile(50),
            "p95_ns": percentile(95),
            "p99_ns": percentile(99),
            "unexpected_errors": 0,
            "backend_process_user_cpu_seconds": cpu_after.user - cpu_before.user,
            "backend_process_system_cpu_seconds": cpu_after.system - cpu_before.system,
            "backend_process_rss_before_bytes": rss_before,
            "backend_process_rss_after_bytes": rss_after,
            "wire_round_trips": None,
            "postgres_nested_statements": None,
        }
        Path(output).write_text(json.dumps(report, indent=2), encoding="utf-8")


def test_credentials_changed_during_password_verification_do_not_issue_session(live, monkeypatch):
    from threading import Event

    from taqamind.core.persistence.security import Argon2PasswordHasher

    app, tenants, databases = live
    auth = databases[DatabaseRole.AUTH]
    tenant = tenants[1]
    authority = app.state.backend_service.authority
    started, updated = Event(), Event()

    class PausingHasher(Argon2PasswordHasher):
        def verify_password(self, stored_hash, raw_password):
            assert auth.engine.pool.checkedout() == 0
            valid = super().verify_password(stored_hash, raw_password)
            started.set()
            assert updated.wait(6)
            return valid

    replacement = Argon2PasswordHasher().hash_password("Synthetic replacement password")
    monkeypatch.setattr(authority, "auth_repo", AuthPersistenceRepository(hasher=PausingHasher()))
    with (
        TestClient(app, base_url=ORIGIN) as client,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        future = executor.submit(login, client, tenant)
        try:
            assert started.wait(6)
            with auth.transaction() as conn:
                original = conn.execute(
                    text("SELECT password_hash FROM identity.user_credentials WHERE user_id=:id"),
                    {"id": tenant["user_id"]},
                ).scalar_one()
                conn.execute(
                    text(
                        "UPDATE identity.user_credentials SET password_hash=:hash WHERE user_id=:id"
                    ),
                    {"hash": replacement, "id": tenant["user_id"]},
                )
        finally:
            updated.set()
        try:
            rejected = future.result(timeout=10)
            assert rejected.status_code == 401 and COOKIE_NAME not in rejected.cookies
        finally:
            with auth.transaction() as conn:
                conn.execute(
                    text(
                        "UPDATE identity.user_credentials SET password_hash=:hash WHERE user_id=:id"
                    ),
                    {"hash": original, "id": tenant["user_id"]},
                )


def test_scanner_readiness_and_provisional_contract(live, monkeypatch, tmp_path):
    monkeypatch.setenv("TAQAMIND_BACKEND_BROWSER_ORIGIN", ORIGIN)
    monkeypatch.setenv(
        "TAQAMIND_BACKEND_DATABASE_ENV_FILE", os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    )
    monkeypatch.setenv("TAQAMIND_BACKEND_REQUEST_KEY", "synthetic-only-local-app-request-key")
    monkeypatch.setenv("TAQAMIND_BACKEND_ENVIRONMENT", "local_database_verification")
    monkeypatch.setenv("TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT", str(tmp_path))
    app = create_postgres_app()
    document = app.openapi()
    assert document["openapi"].startswith("3.1.")
    assert document["info"]["x-contract-status"] == "PROVISIONAL_CENTRAL_REVIEW"
    operations = {
        op["operationId"]: op for path in document["paths"].values() for op in path.values()
    }
    submission = operations["submitJob"]
    assert submission["x-implementation-status"] == "UNAVAILABLE"
    assert submission["x-availability-reason"] == "worker_artifact_authority_pending"
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/health/ready").status_code == 200
    monkeypatch.setenv("TAQAMIND_BACKEND_CORS_ORIGINS", "https://foreign.example")
    with pytest.raises(ValueError, match="same-origin CORS"):
        create_postgres_app()


def test_real_loopback_read_latency_during_isolated_compute(live, tmp_path):
    import socket
    import sys
    from datetime import UTC, datetime
    from threading import Event, Thread
    from time import monotonic, sleep

    import httpx
    import uvicorn

    from taqamind.backend.process_supervisor import ProcessJobSupervisor
    from taqamind.backend.worker import JobLease, LeaseLost

    app, tenants, _ = live
    tokens = []
    with TestClient(app, base_url=ORIGIN) as client:
        for tenant in tenants:
            assert login(client, tenant).status_code == 200
            tokens.append(client.cookies[COOKIE_NAME])

    ready_to_sample = Event()
    child = ProcessJobSupervisor(
        lambda *_: [
            sys.executable,
            "-c",
            "from time import monotonic; end=monotonic()+15\nwhile monotonic()<end: pass",
        ],
        scratch_root=tmp_path,
        max_rss_bytes=150 * 1024**2,
        checkpoint_interval=0.2,
    )
    lease = JobLease(uuid4(), "isolated-compute", "unused", datetime.now(UTC), "control", uuid4())
    samples = []
    process = psutil.Process()
    cpu_before = process.cpu_times()
    memory_before = process.memory_info().rss
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=5) as clients:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, access_log=False, log_config=None, proxy_headers=False)
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        compute = None
        try:
            wait_until = monotonic() + 10
            while not server.started and monotonic() < wait_until:
                sleep(0.02)
            assert server.started
            endpoint = f"http://127.0.0.1:{listener.getsockname()[1]}"
            with httpx.Client(base_url=endpoint, timeout=5, trust_env=False) as http:

                def poll(case):
                    workload, tenant_index, page_size = case
                    organization = tenants[tenant_index]["organization_id"]
                    start = perf_counter_ns()
                    response = http.get(
                        f"/api/v1/organizations/{organization}/factories",
                        params={"limit": page_size},
                        headers={"Cookie": f"{COOKIE_NAME}={tokens[tenant_index]}"},
                    )
                    elapsed = perf_counter_ns() - start
                    assert response.status_code == 200
                    items = response.json()["items"]
                    assert all(item["organization_id"] == organization for item in items)
                    return {
                        "workload": workload,
                        "status": response.status_code,
                        "page_size": page_size,
                        "rows": len(items),
                        "duration_ns": elapsed,
                    }

                compute = clients.submit(
                    child, lease, deadline=monotonic() + 12, checkpoint=ready_to_sample.set
                )
                assert ready_to_sample.wait(5)
                started = perf_counter_ns()
                for patterns in (("same_tenant", (0,)), ("cross_tenant", (0, 1))):
                    workload, indices = patterns
                    cases = [
                        (workload, index, page_size)
                        for index in indices
                        for page_size in (1, 10, 50, 100)
                        for _ in range(4)
                    ]
                    samples.extend(clients.map(poll, cases))
                wall = perf_counter_ns() - started
                assert not compute.done()
        finally:
            child.close()
            server.should_exit = True
            thread.join(timeout=8)
        assert not thread.is_alive()
        if compute is not None:
            with pytest.raises(LeaseLost):
                compute.result(timeout=5)

    if output := os.getenv("TAQAMIND_BE_WP02_A_HTTP_OBSERVATIONS"):
        cpu_after = process.cpu_times()
        Path(output).write_text(
            json.dumps(
                {
                    "transport": "uvicorn_loopback_http_tcp_synthetic_only",
                    "workload": "separate local CPU child, no durable scientific dispatch",
                    "samples": samples,
                    "wall_ns": wall,
                    "requests_per_second": len(samples) * 1e9 / wall,
                    "unexpected_errors": 0,
                    "api_cpu_seconds": (cpu_after.user - cpu_before.user)
                    + (cpu_after.system - cpu_before.system),
                    "rss_before_bytes": memory_before,
                    "rss_after_bytes": process.memory_info().rss,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def test_concurrent_isolated_upload_has_one_durable_receipt(live):
    app, tenants, _ = live
    tenant = tenants[1]
    base = f"/api/v1/organizations/{tenant['organization_id']}/factories/{tenant['factory_id']}"
    url = base + (
        "/datasets?task_id=pre_production_waste_kg&process_code=bakery&synthetic_reference=true"
    )
    with TestClient(app, base_url=ORIGIN) as client:
        login_response = login(client, tenant)
        assert login_response.status_code == 200
        headers = {
            "Origin": ORIGIN,
            "X-CSRF-Token": login_response.json()["csrf_token"],
            "Content-Type": "text/csv",
            "X-Filename": "concurrent-synthetic.csv",
            "Idempotency-Key": "same-concurrent-upload",
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            work = [
                pool.submit(client.post, url, headers=headers, content=b"mass,waste\n103,7\n")
                for _ in range(2)
            ]
            first, second = (result.result(timeout=12) for result in work)
        accepted = [result for result in (first, second) if result.status_code == 201]
        assert accepted
        assert all(result.status_code in {201, 409} for result in (first, second))
        uploaded = accepted[0].json()
        assert all(result.json() == uploaded for result in accepted)
        replay = client.post(url, headers=headers, content=b"mass,waste\n103,7\n")
        assert replay.status_code == 201 and replay.json() == uploaded
        for limit in (1, 10, 50, 100):
            page = client.get(base + "/datasets", params={"limit": limit})
            assert page.status_code == 200 and len(page.json()["items"]) == 1
            history = client.get(
                base + f"/datasets/{uploaded['dataset_id']}/revisions",
                params={"limit": limit},
            )
            assert history.status_code == 200
            assert len(history.json()["items"]) == 1
        conflict = client.post(url, headers=headers, content=b"mass,waste\n103,8\n")
        assert conflict.status_code == 409


def test_live_lab_factory_scope_and_query_budget(live, request_sql_probe, monkeypatch):
    # The pagination test adds 100 factories to tenant zero in this module fixture.
    app, (other, tenant), databases = live
    monitored, records = request_sql_probe(app, databases[DatabaseRole.APPLICATION].engine)
    with TestClient(monitored, base_url=ORIGIN) as client:
        assert login(client, tenant).status_code == 200
        monkeypatch.setenv("TAQAMIND_UPLOAD_PROFILE", "bakery_science")
        monkeypatch.setenv("TAQAMIND_BACKEND_ENVIRONMENT", "local_database_verification")
        path = f"/api/v1/organizations/{tenant['organization_id']}/factories"
        response = client.get(path, params={"limit": 1})
        assert response.status_code == 200
        page = response.json()
        assert [item["factory_id"] for item in page["items"]] == [tenant["factory_id"]]
        assert page["next_cursor"] == tenant["factory_id"]
        observed = next(
            row.observations for row in records if row.request_id == response.headers["X-Request-ID"]
        )
        assert observed.business_cursor_executions == 1
        assert observed.session_binding_cursor_executions == 1
        following = client.get(path, params={"limit": 1, "cursor": page["next_cursor"]})
        assert following.json() == {"items": [], "next_cursor": None}
        assert client.get(f"/api/v1/organizations/{other['organization_id']}/factories").status_code == 404

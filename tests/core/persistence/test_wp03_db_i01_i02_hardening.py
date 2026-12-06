"""DB-WP03 live PG17 tests closing DB-I01 (scanner admission) and DB-I02 (trusted separation)."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence import (
    ArtifactLifecycleRepository,
    AuthPersistenceRepository,
    Database,
    DatabaseConfig,
    DatabaseRole,
    IndustrialDataRepository,
    LineagePublicationRow,
    LocalIsolatedArtifactStore,
    OperationsRepository,
    PersistenceError,
    ScientificCatalogReconciler,
    SessionContextBinder,
    SigningKeyLifecycleManager,
    TenancyRepository,
    lineage_manifest_entries,
    scientific_manifest_entry,
)
from tests.core.persistence._publication_v2 import begin_with_entries

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires an explicitly marked disposable foundation database.",
)

ROOT = Path(__file__).resolve().parents[3]


def _make_role_db(role: DatabaseRole) -> Database:
    env_file = os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    cfg = DatabaseConfig.from_env(role=role, env_file=env_file)
    if cfg.host != "127.0.0.1" or cfg.database != "taqamind":
        pytest.fail("Live DB-WP03 hardening tests require local disposable taqamind DB.")
    return Database(cfg)


@pytest.fixture()
def live_hardening_env(tmp_path):
    config = Config(str(ROOT / "alembic.ini"))
    migrator = _make_role_db(DatabaseRole.MIGRATOR)
    with migrator.engine.connect() as conn:
        identity = conn.exec_driver_sql(
            """SELECT session_user, pg_catalog.shobj_description(oid, 'pg_database'),
                      pg_catalog.inet_server_addr() = inet '127.0.0.1'
                 FROM pg_catalog.pg_database WHERE datname = current_database()"""
        ).one()
        if tuple(identity) != (
            "taqamind_migrator",
            "TaqaMind disposable DB-WP01 verification",
            True,
        ):
            pytest.fail("Refused to run live WP03 hardening tests on unmarked DB.")
    command.upgrade(config, "head")

    roles = {
        "migrator": migrator,
        "maint": _make_role_db(DatabaseRole.MAINTENANCE),
        "auth": _make_role_db(DatabaseRole.AUTH),
        "api": _make_role_db(DatabaseRole.APPLICATION),
        "scanner": _make_role_db(DatabaseRole.SCANNER),
        "worker": _make_role_db(DatabaseRole.WORKER),
        "blob_store": LocalIsolatedArtifactStore(tmp_path / "blobs"),
    }
    with roles["maint"].engine.begin() as conn:
        SigningKeyLifecycleManager.initialize_key(conn)
    with migrator.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        ScientificCatalogReconciler.sync_to_database(conn)

    try:
        yield roles
    finally:
        with migrator.engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY"
            )
            conn.exec_driver_sql("DELETE FROM identity.context_signing_keys")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY"
            )
        for key in ("worker", "scanner", "api", "auth", "maint", "migrator"):
            roles[key].dispose()


def _bootstrap_org_factory(env):
    auth_repo = AuthPersistenceRepository()
    with env["auth"].engine.begin() as conn:
        admin = auth_repo.create_user_with_password(
            conn,
            email=f"harden-{uuid4()}@taqamind.example",
            display_name="Hardening Admin",
            raw_password="HardenPassword#2026!",
        )
        org_id, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"harden-org-{uuid4().hex[:8]}",
            display_name="Hardening Org",
            kms_key_alias="kms/local/test",
            initial_admin_user_id=admin.user_id,
        )
        sess = auth_repo.create_session(
            conn,
            user_id=admin.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess.raw_token)
        fac = TenancyRepository.create_factory(
            conn,
            organization_id=org_id,
            sector_code="textile",
            factory_code="TEX-01",
            display_name="Textile Plant 01",
        )
        TenancyRepository.enable_factory_process(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="textile",
            process_code="weaving",
        )

    return org_id, fac.factory_id, admin.user_id, sess.raw_token


def _admit_clean_blob(env, *, api_token: str, factory_id, content: bytes):
    sha = hashlib.sha256(content).hexdigest()
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        handle = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=factory_id,
            content_sha256=sha,
            byte_size=len(content),
            media_type="text/csv",
            kms_key_ref="kms/local/test",
            classification="confidential_customer",
            artifact_scope="factory",
        )
    env["blob_store"].write_staged_blob(
        storage_bucket=handle.storage_bucket,
        storage_key=handle.storage_key,
        storage_generation=handle.storage_generation,
        content=content,
    )
    scan_res = env["blob_store"].verify_and_scan_blob(
        storage_bucket=handle.storage_bucket,
        storage_key=handle.storage_key,
        storage_generation=handle.storage_generation,
    )
    with env["scanner"].engine.begin() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=handle.artifact_id,
            storage_generation=handle.storage_generation,
            verified_sha256=scan_res.verified_sha256,
            verified_byte_size=scan_res.verified_byte_size,
            storage_bucket=handle.storage_bucket,
            storage_key=handle.storage_key,
            scan_status=scan_res.scan_status,
            scanner_attestation_sha256=scan_res.scanner_attestation_sha256,
        )
    return handle, sha


def test_db_i01_finalize_artifact_admission_rejects_nulls_mismatches_and_re_finalization(
    live_hardening_env,
) -> None:
    env = live_hardening_env
    org_id, fac_id, _, api_token = _bootstrap_org_factory(env)
    payload = b"batch,kwh\nB1,110.5\n"
    sha = hashlib.sha256(payload).hexdigest()

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        handle = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=fac_id,
            content_sha256=sha,
            byte_size=len(payload),
            media_type="text/csv",
            kms_key_ref="kms/local/test",
            classification="confidential_customer",
            artifact_scope="factory",
        )

    # 1. Any NULL arg among the 8 parameters is strictly rejected (SQLSTATE 22004).
    with env["scanner"].engine.connect() as conn:
        base_params = {
            "aid": handle.artifact_id,
            "gen": handle.storage_generation,
            "sha": sha,
            "bsz": len(payload),
            "bkt": handle.storage_bucket,
            "key": handle.storage_key,
            "stat": "clean",
            "att": "e" * 64,
        }
        for null_key in base_params:
            bad = dict(base_params)
            bad[null_key] = None
            with pytest.raises(DBAPIError) as exc_info:
                conn.execute(
                    text(
                        """
                        SELECT * FROM industrial.finalize_artifact_admission(
                            CAST(:aid AS uuid), CAST(:gen AS bigint), CAST(:sha AS text),
                            CAST(:bsz AS bigint), CAST(:bkt AS text), CAST(:key AS text),
                            CAST(:stat AS text), CAST(:att AS text)
                        )
                        """
                    ),
                    bad,
                )
            assert exc_info.value.orig.sqlstate == "22004"
            conn.rollback()

    # 2. Mismatched storage_generation / sha / byte_size / bucket / key rejected (55000).
    for field, wrong_val in (
        ("storage_generation", handle.storage_generation + 1),
        ("verified_sha256", ("0" if sha[0] != "0" else "1") + sha[1:]),
        ("verified_byte_size", len(payload) + 1),
        ("storage_bucket", "wrong-bucket"),
        ("storage_key", "wrong/key/path.csv"),
    ):
        kwargs = {
            "artifact_id": handle.artifact_id,
            "storage_generation": handle.storage_generation,
            "verified_sha256": sha,
            "verified_byte_size": len(payload),
            "storage_bucket": handle.storage_bucket,
            "storage_key": handle.storage_key,
            "scan_status": "clean",
            "scanner_attestation_sha256": "a" * 64,
        }
        kwargs[field] = wrong_val
        with env["scanner"].engine.connect() as conn:
            with pytest.raises(PersistenceError) as mismatch_exc:
                ArtifactLifecycleRepository.finalize_admission(conn, **kwargs)
            assert mismatch_exc.value.sqlstate == "55000"
            conn.rollback()

    # 3. Exact 8-arg match succeeds once; second call is rejected as stale (55000).
    with env["scanner"].engine.begin() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=handle.artifact_id,
            storage_generation=handle.storage_generation,
            verified_sha256=sha,
            verified_byte_size=len(payload),
            storage_bucket=handle.storage_bucket,
            storage_key=handle.storage_key,
            scan_status="clean",
            scanner_attestation_sha256="b" * 64,
        )
    with env["scanner"].engine.connect() as conn:
        with pytest.raises(PersistenceError) as refinalize_exc:
            ArtifactLifecycleRepository.finalize_admission(
                conn,
                artifact_id=handle.artifact_id,
                storage_generation=handle.storage_generation,
                verified_sha256=sha,
                verified_byte_size=len(payload),
                storage_bucket=handle.storage_bucket,
                storage_key=handle.storage_key,
                scan_status="quarantined",
                scanner_attestation_sha256="c" * 64,
            )
        assert refinalize_exc.value.sqlstate == "55000"
        conn.rollback()

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        blob = ArtifactLifecycleRepository.get_artifact(
            conn, organization_id=org_id, artifact_id=handle.artifact_id
        )
        assert blob is not None
        assert blob.lifecycle_state == "admitted"
        assert blob.scan_status == "clean"


def test_db_i02_api_direct_insert_blocked_and_broker_publication_verified(
    live_hardening_env,
) -> None:
    env = live_hardening_env
    org_id, fac_id, user_id, api_token = _bootstrap_org_factory(env)
    csv_handle, csv_sha = _admit_clean_blob(
        env, api_token=api_token, factory_id=fac_id, content=b"obs_id,val\no1,12.5\n"
    )
    ev_handle, ev_sha = _admit_clean_blob(
        env, api_token=api_token, factory_id=fac_id, content=b'{"ready":true}\n'
    )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        up = IndustrialDataRepository.record_upload(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="textile",
            process_code="weaving",
            artifact_id=csv_handle.artifact_id,
            uploaded_by_user_id=user_id,
            sanitized_filename="spin.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="textile",
            process_code="weaving",
            task_id="weaving_energy_regression",
            purpose="monitoring",
            display_name="Weaving Monitoring",
        )
        rev = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_id=ds.dataset_id,
            revision_number=1,
            upload_id=up.upload_id,
            artifact_id=csv_handle.artifact_id,
            row_count=1,
            canonical_content_sha256=csv_sha,
            contract_sha256="1" * 64,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=["obs_id", "val"],
        )

    # 1. taqamind_api direct INSERT onto the three trusted evidence tables fails with 42501.
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        for direct_sql in (
            """
            INSERT INTO industrial.validation_and_readiness_records (
                organization_id, factory_id, revision_id, readiness_status,
                blocking_issue_count, warning_count, profile_summary_jsonb,
                evidence_artifact_id, source_job_id, published_by_worker_id,
                published_fencing_token
            ) VALUES (
                :oid, :fid, :rid, 'ready', 0, 0, '{}'::jsonb, :aid, 999, 'spoof', 1
            )
            """,
            """
            INSERT INTO industrial.record_lineage_events (
                organization_id, factory_id, revision_id, record_canonical_id,
                observation_id, row_position, record_sha256, trust_status,
                source_job_id, published_by_worker_id, published_fencing_token
            ) VALUES (
                :oid, :fid, :rid, 'rec-1', 'obs-1', 1, repeat('a', 64),
                'trusted', 999, 'spoof', 1
            )
            """,
            """
            INSERT INTO industrial.observed_measurements (
                organization_id, factory_id, sector_code, process_code,
                revision_id, event_id, observation_id, metric_code,
                measured_value, unit_code, receipt_sha256, measured_at,
                source_job_id, published_by_worker_id, published_fencing_token
            ) VALUES (
                :oid, :fid, 'textile', 'weaving', :rid, 'evt-1', 'obs-1',
                'energy_kwh', 12.5, 'kWh', repeat('b', 64), now(), 999, 'spoof', 1
            )
            """,
        ):
            with pytest.raises(DBAPIError) as denied:
                conn.execute(
                    text(direct_sql),
                    {
                        "oid": org_id,
                        "fid": fac_id,
                        "rid": rev.revision_id,
                        "aid": ev_handle.artifact_id,
                    },
                )
            assert denied.value.orig.sqlstate == "42501"
            conn.rollback()

    # 2. User submits raw observation intake batch + queues 3 trusted jobs.
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        batch = IndustrialDataRepository.submit_observation_batch(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="textile",
            process_code="weaving",
            source_artifact_id=csv_handle.artifact_id,
            submitted_by_user_id=user_id,
            batch_label="spin-batch-01",
            observation_payload_sha256=csv_sha,
            row_count=1,
            dataset_revision_id=rev.revision_id,
        )
        assert (
            len(
                IndustrialDataRepository.list_submitted_observation_batches(
                    conn, organization_id=org_id, factory_id=fac_id
                )
            )
            == 1
        )

        j_val = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="dataset_validation",
            idempotency_key="val-batch-01",
            payload={"revision_id": str(rev.revision_id)},
            dataset_revision_id=rev.revision_id,
        )
        j_lin = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="record_lineage_sync",
            idempotency_key="lin-batch-01",
            payload={"revision_id": str(rev.revision_id)},
            dataset_revision_id=rev.revision_id,
        )
        j_obs = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="observation_verification",
            idempotency_key="obs-batch-01",
            payload={"submission_batch_id": str(batch.submission_batch_id)},
            submission_batch_id=batch.submission_batch_id,
        )

    # 3. Worker atomically claims, opens finalization, publishes, and commits each job.
    worker_id = "db-i02-worker-01"
    for _ in range(3):
        with env["worker"].engine.begin() as wconn:
            job = OperationsRepository.claim_next_durable_job(wconn, worker_id=worker_id)
            assert job is not None
            if job.job_id == j_lin.job_id:
                lineage_rows = (
                    LineagePublicationRow(
                        row_position=0,
                        record_canonical_id="rec-1",
                        observation_id="obs-1",
                        record_sha256=csv_sha,
                        trust_status="verified",
                    ),
                )
                lineage_receipt = OperationsRepository.publish_lineage_manifest_v1(
                    wconn,
                    job_id=job.job_id,
                    fencing_token=job.fencing_token,
                    worker_id=worker_id,
                    revision_id=rev.revision_id,
                    upload_id=up.upload_id,
                    storage_generation=csv_handle.storage_generation,
                    canonical_request_sha256=j_lin.canonical_request_sha256,
                    expected=lineage_manifest_entries(lineage_rows),
                    rows=lineage_rows,
                )
                assert lineage_receipt.finalization_state == "committed"
                continue
            if job.job_id == j_val.job_id:
                begin_with_entries(
                    wconn,
                    job,
                    worker_id,
                    scientific_manifest_entry(
                        "dataset_validation_readiness",
                        {
                            "revision_id": rev.revision_id,
                            "readiness_status": "ready",
                            "blocking_issue_count": 0,
                            "warning_count": 0,
                            "profile_summary_jsonb": {"rows": 1},
                            "evidence_artifact_id": ev_handle.artifact_id,
                            "evidence_artifact_sha256": ev_sha,
                        },
                    ),
                )
                IndustrialDataRepository.publish_validation_readiness(
                    wconn,
                    job_id=job.job_id,
                    fencing_token=job.fencing_token,
                    worker_id=worker_id,
                    revision_id=rev.revision_id,
                    readiness_status="ready",
                    blocking_issue_count=0,
                    warning_count=0,
                    profile_summary={"rows": 1},
                    evidence_artifact_id=ev_handle.artifact_id,
                    evidence_sha256="3" * 64,
                )
            else:
                assert job.job_id == j_obs.job_id
                measurement = dict(
                    revision_id=rev.revision_id,
                    event_id="evt-1",
                    observation_id="obs-1",
                    metric_code="energy_kwh",
                    measured_value=Decimal("12.500000"),
                    unit_code="kWh",
                    receipt_sha256="4" * 64,
                    measured_at=datetime.now(UTC),
                    is_synthetic_reference=False,
                )
                begin_with_entries(
                    wconn,
                    job,
                    worker_id,
                    scientific_manifest_entry(
                        "verified_observed_measurement",
                        measurement,
                    ),
                )
                IndustrialDataRepository.publish_verified_observed_measurement(
                    wconn,
                    job_id=job.job_id,
                    fencing_token=job.fencing_token,
                    worker_id=worker_id,
                    submission_batch_id=batch.submission_batch_id,
                    **measurement,
                )
            receipt = OperationsRepository.commit_job_finalization(
                wconn,
                job_id=job.job_id,
                fencing_token=job.fencing_token,
                worker_id=worker_id,
            )
            assert receipt.job_status == "succeeded"

    # 4. Spoofed worker/fencing publication fails cleanly (55000).
    with env["worker"].engine.connect() as wconn:
        with pytest.raises(PersistenceError) as spoof_exc:
            IndustrialDataRepository.publish_verified_observed_measurement(
                wconn,
                job_id=j_obs.job_id,
                fencing_token=999,
                worker_id="attacker-worker",
                submission_batch_id=batch.submission_batch_id,
                revision_id=rev.revision_id,
                event_id="evt-2",
                observation_id="obs-2",
                metric_code="energy_kwh",
                measured_value=Decimal("99.000000"),
                unit_code="kWh",
                receipt_sha256="9" * 64,
                measured_at=datetime.now(UTC),
            )
        assert spoof_exc.value.sqlstate == "55000"
        wconn.rollback()

    # 5. API user can read verified rows and provenance metadata.
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        ready = IndustrialDataRepository.get_latest_readiness(
            conn, organization_id=org_id, factory_id=fac_id, revision_id=rev.revision_id
        )
        assert ready is not None and ready.source_job_id == j_val.job_id
        lineage = IndustrialDataRepository.list_record_lineage_events(
            conn, organization_id=org_id, factory_id=fac_id, revision_id=rev.revision_id
        )
        assert len(lineage) == 1 and lineage[0].source_job_id == j_lin.job_id
        meas = IndustrialDataRepository.list_observed_measurements(
            conn, organization_id=org_id, factory_id=fac_id
        )
        assert len(meas) == 1 and meas[0].source_job_id == j_obs.job_id

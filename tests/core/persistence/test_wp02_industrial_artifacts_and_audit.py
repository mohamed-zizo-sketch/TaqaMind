"""Live PG17 tests for industrial workflows, artifact security, deletion races, and audit."""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence import (
    ArtifactLifecycleRepository,
    AuditRepository,
    AuthPersistenceRepository,
    Database,
    DatabaseAuthorizationError,
    DatabaseConfig,
    DatabaseIntegrityError,
    DatabaseRole,
    IndustrialDataRepository,
    LocalIsolatedArtifactStore,
    OperationsRepository,
    PersistenceError,
    ScientificCatalogReconciler,
    SessionContextBinder,
    SigningKeyLifecycleManager,
    TenancyRepository,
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
        pytest.fail("Live industrial/audit tests require local disposable taqamind DB.")
    return Database(cfg)


@pytest.fixture()
def live_industrial_env(tmp_path):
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
            pytest.fail("Refused to run live WP02 tests against unmarked database.")
    command.upgrade(config, "head")

    roles = {
        "migrator": migrator,
        "maint": _make_role_db(DatabaseRole.MAINTENANCE),
        "auth": _make_role_db(DatabaseRole.AUTH),
        "api": _make_role_db(DatabaseRole.APPLICATION),
        "scanner": _make_role_db(DatabaseRole.SCANNER),
        "worker": _make_role_db(DatabaseRole.WORKER),
        "audit_writer": _make_role_db(DatabaseRole.AUDIT_WRITER),
        "audit_exporter": _make_role_db(DatabaseRole.AUDIT_EXPORTER),
        "monitor": _make_role_db(DatabaseRole.MONITOR),
        "blob_store": LocalIsolatedArtifactStore(tmp_path / "blobs"),
    }

    with roles["maint"].engine.begin() as conn:
        SigningKeyLifecycleManager.initialize_key(conn)
    with migrator.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        proc_cnt, task_cnt = ScientificCatalogReconciler.sync_to_database(conn)
        assert proc_cnt == 8 and task_cnt == 16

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
        for key in (
            "monitor",
            "audit_exporter",
            "audit_writer",
            "worker",
            "scanner",
            "api",
            "auth",
            "maint",
            "migrator",
        ):
            roles[key].dispose()


def _admit_and_scan_clean(
    env, *, api_token: str, factory_id, content: bytes, artifact_scope="factory"
):
    content_sha = hashlib.sha256(content).hexdigest()
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        handle = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=factory_id,
            content_sha256=content_sha,
            byte_size=len(content),
            media_type="text/csv",
            kms_key_ref="kms/local/test",
            classification="confidential_customer",
            artifact_scope=artifact_scope,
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
    return handle


def test_three_sector_industrial_workflow_immutability_and_fk_guards(live_industrial_env) -> None:
    env = live_industrial_env
    auth_repo = AuthPersistenceRepository()

    with env["auth"].engine.begin() as conn:
        admin = auth_repo.create_user_with_password(
            conn,
            email=f"ind_adm+{uuid4().hex[:8]}@example.com",
            display_name="Ind Admin",
            raw_password="Password-Industrial-99!",
        )
        viewer = auth_repo.create_user_with_password(
            conn,
            email=f"ind_view+{uuid4().hex[:8]}@example.com",
            display_name="Ind Viewer",
            raw_password="Password-Industrial-99!",
        )
        org_id, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"ind-org-{uuid4().hex[:6]}",
            display_name="Industrial Org",
            kms_key_alias="kms/ind",
            initial_admin_user_id=admin.user_id,
        )
        api_sess = auth_repo.create_session(
            conn,
            user_id=admin.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    sector_cases = [
        ("textile", "weaving", "weaving_waste_regression"),
        ("iron_manufacturing", "eaf_meltshop", "eaf_metallic_waste_loss_prediction"),
        ("food_beverage", "bakery", "pre_production_waste_kg"),
    ]
    factories = {}
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        viewer_role = TenancyRepository.get_role_id(
            conn, organization_id=org_id, role_code="plant_viewer"
        )
        assert viewer_role is not None
        viewer_mem = TenancyRepository.assign_membership(
            conn, user_id=viewer.user_id, role_id=viewer_role
        )
        for sec, proc, _ in sector_cases:
            fac = TenancyRepository.create_factory(
                conn,
                organization_id=org_id,
                sector_code=sec,
                factory_code=f"{sec[:3].upper()}-1",
                display_name=f"{sec} factory",
            )
            TenancyRepository.enable_factory_process(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                sector_code=sec,
                process_code=proc,
            )
            TenancyRepository.grant_factory_access(
                conn, membership_id=viewer_mem, factory_id=fac.factory_id, access_level="viewer"
            )
            factories[sec] = fac

    with env["auth"].engine.begin() as conn:
        viewer_sess = auth_repo.create_session(
            conn,
            user_id=viewer.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    # Cross-sector / cross-process task mismatch rejected by FK.
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        with pytest.raises(DatabaseIntegrityError) as fk_exc:
            IndustrialDataRepository.create_dataset(
                conn,
                organization_id=org_id,
                factory_id=factories["textile"].factory_id,
                sector_code="textile",
                process_code="weaving",
                task_id="eaf_metallic_waste_loss_prediction",
                purpose="training",
                display_name="Invalid Cross Sector",
            )
        assert fk_exc.value.sqlstate == "23503"
        conn.rollback()

    # Full lineage workflow in textile + dataset creation in iron & food_beverage.
    for sec, proc, tid in sector_cases:
        fac = factories[sec]
        csv_handle = _admit_and_scan_clean(
            env,
            api_token=api_sess.raw_token,
            factory_id=fac.factory_id,
            content=f"batch,kwh,waste\nB1,120.5,4.25\n#{sec}\n".encode(),
        )
        evidence_bytes = f'{{"sector":"{sec}"}}'.encode()
        ev_handle = _admit_and_scan_clean(
            env,
            api_token=api_sess.raw_token,
            factory_id=fac.factory_id,
            content=evidence_bytes,
        )
        with env["api"].engine.begin() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
            up = IndustrialDataRepository.record_upload(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                sector_code=sec,
                process_code=proc,
                artifact_id=csv_handle.artifact_id,
                uploaded_by_user_id=admin.user_id,
                sanitized_filename=f"{sec}.csv",
            )
            ds = IndustrialDataRepository.create_dataset(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                sector_code=sec,
                process_code=proc,
                task_id=tid,
                purpose="training",
                display_name=f"{sec} Dataset",
            )
            rev1 = IndustrialDataRepository.register_dataset_revision(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                dataset_id=ds.dataset_id,
                revision_number=1,
                upload_id=up.upload_id,
                artifact_id=csv_handle.artifact_id,
                row_count=1,
                canonical_content_sha256="a" * 64,
                contract_sha256="b" * 64,
                schema_fingerprint_sha256="c" * 64,
                feature_identities=["batch", "kwh", "waste"],
            )
            rev2 = IndustrialDataRepository.register_dataset_revision(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                dataset_id=ds.dataset_id,
                revision_number=2,
                upload_id=up.upload_id,
                artifact_id=csv_handle.artifact_id,
                row_count=1,
                canonical_content_sha256="d" * 64,
                contract_sha256="e" * 64,
                schema_fingerprint_sha256="f" * 64,
                feature_identities=["batch", "kwh", "waste"],
                parent_revision_id=rev1.revision_id,
            )
            assert rev2.parent_revision_id == rev1.revision_id
            IndustrialDataRepository.record_revision_status_event(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                revision_id=rev2.revision_id,
                status="ready",
                changed_by_user_id=admin.user_id,
                reason="Validated cleanly",
            )
            IndustrialDataRepository.record_mapping_approval(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                revision_id=rev2.revision_id,
                mapping_spec={"kwh": "energy_kwh"},
                unit_conversions={"kwh": 1.0},
                spec_sha256="1" * 64,
                approved_by_user_id=admin.user_id,
            )
            batch = IndustrialDataRepository.submit_observation_batch(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                sector_code=sec,
                process_code=proc,
                source_artifact_id=ev_handle.artifact_id,
                submitted_by_user_id=admin.user_id,
                batch_label=f"batch-{sec}-1",
                observation_payload_sha256="2" * 64,
                row_count=1,
                dataset_revision_id=rev2.revision_id,
            )
            val_job = OperationsRepository.submit_durable_job(
                conn,
                factory_id=fac.factory_id,
                job_type="dataset_validation",
                idempotency_key=f"val-{sec}-1",
                payload={"revision_id": str(rev2.revision_id)},
                dataset_revision_id=rev2.revision_id,
            )
            obs_job = OperationsRepository.submit_durable_job(
                conn,
                factory_id=fac.factory_id,
                job_type="observation_verification",
                idempotency_key=f"obs-{sec}-1",
                payload={"submission_batch_id": str(batch.submission_batch_id)},
                submission_batch_id=batch.submission_batch_id,
            )

        for _ in range(2):
            with env["worker"].engine.begin() as wconn:
                claimed = OperationsRepository.claim_next_durable_job(
                    wconn, worker_id=f"wp02-compat-worker-{sec}"
                )
                assert claimed is not None
                worker = f"wp02-compat-worker-{sec}"
                if claimed.job_id == val_job.job_id:
                    begin_with_entries(
                        wconn,
                        claimed,
                        worker,
                        scientific_manifest_entry(
                            "dataset_validation_readiness",
                            {
                                "revision_id": rev2.revision_id,
                                "readiness_status": "ready",
                                "blocking_issue_count": 0,
                                "warning_count": 0,
                                "profile_summary_jsonb": {"rows": 1},
                                "evidence_artifact_id": ev_handle.artifact_id,
                                "evidence_artifact_sha256": hashlib.sha256(
                                    evidence_bytes
                                ).hexdigest(),
                            },
                        ),
                    )
                    IndustrialDataRepository.publish_validation_readiness(
                        wconn,
                        job_id=claimed.job_id,
                        fencing_token=claimed.fencing_token,
                        worker_id=f"wp02-compat-worker-{sec}",
                        revision_id=rev2.revision_id,
                        readiness_status="ready",
                        blocking_issue_count=0,
                        warning_count=0,
                        profile_summary={"rows": 1},
                        evidence_artifact_id=ev_handle.artifact_id,
                        evidence_sha256="5" * 64,
                    )
                else:
                    assert claimed.job_id == obs_job.job_id
                    measurement = dict(
                        revision_id=rev2.revision_id,
                        event_id=f"evt-{sec}-1",
                        observation_id=f"obs-{sec}-1",
                        metric_code="waste_kg",
                        measured_value=Decimal("4.250000"),
                        unit_code="kg",
                        receipt_sha256="2" * 64,
                        measured_at=datetime.now(UTC),
                        is_synthetic_reference=False,
                    )
                    begin_with_entries(
                        wconn,
                        claimed,
                        worker,
                        scientific_manifest_entry(
                            "verified_observed_measurement",
                            measurement,
                        ),
                    )
                    IndustrialDataRepository.publish_verified_observed_measurement(
                        wconn,
                        job_id=claimed.job_id,
                        fencing_token=claimed.fencing_token,
                        worker_id=f"wp02-compat-worker-{sec}",
                        submission_batch_id=batch.submission_batch_id,
                        **measurement,
                    )
                OperationsRepository.commit_job_finalization(
                    wconn,
                    job_id=claimed.job_id,
                    fencing_token=claimed.fencing_token,
                    worker_id=f"wp02-compat-worker-{sec}",
                )

        with env["api"].engine.begin() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
            obs_rows = IndustrialDataRepository.list_observed_measurements(
                conn, organization_id=org_id, factory_id=fac.factory_id
            )
            assert any(r.measured_value == Decimal("4.250000") for r in obs_rows)

    # Viewer cannot approve mapping/unit (RLS 42501).
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=viewer_sess.raw_token)
        with pytest.raises(DatabaseAuthorizationError):
            IndustrialDataRepository.record_mapping_approval(
                conn,
                organization_id=org_id,
                factory_id=factories["food_beverage"].factory_id,
                revision_id=rev2.revision_id,
                mapping_spec={},
                unit_conversions={},
                spec_sha256="3" * 64,
                approved_by_user_id=viewer.user_id,
            )
        conn.rollback()

    # Immutability trigger blocks UPDATE/DELETE on immutable evidence tables.
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        for sql_stmt in (
            "UPDATE industrial.dataset_revision_status_events SET reason = 'tamper'",
            "DELETE FROM industrial.mapping_and_unit_approvals",
            "UPDATE industrial.validation_and_readiness_records SET blocking_issue_count = 9",
        ):
            with pytest.raises(DBAPIError) as imm_exc:
                conn.exec_driver_sql(sql_stmt)
            assert imm_exc.value.orig.sqlstate in ("55000", "42501")
            conn.rollback()


def test_artifact_role_separation_reference_guards_legal_hold_and_deletion_race(
    live_industrial_env,
) -> None:
    env = live_industrial_env
    auth_repo = AuthPersistenceRepository()
    with env["auth"].engine.begin() as conn:
        admin = auth_repo.create_user_with_password(
            conn,
            email=f"art_adm+{uuid4().hex[:8]}@example.com",
            display_name="Artifact Admin",
            raw_password="Password-Art-99!",
        )
        org_id, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"art-org-{uuid4().hex[:6]}",
            display_name="Art Org",
            kms_key_alias="kms/art",
            initial_admin_user_id=admin.user_id,
        )
        api_sess = auth_repo.create_session(
            conn,
            user_id=admin.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        fac1 = TenancyRepository.create_factory(
            conn,
            organization_id=org_id,
            sector_code="textile",
            factory_code="ART-F1",
            display_name="Art Factory 1",
        )
        TenancyRepository.enable_factory_process(
            conn,
            organization_id=org_id,
            factory_id=fac1.factory_id,
            sector_code="textile",
            process_code="weaving",
        )
        fac2 = TenancyRepository.create_factory(
            conn,
            organization_id=org_id,
            sector_code="textile",
            factory_code="ART-F2",
            display_name="Art Factory 2",
        )
        pending_handle = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=fac1.factory_id,
            content_sha256="a" * 64,
            byte_size=12,
            media_type="text/csv",
            kms_key_ref="kms/art",
            classification="confidential_customer",
        )
        org_wide_handle = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=None,
            content_sha256="b" * 64,
            byte_size=12,
            media_type="application/json",
            kms_key_ref="kms/art",
            classification="confidential_customer",
            artifact_scope="organization",
        )

    # Role separation: API cannot finalize scan; scanner cannot read tenant tables (42501).
    with env["api"].engine.connect() as conn:
        with pytest.raises(DatabaseAuthorizationError) as denied_fin:
            ArtifactLifecycleRepository.finalize_admission(
                conn,
                artifact_id=pending_handle.artifact_id,
                storage_generation=pending_handle.storage_generation,
                verified_sha256="a" * 64,
                verified_byte_size=12,
                storage_bucket=pending_handle.storage_bucket,
                storage_key=pending_handle.storage_key,
                scan_status="clean",
                scanner_attestation_sha256="c" * 64,
            )
        assert denied_fin.value.sqlstate == "42501"
        conn.rollback()

    with env["scanner"].engine.connect() as conn:
        with pytest.raises(DBAPIError) as denied_scan:
            conn.exec_driver_sql("SELECT 1 FROM industrial.upload_records")
        assert denied_scan.value.orig.sqlstate == "42501"
        conn.rollback()

    # Scanner finalizes org_wide_handle clean.
    with env["scanner"].engine.begin() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=org_wide_handle.artifact_id,
            storage_generation=org_wide_handle.storage_generation,
            verified_sha256="b" * 64,
            verified_byte_size=12,
            storage_bucket=org_wide_handle.storage_bucket,
            storage_key=org_wide_handle.storage_key,
            scan_status="clean",
            scanner_attestation_sha256="d" * 64,
        )

    # Pending artifact and org-wide artifact refused on factory upload.
    for bad_aid in (pending_handle.artifact_id, org_wide_handle.artifact_id):
        with env["api"].engine.connect() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
            with pytest.raises(PersistenceError):
                IndustrialDataRepository.record_upload(
                    conn,
                    organization_id=org_id,
                    factory_id=fac1.factory_id,
                    sector_code="textile",
                    process_code="weaving",
                    artifact_id=bad_aid,
                    uploaded_by_user_id=admin.user_id,
                    sanitized_filename="bad.csv",
                )
            conn.rollback()

    # Wrong-factory clean artifact refused on fac2 upload.
    clean_fac1 = _admit_and_scan_clean(
        env, api_token=api_sess.raw_token, factory_id=fac1.factory_id, content=b"clean-f1"
    )
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        with pytest.raises(PersistenceError):
            IndustrialDataRepository.record_upload(
                conn,
                organization_id=org_id,
                factory_id=fac2.factory_id,
                sector_code="textile",
                process_code="weaving",
                artifact_id=clean_fac1.artifact_id,
                uploaded_by_user_id=admin.user_id,
                sanitized_filename="wrong-fac.csv",
            )
        conn.rollback()

    # Legal hold blocks deletion until released, then generation-fenced deletion succeeds.
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        hold_id = AuditRepository.place_legal_hold(
            conn, scope_type="organization", scope_id=str(org_id), reason_code="litigation"
        )
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        with pytest.raises(PersistenceError):
            ArtifactLifecycleRepository.mark_deletion_eligible(
                conn, artifact_id=clean_fac1.artifact_id
            )
        conn.rollback()
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        assert AuditRepository.release_legal_hold(conn, legal_hold_id=hold_id) is True

    # Barrier-synchronized race: Thread A tries mark_deletion_eligible while Thread B tries
    # record_upload on clean_fac1.
    barrier = Barrier(2)

    def _race_delete() -> str:
        barrier.wait(timeout=10)
        try:
            with env["api"].engine.begin() as conn:
                SessionContextBinder.bind_verified_session(
                    conn, raw_session_token=api_sess.raw_token
                )
                ArtifactLifecycleRepository.mark_deletion_eligible(
                    conn, artifact_id=clean_fac1.artifact_id
                )
            return "deleted_eligible"
        except PersistenceError:
            return "delete_blocked"

    def _race_attach() -> str:
        barrier.wait(timeout=10)
        try:
            with env["api"].engine.begin() as conn:
                SessionContextBinder.bind_verified_session(
                    conn, raw_session_token=api_sess.raw_token
                )
                IndustrialDataRepository.record_upload(
                    conn,
                    organization_id=org_id,
                    factory_id=fac1.factory_id,
                    sector_code="textile",
                    process_code="weaving",
                    artifact_id=clean_fac1.artifact_id,
                    uploaded_by_user_id=admin.user_id,
                    sanitized_filename="race.csv",
                )
            return "attached"
        except PersistenceError:
            return "attach_blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_del = pool.submit(_race_delete)
        f_att = pool.submit(_race_attach)
        del_res = f_del.result(timeout=20)
        att_res = f_att.result(timeout=20)
    assert (del_res == "deleted_eligible" and att_res == "attach_blocked") or (
        del_res == "delete_blocked" and att_res == "attached"
    )

    # Complete deletion lifecycle on a separate unreferenced clean artifact with wrong fence check.
    del_art = _admit_and_scan_clean(
        env, api_token=api_sess.raw_token, factory_id=fac1.factory_id, content=b"to-delete"
    )
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        assert (
            ArtifactLifecycleRepository.mark_deletion_eligible(
                conn, artifact_id=del_art.artifact_id
            )
            is True
        )
    with env["worker"].engine.begin() as conn:
        lease = ArtifactLifecycleRepository.begin_deletion(
            conn, artifact_id=del_art.artifact_id, worker_id="worker-1"
        )
        assert (
            ArtifactLifecycleRepository.complete_deletion(
                conn,
                artifact_id=del_art.artifact_id,
                storage_generation=lease.storage_generation,
                fence_token=lease.deletion_fence_token + 999,
            )
            is False
        )
        assert env["blob_store"].delete_blob_generation(
            storage_bucket=lease.storage_bucket,
            storage_key=lease.storage_key,
            storage_generation=lease.storage_generation,
        )
        assert (
            ArtifactLifecycleRepository.complete_deletion(
                conn,
                artifact_id=del_art.artifact_id,
                storage_generation=lease.storage_generation,
                fence_token=lease.deletion_fence_token,
            )
            is True
        )


def test_audit_hash_chain_partitioning_checkpoint_and_redaction(live_industrial_env) -> None:
    env = live_industrial_env
    auth_repo = AuthPersistenceRepository()
    with env["auth"].engine.begin() as conn:
        admin = auth_repo.create_user_with_password(
            conn,
            email=f"aud_adm+{uuid4().hex[:8]}@example.com",
            display_name="Audit Admin",
            raw_password="Password-Audit-99!",
        )
        org_a, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"aud-a-{uuid4().hex[:6]}",
            display_name="Audit Org A",
            kms_key_alias="kms/auda",
            initial_admin_user_id=admin.user_id,
        )
        api_sess = auth_repo.create_session(
            conn,
            user_id=admin.user_id,
            organization_id=org_a,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    scope = f"org:{org_a}"
    with env["audit_writer"].engine.begin() as conn:
        e1 = AuditRepository.append_event(
            conn,
            chain_scope=scope,
            actor_role="taqamind_api",
            event_category="auth",
            action_code="auth.login",
            outcome="allow",
            organization_id=org_a,
            actor_user_id=admin.user_id,
            metadata={"password": "MUST_NOT_LEAK_PASSWORD", "note": "ok"},
            occurred_at=datetime(2026, 12, 5, 12, 0, tzinfo=UTC),
        )
        e2 = AuditRepository.append_event(
            conn,
            chain_scope=scope,
            actor_role="taqamind_api",
            event_category="data_access",
            action_code="dataset.register",
            outcome="allow",
            organization_id=org_a,
            actor_user_id=admin.user_id,
            metadata={"raw_token": "MUST_NOT_LEAK_TOKEN", "dataset": "ds1"},
            occurred_at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
        )
        assert e2.chain_seq == e1.chain_seq + 1

    with env["audit_exporter"].engine.begin() as conn:
        check = AuditRepository.verify_chain(conn, chain_scope=scope)
        assert check.verified is True
        assert check.event_count == 2
        cp_id = AuditRepository.record_export_checkpoint(
            conn,
            partition_name="security_audit_events_2026_12",
            chain_scope=scope,
            external_worm_uri="worm://bucket/2026_12/seg1.parquet",
        )
        assert cp_id >= 1

    # API role with audit:read sees redacted org events; cannot mutate/delete audit trail.
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_sess.raw_token)
        events = AuditRepository.list_org_audit_events(conn, organization_id=org_a)
        assert len(events) == 2
        serialized = str(events)
        assert "MUST_NOT_LEAK_PASSWORD" not in serialized
        assert "MUST_NOT_LEAK_TOKEN" not in serialized
        for mut in (
            "UPDATE audit.security_audit_events SET outcome = 'tampered'",
            "DELETE FROM audit.security_audit_events",
        ):
            with pytest.raises(DBAPIError) as denied:
                conn.exec_driver_sql(mut)
            assert denied.value.orig.sqlstate in ("42501", "55000")
            conn.rollback()

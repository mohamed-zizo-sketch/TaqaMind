"""DB-WP03-A canonical encoding, publication, and authentication acceptance."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from taqamind.core.persistence import (
    AuthPersistenceRepository,
    Database,
    DatabaseAuthorizationError,
    DatabaseIntegrityError,
    IndustrialDataRepository,
    LineagePublicationRow,
    OperationsRepository,
    SessionContextBinder,
    TenancyRepository,
    lineage_manifest_entries,
    lineage_manifest_sha256,
)
from taqamind.core.persistence.security import Argon2PasswordHasher
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    _admit_clean_blob,
    _bootstrap_org_factory,
)
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    live_hardening_env as live_hardening_env,
)

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires the marked disposable DB-WP03 server.",
)


@pytest.fixture
def lineage(live_hardening_env, request):
    deadline, lease, *cardinality = getattr(request, "param", (3600, 120))
    count = cardinality[0] if cardinality else 2
    env = live_hardening_env
    oid, fid, uid, token = _bootstrap_org_factory(env)
    content = b"obs,val\na,1\nb,2\n"
    if cardinality:
        content = ("obs,val\n" + "".join(f"رصد-{i},{i}\n" for i in range(count))).encode()
    blob, digest = _admit_clean_blob(env, api_token=token, factory_id=fid, content=content)
    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        up = IndustrialDataRepository.record_upload(
            c,
            organization_id=oid,
            factory_id=fid,
            sector_code="textile",
            process_code="weaving",
            artifact_id=blob.artifact_id,
            uploaded_by_user_id=uid,
            sanitized_filename="synthetic-v1.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            c,
            organization_id=oid,
            factory_id=fid,
            sector_code="textile",
            process_code="weaving",
            task_id="weaving_energy_regression",
            purpose="monitoring",
            display_name="V1 Synthetic",
        )
        rev = IndustrialDataRepository.register_dataset_revision(
            c,
            organization_id=oid,
            factory_id=fid,
            dataset_id=ds.dataset_id,
            revision_number=1,
            upload_id=up.upload_id,
            artifact_id=blob.artifact_id,
            row_count=count,
            canonical_content_sha256=digest,
            contract_sha256="1" * 64,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=["obs", "val"],
        )
        submission = OperationsRepository.submit_durable_job(
            c,
            factory_id=fid,
            job_type="record_lineage_sync",
            idempotency_key="lineage-v1",
            payload={"revision_id": str(rev.revision_id)},
            dataset_revision_id=rev.revision_id,
            deadline_seconds=deadline,
        )
    worker = "wp03a-lineage"
    with env["worker"].transaction() as c:
        claim = OperationsRepository.claim_next_durable_job(
            c, worker_id=worker, lease_seconds=lease
        )
        assert claim is not None and claim.job_id == submission.job_id
    rows = tuple(
        LineagePublicationRow(
            row_position=i,
            record_canonical_id=f"rec|é{i}",
            observation_id=f"رصد-{i}",
            record_sha256=hashlib.sha256(f"obs-{i}".encode()).hexdigest(),
            trust_status="verified",
        )
        for i in range(count)
    )
    args = dict(
        job_id=claim.job_id,
        fencing_token=claim.fencing_token,
        worker_id=worker,
        revision_id=rev.revision_id,
        upload_id=up.upload_id,
        storage_generation=blob.storage_generation,
        canonical_request_sha256=submission.canonical_request_sha256,
        expected=lineage_manifest_entries(rows) if count <= 256 else (),
    )
    return env, oid, fid, token, args, rows


def test_v1_manifest_vectors_match_python_and_postgresql(live_hardening_env):
    rows = (
        LineagePublicationRow(
            row_position=0,
            record_canonical_id="a|é",
            observation_id="رصد",
            record_sha256="0" * 64,
            trust_status="verified",
        ),
        LineagePublicationRow(
            row_position=1,
            record_canonical_id="b",
            observation_id="obs",
            record_sha256="f" * 64,
            trust_status="quarantined",
        ),
    )
    ids = tuple(UUID(int=n) for n in range(1, 5))
    entries = lineage_manifest_entries(rows)
    scope = dict(
        organization_id=ids[0],
        factory_id=ids[1],
        job_id=42,
        canonical_request_sha256="a" * 64,
        revision_id=ids[2],
        upload_id=ids[3],
        storage_generation=7,
    )
    with live_hardening_env["migrator"].transaction() as c:
        c.exec_driver_sql("SET LOCAL ROLE taqamind_publication_broker")
        for row in rows:
            got = c.execute(
                text("""SELECT industrial.lineage_row_sha256_v1(
                     :row_position,:record_canonical_id,:observation_id,:record_sha256,:trust_status)
                """),
                row.model_dump(),
            ).scalar_one()
            assert got == row.content_sha256()
        got = c.execute(
            text("""SELECT operations.lineage_manifest_sha256_v1(
                :organization_id,:factory_id,:job_id,:canonical_request_sha256,
                :revision_id,:upload_id,:storage_generation,CAST(:expected AS jsonb))"""),
            {**scope, "expected": json.dumps([x.model_dump() for x in reversed(entries)])},
        ).scalar_one()
    assert got == lineage_manifest_sha256(**scope, expected=entries)


def test_complete_lineage_digest_mismatch_rollback_replay_and_concurrency(lineage):
    env, oid, fid, token, args, rows = lineage
    worker_db = env["worker"]

    def publish(actual=(), **override):
        with worker_db.engine.begin() as c:
            return OperationsRepository.publish_lineage_manifest_v1(
                c, **{**args, **override}, rows=actual
            )

    def assert_empty():
        with env["api"].read_transaction() as c:
            SessionContextBinder.bind_verified_session(c, raw_session_token=token)
            current = IndustrialDataRepository.list_record_lineage_events(
                c, organization_id=oid, factory_id=fid, revision_id=args["revision_id"]
            )
            assert current == []

    with worker_db.engine.connect() as c:
        with pytest.raises(DatabaseAuthorizationError) as old:
            OperationsRepository.begin_job_finalization(
                c,
                job_id=args["job_id"],
                fencing_token=args["fencing_token"],
                worker_id=args["worker_id"],
                result_manifest_sha256="1" * 64,
            )
        assert old.value.sqlstate == "42501"
        c.rollback()
    with pytest.raises(DatabaseIntegrityError) as missing:
        publish(rows[:1])
    assert missing.value.sqlstate == "23514"
    with pytest.raises(DatabaseIntegrityError) as changed:
        publish((rows[0].model_copy(update={"observation_id": "altered"}), rows[1]))
    assert changed.value.sqlstate == "23514"
    with pytest.raises(DatabaseIntegrityError) as duplicated:
        publish((rows[0], rows[0]))
    assert duplicated.value.sqlstate == "23505"
    with pytest.raises(DatabaseIntegrityError) as unexpected:
        publish((*rows, rows[1].model_copy(update={"row_position": 2})))
    assert unexpected.value.sqlstate == "23514"
    assert_empty()

    barrier = threading.Barrier(2)

    def competing(result_rows):
        barrier.wait(timeout=5)
        try:
            return publish(result_rows)
        except DatabaseIntegrityError as exc:
            return exc.sqlstate

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(competing, [rows, tuple(reversed(rows))]))
    receipts = [outcome for outcome in outcomes if not isinstance(outcome, str)]
    assert len(receipts) == 1 and "22023" in outcomes
    committed = receipts[0]
    assert committed.finalization_state == "committed" and committed.row_count == 2
    assert committed.manifest_sha256 == lineage_manifest_sha256(
        organization_id=oid,
        factory_id=fid,
        job_id=args["job_id"],
        canonical_request_sha256=args["canonical_request_sha256"],
        revision_id=args["revision_id"],
        upload_id=args["upload_id"],
        storage_generation=args["storage_generation"],
        expected=args["expected"],
    )
    # The caller discards the first response and reconciles without another publication.
    replay = publish(expected=tuple(reversed(args["expected"])))
    assert replay.finalization_state == "replay_committed"
    assert replay.published_set_sha256 == committed.published_set_sha256
    assert replay.manifest_sha256 == committed.manifest_sha256
    alternative = (rows[0].model_copy(update={"record_canonical_id": "replaced"}), rows[1])
    with pytest.raises(DatabaseIntegrityError) as conflict:
        publish(expected=lineage_manifest_entries(alternative))
    assert conflict.value.sqlstate == "23505"
    with env["api"].read_transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        found = IndustrialDataRepository.list_record_lineage_events(
            c, organization_id=oid, factory_id=fid, revision_id=args["revision_id"]
        )
        assert [x.record_canonical_id for x in found] == [x.record_canonical_id for x in rows]


def test_authentication_protocol_counts_revalidation_and_fail_closed(live_hardening_env):
    env = live_hardening_env
    auth = env["auth"]
    repo = AuthPersistenceRepository()
    password = "Synthetic-Auth-Test-231!"
    email = f"auth-v1-{uuid4()}@example.invalid"
    with auth.transaction() as c:
        user = repo.create_user_with_password(
            c, email=email, display_name="Synthetic Actor", raw_password=password
        )
        org, _, _ = repo.bootstrap_organization(
            c,
            slug=f"auth-v1-{uuid4().hex[:12]}",
            display_name="Synthetic Auth",
            kms_key_alias="synthetic/auth",
            initial_admin_user_id=user.user_id,
        )
    expires = datetime.now(UTC) + timedelta(minutes=15)
    samples = []
    role_db = Database(auth.config, observer=samples.append)

    class ObservingHasher(Argon2PasswordHasher):
        after_verification = None

        def verify_password(self, stored_hash, raw_password):
            assert role_db.engine.pool.checkedout() == 0
            valid = super().verify_password(stored_hash, raw_password)
            if self.after_verification is not None:
                self.after_verification()
            return valid

    hasher = ObservingHasher()
    flow = AuthPersistenceRepository(hasher=hasher)

    def login(*, login_email=email, secret=password):
        return flow.authenticate_and_create_session(
            role_db, email=login_email, raw_password=secret, organization_id=org, expires_at=expires
        )

    try:
        issued = login()
        assert issued is not None
        assert sum(s.metric == "statement" for s in samples) == 4
        # Three business statements plus the explicit SET TRANSACTION READ ONLY.
        with auth.transaction() as c:
            assert repo.revoke_session(c, session_id=issued.session.session_id)
        with pytest.raises(DatabaseAuthorizationError), env["api"].read_transaction() as c:
            SessionContextBinder.bind_verified_session(c, raw_session_token=issued.raw_token)

        samples.clear()
        assert login(secret="Wrong synthetic password") is None
        invalid_statements = sum(s.metric == "statement" for s in samples)
        samples.clear()
        assert login(login_email=f"missing-{uuid4()}@example.invalid") is None
        assert sum(s.metric == "statement" for s in samples) == invalid_statements == 3

        def set_user(sql_patch, value):
            with auth.transaction() as c:
                c.execute(
                    text(f"UPDATE identity.users SET {sql_patch} = :value WHERE user_id=:uid"),
                    {"uid": user.user_id, "value": value},
                )

        set_user("account_status", "disabled")
        assert login() is None
        set_user("account_status", "active")
        set_user("mfa_enforced", True)
        assert login() is None
        set_user("mfa_enforced", False)

        def change_credential():
            with auth.transaction() as c:
                c.execute(
                    text(
                        "UPDATE identity.user_credentials SET password_hash = :ph "
                        "WHERE user_id = :uid"
                    ),
                    {"uid": user.user_id, "ph": hasher.hash_password("Synthetic Changed 452!")},
                )

        hasher.after_verification = change_credential
        assert login() is None
        hasher.after_verification = None
        assert login() is None
        assert login(secret="Synthetic Changed 452!") is not None

        # A second active administrator can revoke the first through the verified API.
        with auth.transaction() as c:
            second = repo.create_user_with_password(
                c,
                email=f"other-{uuid4()}@example.invalid",
                display_name="Synthetic Approver",
                raw_password=password,
            )
            second_org_user = repo.create_session(
                c,
                user_id=user.user_id,
                organization_id=org,
                expires_at=expires,
            )
        with env["api"].transaction() as c:
            claims = SessionContextBinder.bind_verified_session(
                c, raw_session_token=second_org_user.raw_token
            )
            admin_role_id = TenancyRepository.get_role_id(
                c, organization_id=org, role_code="org_admin"
            )
            assert claims.active_organization_id == org and admin_role_id is not None
            TenancyRepository.assign_membership(c, user_id=second.user_id, role_id=admin_role_id)
        with auth.transaction() as c:
            authorizer = repo.create_session(
                c, user_id=second.user_id, organization_id=org, expires_at=expires
            )

        def revoke_actor():
            with env["api"].transaction() as c:
                SessionContextBinder.bind_verified_session(
                    c, raw_session_token=authorizer.raw_token
                )
                TenancyRepository.revoke_or_demote_membership(
                    c, target_user_id=user.user_id, new_status="revoked"
                )

        hasher.after_verification = revoke_actor
        assert login(secret="Synthetic Changed 452!") is None
        hasher.after_verification = None
        assert login(secret="Synthetic Changed 452!") is None
    finally:
        role_db.dispose()


@pytest.mark.parametrize(
    "lineage", [(3600, 4), (10, 120)], indirect=True, ids=["lease", "deadline"]
)
def test_v1_epoch_lock_delay_expires_before_commit(lineage):
    env, oid, fid, token, args, rows = lineage
    from concurrent.futures import Future

    with env["worker"].read_transaction() as c:
        binding = OperationsRepository.get_job_request_binding(
            c,
            job_id=args["job_id"],
            fencing_token=args["fencing_token"],
            worker_id=args["worker_id"],
        )
        assert binding is not None
    ready = Future()

    def publish():
        with env["worker"].engine.begin() as c:
            c.exec_driver_sql("SET LOCAL lock_timeout = '15s'")
            pid = c.exec_driver_sql("SELECT pg_catalog.pg_backend_pid()").scalar_one()
            ready.set_result(pid)
            return OperationsRepository.publish_lineage_manifest_v1(c, **args, rows=rows)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with env["migrator"].engine.begin() as ctrl:
            ctrl.execute(
                text("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:k,0))"),
                {"k": f"taqamind.authz_epoch:{oid}"},
            )
            future = pool.submit(publish)
            pid = ready.result(timeout=5)
            stop = monotonic() + 3
            while not ctrl.execute(
                text(
                    "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=:pid "
                    "AND locktype='advisory' AND NOT granted)"
                ),
                {"pid": pid},
            ).scalar_one():
                if monotonic() >= stop or future.done():
                    pytest.fail("Worker did not reach the authorization epoch lock.")
                sleep(0.025)
            # pg_locks proves the worker passed the initial time checks before waiting.
            with env["migrator"].engine.begin() as monitor:
                monitor.exec_driver_sql("SET LOCAL ROLE taqamind_job_broker")
                remaining = monitor.execute(
                    text(
                        "SELECT EXTRACT(EPOCH FROM least(deadline_at,lease_expires_at)"
                        " - clock_timestamp()) FROM operations.durable_jobs"
                        " WHERE organization_id=:oid AND job_id=:job"
                    ),
                    {"oid": oid, "job": args["job_id"]},
                ).scalar_one()
            sleep(max(0.0, float(remaining)) + 0.15)
        with pytest.raises(DatabaseIntegrityError) as rejected:
            future.result(timeout=10)
        assert rejected.value.sqlstate == "55000"
    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        assert (
            IndustrialDataRepository.list_record_lineage_events(
                c, organization_id=oid, factory_id=fid, revision_id=args["revision_id"]
            )
            == []
        )
        OperationsRepository.request_cancel_durable_job(c, job_id=args["job_id"])
    with env["worker"].transaction() as c:
        assert OperationsRepository.reclaim_expired_durable_jobs(c, max_batch=50) >= 1

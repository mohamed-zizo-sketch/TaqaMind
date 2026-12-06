"""Live PG17 tests proving DB-D03 active bulk quota decoupling and deadlock safety."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from sqlalchemy import text

from taqamind.core.persistence import (
    IndustrialDataRepository,
    LineagePublicationRow,
    OperationsRepository,
    SessionContextBinder,
    scientific_manifest_entry,
)
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    _admit_clean_blob,
    _bootstrap_org_factory,
)
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    live_hardening_env as live_hardening_env,
)
from tests.core.persistence.test_wp03a_publication_and_authentication import (
    pytestmark as pytestmark,
)


def _drain_queued_jobs(env) -> None:
    with env["worker"].transaction() as wc:
        OperationsRepository.reclaim_expired_durable_jobs(wc, max_batch=500)
        for _ in range(250):
            stale = OperationsRepository.claim_next_durable_job(
                wc, worker_id="drain-init", lease_seconds=5
            )
            if stale is None:
                break
            OperationsRepository.fail_durable_job(
                wc,
                job_id=stale.job_id,
                fencing_token=stale.fencing_token,
                worker_id="drain-init",
                retryable=False,
                error_class="StaleDrain",
                error_summary="drain prior leftover",
            )


def _submit_lineage_job(env, *, fid, token, rev_id, idx):
    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        return OperationsRepository.submit_durable_job(
            c,
            factory_id=fid,
            job_type="record_lineage_sync",
            idempotency_key=f"blk-test-{idx}-{uuid4().hex[:6]}",
            payload={"idx": idx},
            dataset_revision_id=rev_id,
            deadline_seconds=3600,
        )


def test_active_bulk_publication_does_not_block_same_tenant_ops(live_hardening_env) -> None:
    env = live_hardening_env
    _drain_queued_jobs(env)
    oid, fid, uid, token = _bootstrap_org_factory(env)

    count = 1000
    content = ("obs,val\n" + "".join(f"obs-{i},{i}\n" for i in range(count))).encode()
    art, digest = _admit_clean_blob(env, api_token=token, factory_id=fid, content=content)

    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        up = IndustrialDataRepository.record_upload(
            c,
            organization_id=oid,
            factory_id=fid,
            sector_code="textile",
            process_code="weaving",
            artifact_id=art.artifact_id,
            uploaded_by_user_id=uid,
            sanitized_filename="bulk-1000.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            c,
            organization_id=oid,
            factory_id=fid,
            sector_code="textile",
            process_code="weaving",
            task_id="weaving_energy_regression",
            purpose="monitoring",
            display_name="Bulk Contention Dataset",
        )
        revs = [
            IndustrialDataRepository.register_dataset_revision(
                c,
                organization_id=oid,
                factory_id=fid,
                dataset_id=ds.dataset_id,
                revision_number=idx + 1,
                upload_id=up.upload_id,
                artifact_id=art.artifact_id,
                row_count=count if idx in (0, 2) else 2,
                canonical_content_sha256=digest,
                contract_sha256="1" * 64,
                schema_fingerprint_sha256="2" * 64,
                feature_identities=["obs", "val"],
            )
            for idx in range(4)
        ]

    j_bulk = _submit_lineage_job(env, fid=fid, token=token, rev_id=revs[0].revision_id, idx=0)
    j_hb = _submit_lineage_job(env, fid=fid, token=token, rev_id=revs[1].revision_id, idx=1)
    j_par = _submit_lineage_job(env, fid=fid, token=token, rev_id=revs[2].revision_id, idx=2)

    claimed = {}
    target_ids = {j_bulk.job_id, j_hb.job_id, j_par.job_id}
    with env["worker"].transaction() as c:
        for _ in range(50):
            cl = OperationsRepository.claim_next_durable_job(c, worker_id="w-1", lease_seconds=300)
            if cl is None:
                break
            if cl.job_id in target_ids:
                claimed[cl.job_id] = cl
                if target_ids <= set(claimed):
                    break
            else:
                OperationsRepository.fail_durable_job(
                    c,
                    job_id=cl.job_id,
                    fencing_token=cl.fencing_token,
                    worker_id="w-1",
                    retryable=False,
                    error_class="StaleDrain",
                    error_summary="drain",
                )
    assert target_ids <= set(claimed)

    # Submit j_claim AFTER claiming the 3 active jobs so j_claim sits queued for same-tenant claim.
    j_claim = _submit_lineage_job(env, fid=fid, token=token, rev_id=revs[3].revision_id, idx=3)

    def build_rows_and_expected(rev_id, n_rows):
        rows = tuple(
            LineagePublicationRow(
                row_position=i,
                record_canonical_id=f"rec-{rev_id}-{i}",
                observation_id=f"obs-{i}",
                record_sha256=digest,
                trust_status="verified",
            )
            for i in range(n_rows)
        )
        src = {
            "revision_id": rev_id,
            "upload_id": up.upload_id,
            "storage_generation": art.storage_generation,
        }
        exp = tuple(
            scientific_manifest_entry(
                "record_lineage_event", {**r.model_dump(), **src, "parent_revision_id": None}
            )
            for r in rows
        )
        return src, rows, exp

    src0, rows0, exp0 = build_rows_and_expected(revs[0].revision_id, count)
    src2, rows2, exp2 = build_rows_and_expected(revs[2].revision_id, count)

    cl_bulk = claimed[j_bulk.job_id]
    cl_hb = claimed[j_hb.job_id]
    cl_par = claimed[j_par.job_id]

    # Worker 1 holds an OPEN active 1,000-row bulk publication transaction BEFORE commit.
    with env["worker"].engine.begin() as w1:
        OperationsRepository.begin_scientific_publication_v2(
            w1,
            organization_id=oid,
            factory_id=fid,
            job_id=cl_bulk.job_id,
            fencing_token=cl_bulk.fencing_token,
            worker_id="w-1",
            canonical_request_sha256=j_bulk.canonical_request_sha256,
            expected=exp0,
        )
        OperationsRepository.publish_lineage_batch_v2(
            w1,
            job_id=cl_bulk.job_id,
            fencing_token=cl_bulk.fencing_token,
            worker_id="w-1",
            **src0,
            rows=rows0[:500],
        )

        # Concurrent same-tenant operations MUST succeed immediately with tight lock_timeout!
        with env["worker"].transaction() as w2:
            w2.exec_driver_sql("SET LOCAL lock_timeout = '250ms'")
            got_claim = OperationsRepository.claim_next_durable_job(
                w2, worker_id="w-2", lease_seconds=300
            )
            assert got_claim is not None and got_claim.job_id == j_claim.job_id

        with env["worker"].transaction() as w2:
            w2.exec_driver_sql("SET LOCAL lock_timeout = '250ms'")
            hb = OperationsRepository.heartbeat_durable_job(
                w2,
                job_id=cl_hb.job_id,
                fencing_token=cl_hb.fencing_token,
                worker_id="w-1",
            )
            assert hb.extended is True

        with env["api"].transaction() as a1:
            a1.exec_driver_sql("SET LOCAL lock_timeout = '250ms'")
            SessionContextBinder.bind_verified_session(a1, raw_session_token=token)
            assert OperationsRepository.request_cancel_durable_job(a1, job_id=j_hb.job_id) in (
                "cancel_requested",
                "cancelled",
            )

        with env["worker"].transaction() as w3:
            w3.exec_driver_sql("SET LOCAL lock_timeout = '250ms'")
            OperationsRepository.begin_scientific_publication_v2(
                w3,
                organization_id=oid,
                factory_id=fid,
                job_id=cl_par.job_id,
                fencing_token=cl_par.fencing_token,
                worker_id="w-1",
                canonical_request_sha256=j_par.canonical_request_sha256,
                expected=exp2,
            )
            OperationsRepository.publish_lineage_batch_v2(
                w3,
                job_id=cl_par.job_id,
                fencing_token=cl_par.fencing_token,
                worker_id="w-1",
                **src2,
                rows=rows2[:500],
            )
            OperationsRepository.publish_lineage_batch_v2(
                w3,
                job_id=cl_par.job_id,
                fencing_token=cl_par.fencing_token,
                worker_id="w-1",
                **src2,
                rows=rows2[500:],
            )
            res_par = OperationsRepository.commit_job_finalization(
                w3,
                job_id=cl_par.job_id,
                fencing_token=cl_par.fencing_token,
                worker_id="w-1",
            )
            assert res_par.job_status == "succeeded"

        # Now finish Worker 1's second half & commit!
        OperationsRepository.publish_lineage_batch_v2(
            w1,
            job_id=cl_bulk.job_id,
            fencing_token=cl_bulk.fencing_token,
            worker_id="w-1",
            **src0,
            rows=rows0[500:],
        )
        res_bulk = OperationsRepository.commit_job_finalization(
            w1,
            job_id=cl_bulk.job_id,
            fencing_token=cl_bulk.fencing_token,
            worker_id="w-1",
        )
        assert res_bulk.job_status == "succeeded"

    # Cleanup remaining leases & verify accurate non-negative quota counter = 0
    with env["worker"].transaction() as c:
        for jid, fn, wid in (
            (cl_hb.job_id, cl_hb.fencing_token, "w-1"),
            (got_claim.job_id, got_claim.fencing_token, "w-2"),
        ):
            OperationsRepository.fail_durable_job(
                c,
                job_id=jid,
                fencing_token=fn,
                worker_id=wid,
                retryable=False,
                error_class="TestCleanup",
                error_summary="done",
            )
    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        quota = OperationsRepository.get_tenant_resource_quota(c, organization_id=oid)
        assert quota is not None and quota.active_leased_jobs == 0


def test_same_tenant_bulk_quota_and_deadlock_safety_under_concurrency(live_hardening_env) -> None:
    env = live_hardening_env
    _drain_queued_jobs(env)
    oid, fid, uid, token = _bootstrap_org_factory(env)

    content = b"obs,val\na,1\nb,2\n"
    art, digest = _admit_clean_blob(env, api_token=token, factory_id=fid, content=content)
    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        up = IndustrialDataRepository.record_upload(
            c,
            organization_id=oid,
            factory_id=fid,
            sector_code="textile",
            process_code="weaving",
            artifact_id=art.artifact_id,
            uploaded_by_user_id=uid,
            sanitized_filename="race.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            c,
            organization_id=oid,
            factory_id=fid,
            sector_code="textile",
            process_code="weaving",
            task_id="weaving_energy_regression",
            purpose="monitoring",
            display_name="Concurrency Quota DS",
        )
        jobs = []
        for idx in range(4):
            rev = IndustrialDataRepository.register_dataset_revision(
                c,
                organization_id=oid,
                factory_id=fid,
                dataset_id=ds.dataset_id,
                revision_number=idx + 1,
                upload_id=up.upload_id,
                artifact_id=art.artifact_id,
                row_count=2,
                canonical_content_sha256=digest,
                contract_sha256="1" * 64,
                schema_fingerprint_sha256="2" * 64,
                feature_identities=["obs", "val"],
            )
            sub = OperationsRepository.submit_durable_job(
                c,
                factory_id=fid,
                job_type="record_lineage_sync",
                idempotency_key=f"race-{idx}-{uuid4().hex[:6]}",
                payload={"idx": idx},
                dataset_revision_id=rev.revision_id,
            )
            jobs.append((sub, rev.revision_id))

    with env["migrator"].transaction() as c:
        c.exec_driver_sql("SET LOCAL ROLE taqamind_job_broker")
        c.execute(
            text(
                "UPDATE operations.tenant_resource_quotas SET max_concurrent_jobs = 2 "
                "WHERE organization_id = :o"
            ),
            {"o": oid},
        )

    bar = Barrier(4)

    def _worker_slot(wid: str):
        bar.wait(timeout=10)
        done = 0
        for _ in range(6):
            with env["worker"].transaction() as wc:
                cl = OperationsRepository.claim_next_durable_job(
                    wc, worker_id=wid, lease_seconds=60
                )
            if cl is None:
                continue
            matches = [(s, r) for s, r in jobs if s.job_id == cl.job_id]
            if not matches:
                with env["worker"].transaction() as wc:
                    OperationsRepository.fail_durable_job(
                        wc,
                        job_id=cl.job_id,
                        fencing_token=cl.fencing_token,
                        worker_id=wid,
                        retryable=False,
                        error_class="StaleDrain",
                        error_summary="non-test job",
                    )
                continue
            sub_match, rev_id = matches[0]
            rows = tuple(
                LineagePublicationRow(
                    row_position=i,
                    record_canonical_id=f"r-{cl.job_id}-{i}",
                    observation_id=f"o-{i}",
                    record_sha256=digest,
                    trust_status="verified",
                )
                for i in range(2)
            )
            src = {
                "revision_id": rev_id,
                "upload_id": up.upload_id,
                "storage_generation": art.storage_generation,
            }
            exp = tuple(
                scientific_manifest_entry(
                    "record_lineage_event", {**r.model_dump(), **src, "parent_revision_id": None}
                )
                for r in rows
            )
            with env["worker"].transaction() as wc:
                OperationsRepository.heartbeat_durable_job(
                    wc, job_id=cl.job_id, fencing_token=cl.fencing_token, worker_id=wid
                )
                OperationsRepository.begin_scientific_publication_v2(
                    wc,
                    organization_id=oid,
                    factory_id=fid,
                    job_id=cl.job_id,
                    fencing_token=cl.fencing_token,
                    worker_id=wid,
                    canonical_request_sha256=sub_match.canonical_request_sha256,
                    expected=exp,
                )
                OperationsRepository.publish_lineage_batch_v2(
                    wc,
                    job_id=cl.job_id,
                    fencing_token=cl.fencing_token,
                    worker_id=wid,
                    **src,
                    rows=rows,
                )
                OperationsRepository.commit_job_finalization(
                    wc, job_id=cl.job_id, fencing_token=cl.fencing_token, worker_id=wid
                )
            with env["worker"].transaction() as wc:
                OperationsRepository.reclaim_expired_durable_jobs(wc, max_batch=10)
            done += 1
        return done

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_worker_slot, f"race-w-{i}") for i in range(4)]
        results = [f.result() for f in futs]

    assert sum(results) <= 4
    while True:
        with env["worker"].transaction() as wc:
            cl = OperationsRepository.claim_next_durable_job(
                wc, worker_id="drain", lease_seconds=60
            )
        if cl is None:
            break
        matches = [(s, r) for s, r in jobs if s.job_id == cl.job_id]
        if not matches:
            with env["worker"].transaction() as wc:
                OperationsRepository.fail_durable_job(
                    wc,
                    job_id=cl.job_id,
                    fencing_token=cl.fencing_token,
                    worker_id="drain",
                    retryable=False,
                    error_class="StaleDrain",
                    error_summary="non-test job",
                )
            continue
        sub_match, rev_id = matches[0]
        rows = tuple(
            LineagePublicationRow(
                row_position=i,
                record_canonical_id=f"r-{cl.job_id}-{i}",
                observation_id=f"o-{i}",
                record_sha256=digest,
                trust_status="verified",
            )
            for i in range(2)
        )
        src = {
            "revision_id": rev_id,
            "upload_id": up.upload_id,
            "storage_generation": art.storage_generation,
        }
        exp = tuple(
            scientific_manifest_entry(
                "record_lineage_event", {**r.model_dump(), **src, "parent_revision_id": None}
            )
            for r in rows
        )
        with env["worker"].transaction() as wc:
            OperationsRepository.begin_scientific_publication_v2(
                wc,
                organization_id=oid,
                factory_id=fid,
                job_id=cl.job_id,
                fencing_token=cl.fencing_token,
                worker_id="drain",
                canonical_request_sha256=sub_match.canonical_request_sha256,
                expected=exp,
            )
            OperationsRepository.publish_lineage_batch_v2(
                wc,
                job_id=cl.job_id,
                fencing_token=cl.fencing_token,
                worker_id="drain",
                **src,
                rows=rows,
            )
            OperationsRepository.commit_job_finalization(
                wc, job_id=cl.job_id, fencing_token=cl.fencing_token, worker_id="drain"
            )

    with env["api"].transaction() as c:
        SessionContextBinder.bind_verified_session(c, raw_session_token=token)
        q = OperationsRepository.get_tenant_resource_quota(c, organization_id=oid)
        assert q is not None and q.active_leased_jobs == 0

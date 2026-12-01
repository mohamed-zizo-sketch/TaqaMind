"""REM-03 regression suite — OS-managed locking (REM03-A) & Windows multiprocessing (REM03-I).

Covers:
  - Thread contention, timeout semantics, normal/exception release, non-reentrancy.
  - Reference-counted thread lock cache cleanup (no unbounded memory leak).
  - Persistent lock file without active ownership & independent scope concurrency.
  - Real Windows spawn-compatible multiprocessing contention across:
    * OS lock contention & timeout.
    * Forced process termination (kill) releasing OS lock automatically.
    * Same confirmed business key registration across processes.
    * Distinct business key registration across processes.
    * Concurrent readers and writers.
    * Independent factories running concurrently.
    * Concurrent model promotions.
    * Reopening fresh registry after interrupted mutation (.pending_mutation.json).
"""

from __future__ import annotations

import json
import multiprocessing
import queue
import threading
import time
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from taqamind.core.interfaces import (
    CandidateConfiguration,
    CandidateModelReference,
    CandidateRole,
    FingerprintFormat,
    ModelFeatureSpecification,
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
    ModelVersion,
    PredictionModelIdentity,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchStatus,
    RecordScope,
    RecordVersion,
    RegistryConflictError,
    RegistryConsistencyError,
)
from taqamind.core.interfaces.model_registry import PromotionComparison
from taqamind.core.lineage import LocalRecordLineageRegistry
from taqamind.core.registry import LocalModelArtifactStorage, LocalModelRegistry
from taqamind.core.registry._concurrency import (
    LockReentrancyError,
    active_thread_lock_count,
    locked_path,
)


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Spawn-compatible multiprocessing workers (top-level functions only)
# ---------------------------------------------------------------------------


def _worker_hold_lock(
    lock_path_str: str, hold_seconds: float, ready_q, done_q, release_q=None
) -> None:
    try:
        with locked_path(Path(lock_path_str), timeout_seconds=5.0):
            ready_q.put("acquired")
            if release_q is not None:
                release_q.get(timeout=hold_seconds)
            else:
                time.sleep(hold_seconds)
        done_q.put("released")
    except BaseException as exc:
        done_q.put(f"error:{type(exc).__name__}:{exc}")


def _worker_try_lock_timeout(lock_path_str: str, timeout_seconds: float, result_q) -> None:
    started = time.monotonic()
    try:
        with locked_path(Path(lock_path_str), timeout_seconds=timeout_seconds):
            result_q.put(("acquired", time.monotonic() - started))
    except TimeoutError:
        result_q.put(("timeout", time.monotonic() - started))
    except BaseException as exc:
        result_q.put((f"error:{type(exc).__name__}:{exc}", time.monotonic() - started))


def _worker_register_same_bk(
    reg_dir: str, scope_json: str, biz_sha: str, barrier_q, result_q
) -> None:
    try:
        lin = LocalRecordLineageRegistry(Path(reg_dir))
        scope = RecordScope.model_validate_json(scope_json)
        ident = RecordIdentity(
            scope=scope,
            business_key_sha256=biz_sha,
            business_key_fingerprint_version="3.0.0",
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        # Wait briefly for start signal so workers genuinely collide.
        barrier_q.get(timeout=15.0)
        lin.register_identity(scope=scope, identity=ident)
        result_q.put(("created", str(ident.record_id)))
    except RegistryConflictError:
        result_q.put(("conflict", None))
    except BaseException as exc:
        result_q.put((f"error:{type(exc).__name__}:{exc}", None))


def _worker_register_distinct_bk(reg_dir: str, scope_json: str, label: str, result_q) -> None:
    try:
        lin = LocalRecordLineageRegistry(Path(reg_dir))
        scope = RecordScope.model_validate_json(scope_json)
        ident = RecordIdentity(
            scope=scope,
            business_key_sha256=_sha(f"bk-{label}"),
            business_key_fingerprint_version="3.0.0",
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        lin.register_identity(scope=scope, identity=ident)
        ver = RecordVersion(
            identity=ident,
            content_sha256=_sha(f"content-{label}"),
            content_fingerprint_version="3.0.0",
            source_dataset_revision_id=uuid4(),
        )
        lin.register_version(scope=scope, version=ver)
        result_q.put(("ok", str(ident.record_id)))
    except BaseException as exc:
        result_q.put((f"error:{type(exc).__name__}:{exc}", None))


def _worker_reader_loop(reg_dir: str, scope_json: str, key_shas: list[str], result_q) -> None:
    try:
        lin = LocalRecordLineageRegistry(Path(reg_dir))
        scope = RecordScope.model_validate_json(scope_json)
        valid_statuses = {
            RecordMatchStatus.NEW_RECORD,
            RecordMatchStatus.EXACT_MATCH,
            RecordMatchStatus.CONTENT_CHANGED,
            RecordMatchStatus.UNVERIFIED,
        }
        for _ in range(4):
            for bk in key_shas:
                res = lin.match(
                    scope=scope,
                    business_key_sha256=bk,
                    content_sha256=_sha("probe"),
                    content_fingerprint_version="3.0.0",
                )
                if res.status not in valid_statuses:
                    result_q.put((f"unexpected_status:{res.status}", None))
                    return
        result_q.put(("reader_ok", len(key_shas)))
    except BaseException as exc:
        result_q.put((f"error:{type(exc).__name__}:{exc}", None))


def _worker_promote_model(
    reg_dir: str,
    storage_dir: str,
    auth_dir: str,
    scope_json: str,
    active_id_str: str,
    target_id_str: str,
    comparison_json: str,
    barrier_q,
    result_q,
) -> None:
    try:
        from tests.core._lifecycle_test_doubles import create_test_model_registry

        storage = LocalModelArtifactStorage(Path(storage_dir))
        reg, _ = create_test_model_registry(
            root_dir=Path(reg_dir),
            model_storage=storage,
            authority_dir=Path(auth_dir),
        )
        scope = ModelScope.model_validate_json(scope_json)
        active_id = UUID(active_id_str)
        target_id = UUID(target_id_str)
        comparison = PromotionComparison.model_validate_json(comparison_json)
        barrier_q.get(timeout=15.0)
        reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=target_id,
                expected_active_model_version_id=active_id,
                requested_by="mp_worker",
                reason="Concurrent promotion test",
                comparison=comparison,
            )
        )
        result_q.put(("promoted", target_id_str))
    except (ValueError, RegistryConflictError) as exc:
        result_q.put(("rejected", str(exc)))
    except BaseException as exc:
        result_q.put((f"error:{type(exc).__name__}:{exc}", None))


def _join_and_collect(
    procs: list[multiprocessing.Process],
    result_q,
    *,
    expected_count: int,
    join_timeout: float = 30.0,
    get_timeout: float = 15.0,
) -> list[tuple[str, object]]:
    """Bounded join with explicit hang termination, exit-code check, and queue reads."""
    results: list[tuple[str, object]] = []
    try:
        for _ in range(expected_count):
            try:
                results.append(result_q.get(timeout=get_timeout))
            except queue.Empty:
                break
        for proc in procs:
            proc.join(timeout=join_timeout)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=5.0)
                if proc.is_alive():
                    proc.kill()
                    proc.join(timeout=5.0)
                raise AssertionError(f"Worker process {proc.pid} hung and was terminated.")
            assert proc.exitcode == 0, f"Worker process exited with code {proc.exitcode}."
    finally:
        for proc in procs:
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=5.0)
    return results


# ---------------------------------------------------------------------------
# REM03-A — OS-Managed Locking Unit & Thread Tests
# ---------------------------------------------------------------------------


class TestOsManagedLocking:
    """Verify OS-managed lock semantics, timeout, non-reentrancy, and cache cleanup."""

    def test_persistent_lock_file_without_active_owner_never_blocks(self, tmp_path: Path) -> None:
        lock_file = tmp_path / ".scope.lock"
        lock_file.write_text("999999\n", encoding="utf-8")

        with locked_path(lock_file, timeout_seconds=0.5):
            assert lock_file.exists()

        # Lock file remains harmlessly on disk and can be re-acquired immediately.
        assert lock_file.exists()
        with locked_path(lock_file, timeout_seconds=0.5):
            pass

    def test_lock_released_after_normal_exit_and_after_exception(self, tmp_path: Path) -> None:
        lock_file = tmp_path / "exc.lock"
        with pytest.raises(RuntimeError, match="boom"):
            with locked_path(lock_file, timeout_seconds=0.5):
                raise RuntimeError("boom")

        with locked_path(lock_file, timeout_seconds=0.5):
            pass
        assert active_thread_lock_count() == 0

    def test_nested_same_path_acquisition_fails_fast_without_deadlock(self, tmp_path: Path) -> None:
        lock_file = tmp_path / "nested.lock"
        with locked_path(lock_file, timeout_seconds=1.0):
            with pytest.raises(LockReentrancyError, match="REENTRANT_LOCK_PROHIBITED"):
                with locked_path(lock_file, timeout_seconds=0.2):
                    pass
        assert active_thread_lock_count() == 0

    def test_two_threads_contend_and_respect_monotonic_timeout(self, tmp_path: Path) -> None:
        lock_file = tmp_path / "thread_contend.lock"
        acquired_event = threading.Event()
        release_event = threading.Event()
        holder_errors: list[BaseException] = []

        def _holder() -> None:
            try:
                with locked_path(lock_file, timeout_seconds=2.0):
                    acquired_event.set()
                    release_event.wait(timeout=5.0)
            except BaseException as exc:
                holder_errors.append(exc)

        t = threading.Thread(target=_holder)
        t.start()
        assert acquired_event.wait(timeout=2.0)

        started = time.monotonic()
        with pytest.raises(TimeoutError, match="Timed out"):
            with locked_path(lock_file, timeout_seconds=0.15, poll_interval=0.01):
                pass
        elapsed = time.monotonic() - started
        assert elapsed >= 0.12

        release_event.set()
        t.join(timeout=5.0)
        assert not holder_errors
        assert active_thread_lock_count() == 0

    def test_independent_scopes_operate_concurrently(self, tmp_path: Path) -> None:
        lock_a = tmp_path / "factory_a" / ".scope.lock"
        lock_b = tmp_path / "factory_b" / ".scope.lock"
        a_held = threading.Event()
        b_done = threading.Event()
        release_a = threading.Event()

        def _hold_a() -> None:
            with locked_path(lock_a, timeout_seconds=2.0):
                a_held.set()
                release_a.wait(timeout=5.0)

        t = threading.Thread(target=_hold_a)
        t.start()
        assert a_held.wait(timeout=2.0)

        with locked_path(lock_b, timeout_seconds=0.5):
            b_done.set()

        assert b_done.is_set()
        release_a.set()
        t.join(timeout=5.0)
        assert active_thread_lock_count() == 0

    def test_thread_lock_cache_cleans_up_with_no_unbounded_growth(self, tmp_path: Path) -> None:
        baseline = active_thread_lock_count()
        for idx in range(250):
            with locked_path(tmp_path / f"lock_{idx}.lock", timeout_seconds=1.0):
                assert active_thread_lock_count() == baseline + 1
        assert active_thread_lock_count() == baseline

    def test_thread_lock_cache_entry_retained_while_waiter_is_blocked(self, tmp_path: Path) -> None:
        lock_file = tmp_path / "waiter.lock"
        holder_acquired = threading.Event()
        waiter_started = threading.Event()
        waiter_acquired = threading.Event()
        errors: list[BaseException] = []

        def _waiter() -> None:
            try:
                waiter_started.set()
                with locked_path(lock_file, timeout_seconds=3.0):
                    waiter_acquired.set()
            except BaseException as exc:
                errors.append(exc)

        with locked_path(lock_file, timeout_seconds=2.0):
            holder_acquired.set()
            t = threading.Thread(target=_waiter)
            t.start()
            assert waiter_started.wait(timeout=2.0)
            time.sleep(0.05)
            assert active_thread_lock_count() >= 1

        t.join(timeout=5.0)
        assert not errors
        assert waiter_acquired.is_set()
        assert active_thread_lock_count() == 0


# ---------------------------------------------------------------------------
# REM03-A + REM03-I — Real Windows Spawn Multiprocessing Verification
# ---------------------------------------------------------------------------


class TestMultiprocessLockingAndRegistryContention:
    """Real OS process contention tests using Windows-compatible spawn context."""

    def test_two_processes_contend_and_timeout_cleanly(self, tmp_path: Path) -> None:
        ctx = multiprocessing.get_context("spawn")
        lock_file = tmp_path / "mp_contend.lock"
        ready_q = ctx.Queue()
        done_q = ctx.Queue()
        release_q = ctx.Queue()
        result_q = ctx.Queue()

        holder = ctx.Process(
            target=_worker_hold_lock,
            args=(str(lock_file), 20.0, ready_q, done_q, release_q),
        )
        holder.start()
        try:
            assert ready_q.get(timeout=15.0) == "acquired"
            contender = ctx.Process(
                target=_worker_try_lock_timeout,
                args=(str(lock_file), 0.15, result_q),
            )
            contender.start()
            status, elapsed = result_q.get(timeout=15.0)
            contender.join(timeout=15.0)
            assert contender.exitcode == 0
            assert status == "timeout"
            assert elapsed >= 0.10

            release_q.put("release")
            assert done_q.get(timeout=15.0) == "released"
            holder.join(timeout=15.0)
            assert holder.exitcode == 0
        finally:
            if holder.is_alive():
                holder.kill()
                holder.join(timeout=5.0)

        # After holder exits cleanly, lock is immediately acquirable.
        with locked_path(lock_file, timeout_seconds=1.0):
            pass

    def test_lock_released_automatically_after_forced_process_termination(
        self, tmp_path: Path
    ) -> None:
        ctx = multiprocessing.get_context("spawn")
        lock_file = tmp_path / "mp_kill.lock"
        ready_q = ctx.Queue()
        done_q = ctx.Queue()

        holder = ctx.Process(
            target=_worker_hold_lock,
            args=(str(lock_file), 30.0, ready_q, done_q),
        )
        holder.start()
        try:
            assert ready_q.get(timeout=15.0) == "acquired"
            holder.kill()
            holder.join(timeout=10.0)
            assert holder.exitcode is not None and holder.exitcode != 0
        finally:
            if holder.is_alive():
                holder.kill()
                holder.join(timeout=5.0)

        # Lock file remains on disk, yet OS kernel released the lock upon process termination.
        assert lock_file.exists()
        with locked_path(lock_file, timeout_seconds=1.0):
            pass

    def test_multiprocess_same_confirmed_business_key_creates_exactly_one_identity(
        self, tmp_path: Path
    ) -> None:
        ctx = multiprocessing.get_context("spawn")
        reg_dir = str(tmp_path / "reg")
        scope = RecordScope(
            factory_id=uuid4(),
            domain="textile",
            process="weaving",
            dataset_id="mp_same_bk",
            identity_namespace="production_record",
        )
        biz_sha = _sha("SHARED-MP-KEY")
        n_workers = 4
        barrier_q = ctx.Queue()
        result_q = ctx.Queue()
        procs = [
            ctx.Process(
                target=_worker_register_same_bk,
                args=(reg_dir, scope.model_dump_json(), biz_sha, barrier_q, result_q),
            )
            for _ in range(n_workers)
        ]
        for p in procs:
            p.start()
        for _ in range(n_workers):
            barrier_q.put("go")

        outcomes = _join_and_collect(procs, result_q, expected_count=n_workers)
        statuses = [status for status, _ in outcomes]
        assert statuses.count("created") == 1, f"Unexpected outcomes: {outcomes}"
        assert statuses.count("conflict") == n_workers - 1

        # Verify persisted state using a brand-new registry instance.
        fresh = LocalRecordLineageRegistry(Path(reg_dir))
        inv = fresh.inspect_scope_inventory(scope=scope)
        assert inv.is_consistent
        assert inv.identity_count == 1
        assert inv.index_identity_count == 1

    def test_multiprocess_distinct_keys_readers_writers_and_separate_factories(
        self, tmp_path: Path
    ) -> None:
        ctx = multiprocessing.get_context("spawn")
        reg_dir = str(tmp_path / "reg")
        scope_a = RecordScope(
            factory_id=uuid4(),
            domain="textile",
            process="weaving",
            dataset_id="mp_distinct",
            identity_namespace="production_record",
        )
        scope_b = RecordScope(
            factory_id=uuid4(),
            domain="iron",
            process="smelting",
            dataset_id="mp_distinct",
            identity_namespace="production_record",
        )
        result_q = ctx.Queue()
        procs: list[multiprocessing.Process] = [
            ctx.Process(
                target=_worker_register_distinct_bk,
                args=(reg_dir, scope_a.model_dump_json(), f"A-{idx}", result_q),
            )
            for idx in range(3)
        ]
        procs.extend(
            ctx.Process(
                target=_worker_register_distinct_bk,
                args=(reg_dir, scope_b.model_dump_json(), f"B-{idx}", result_q),
            )
            for idx in range(2)
        )
        procs.append(
            ctx.Process(
                target=_worker_reader_loop,
                args=(
                    reg_dir,
                    scope_a.model_dump_json(),
                    [_sha(f"bk-A-{i}") for i in range(3)],
                    result_q,
                ),
            )
        )
        for p in procs:
            p.start()

        outcomes = _join_and_collect(procs, result_q, expected_count=len(procs))
        statuses = [s for s, _ in outcomes]
        assert statuses.count("ok") == 5, f"Unexpected outcomes: {outcomes}"
        assert statuses.count("reader_ok") == 1

        fresh = LocalRecordLineageRegistry(Path(reg_dir))
        inv_a = fresh.inspect_scope_inventory(scope=scope_a)
        inv_b = fresh.inspect_scope_inventory(scope=scope_b)
        assert inv_a.is_consistent and inv_a.identity_count == 3 and inv_a.version_count == 3
        assert inv_b.is_consistent and inv_b.identity_count == 2 and inv_b.version_count == 2

    def test_multiprocess_concurrent_model_promotions_preserve_single_active_model(
        self, tmp_path: Path
    ) -> None:
        from tests.core._lifecycle_test_doubles import (
            create_test_model_registry,
            promotion_comparison,
            register_and_validate_with_double,
        )

        factory_id = uuid4()
        storage_dir = tmp_path / "models"
        reg_dir = tmp_path / "model_reg"
        auth_dir = tmp_path / "model_auth"
        model_storage = LocalModelArtifactStorage(storage_dir)
        reg, auth = create_test_model_registry(
            root_dir=reg_dir,
            model_storage=model_storage,
            authority_dir=auth_dir,
        )
        scope = ModelScope(
            factory_id=factory_id,
            domain="textile",
            process="weaving",
            task_id="waste_target",
        )

        def _make_version(num: int) -> ModelVersion:
            payload = f"mp-bundle-{num}".encode()
            cand = CandidateConfiguration(family="ridge", role=CandidateRole.CHALLENGER)
            ref = CandidateModelReference(
                factory_id=factory_id,
                execution_id=uuid4(),
                candidate_id=cand.candidate_id,
                content_sha256=_sha(f"mp-bundle-{num}"),
                size_bytes=len(payload),
            )
            model_storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(payload))
            return ModelVersion(
                identity=PredictionModelIdentity(
                    model_version_id=uuid4(),
                    factory_id=factory_id,
                    domain="textile",
                    process="weaving",
                    task_id="waste_target",
                    dataset_id="mp_ds",
                    contract_version="1.0.0",
                    task_version="1.0.0",
                    target_version="1.0.0",
                ),
                version_number=num,
                training_run_id=uuid4(),
                selection_id=uuid4(),
                training_dataset_revision_id=uuid4(),
                split_id=uuid4(),
                candidate=cand,
                artifact=ref,
                feature_specification=ModelFeatureSpecification(
                    feature_names=("qty",), target_name="waste"
                ),
                contract_sha256=_sha("c"),
                implementation_sha256=_sha("i"),
            )

        v1 = _make_version(1)
        register_and_validate_with_double(reg=reg, auth=auth, scope=scope, version=v1)
        active_v1 = reg.transition(
            request=ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=v1.model_version_id,
                expected_active_model_version_id=None,
                requested_by="admin",
                reason="Activate v1",
            )
        )

        v2, v3 = _make_version(2), _make_version(3)
        e2, ev2 = register_and_validate_with_double(
            reg=reg,
            auth=auth,
            scope=scope,
            version=v2,
            active_entry=active_v1,
            active_generation=1,
            active_mae=2.0,
            challenger_mae=1.0,
        )
        e3, ev3 = register_and_validate_with_double(
            reg=reg,
            auth=auth,
            scope=scope,
            version=v3,
            active_entry=active_v1,
            active_generation=1,
            active_mae=2.0,
            challenger_mae=1.0,
        )
        cmp2 = promotion_comparison(
            scope=scope, active_entry=active_v1, challenger_entry=e2, evaluation=ev2
        )
        cmp3 = promotion_comparison(
            scope=scope, active_entry=active_v1, challenger_entry=e3, evaluation=ev3
        )

        ctx = multiprocessing.get_context("spawn")
        barrier_q = ctx.Queue()
        result_q = ctx.Queue()
        procs = [
            ctx.Process(
                target=_worker_promote_model,
                args=(
                    str(reg_dir),
                    str(storage_dir),
                    str(auth_dir),
                    scope.model_dump_json(),
                    str(v1.model_version_id),
                    str(target.model_version_id),
                    cmp.model_dump_json(),
                    barrier_q,
                    result_q,
                ),
            )
            for target, cmp in ((v2, cmp2), (v3, cmp3))
        ]
        for p in procs:
            p.start()
        for _ in procs:
            barrier_q.put("go")

        outcomes = _join_and_collect(procs, result_q, expected_count=2)
        statuses = [s for s, _ in outcomes]
        assert statuses.count("promoted") == 1, f"Unexpected outcomes: {outcomes}"
        assert statuses.count("rejected") == 1

        fresh = LocalModelRegistry(root_dir=reg_dir, model_storage=model_storage)
        active = fresh.get_active(scope=scope)
        assert active is not None
        assert active.version.model_version_id in {v2.model_version_id, v3.model_version_id}

    def test_reopening_registry_after_interrupted_write_blocks_until_explicit_recovery(
        self, tmp_path: Path
    ) -> None:
        reg_dir = tmp_path / "reg"
        lin = LocalRecordLineageRegistry(reg_dir)
        scope = RecordScope(
            factory_id=uuid4(),
            domain="textile",
            process="weaving",
            dataset_id="interrupted_ds",
            identity_namespace="production_record",
        )
        ident = RecordIdentity(
            scope=scope,
            business_key_sha256=_sha("BK-1"),
            business_key_fingerprint_version="3.0.0",
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        )
        lin.register_identity(scope=scope, identity=ident)

        # Simulate abrupt process termination leaving .pending_mutation.json on disk.
        marker = lin._pending_mutation_path(scope)
        marker.write_text(json.dumps({"operation": "register_batch"}), encoding="utf-8")

        fresh = LocalRecordLineageRegistry(reg_dir)
        with pytest.raises(RegistryConsistencyError, match="REGISTRY_RECOVERY_REQUIRED"):
            fresh.match(
                scope=scope,
                business_key_sha256=_sha("BK-1"),
                content_sha256=_sha("C-1"),
                content_fingerprint_version="3.0.0",
            )

        # Explicit authorized recovery restores availability without deleting valid JSON.
        inv = fresh.rebuild_scope_index(
            scope=scope,
            authorized_by="site_reliability_engineer",
            reason="Verified JSON intact after simulated crash",
            clear_pending_marker=True,
        )
        assert inv.is_consistent
        assert fresh.get_identity(scope=scope, record_id=ident.record_id) == ident

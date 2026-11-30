"""REM03 residual remediation tests (REM03-R01, REM03-R02, REM03-R03, REM03-R04).

Covers process-termination recovery via Windows spawn subprocesses with explicit
synchronization signals, fault injection, cross-process locking, full TrainingReuseKey
provenance verification, historical compatibility, and textile workflow non-regression.
"""

from __future__ import annotations

import json
import multiprocessing
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from taqamind.core.automl import (
    ControlledAutoMLTrainer,
    LocalTrainingRegistry,
)
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import (
    AcceptancePolicy,
    CandidateConfiguration,
    CandidateRole,
    EvaluationDecision,
    FingerprintFormat,
    FrozenModelSelection,
    LeakageCheck,
    LeakageCheckStatus,
    ModelFamily,
    PipelineContext,
    RecordIdentity,
    RecordIdentityStatus,
    RecordMatchStatus,
    RecordScope,
    RecordUsage,
    RecordUsageRole,
    RecordVersion,
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryScopeError,
    SplitConfiguration,
    SplitStrategy,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    TrainingRunResult,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
)
from taqamind.core.lineage import LocalRecordLineageRegistry
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import (
    LocalDatasetArtifactStorage,
    LocalDatasetRegistry,
    LocalModelArtifactStorage,
)
from taqamind.core.splitting import (
    CoreLeakageValidator,
    LocalRecordUsageRegistry,
    LocalSplitRegistry,
)
from tests.core.test_automl_and_evaluation import _build_contract
from tests.core.test_model_registry_and_prediction import _ingest_through_engineered


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _training_deps(root_dir: Path) -> dict:
    ds_storage = LocalDatasetArtifactStorage(root_dir / "dataset_storage")
    ds_reg = LocalDatasetRegistry(root_dir / "dataset_registry", ds_storage)
    return {
        "dataset_registry": ds_reg,
        "lineage_registry": LocalRecordLineageRegistry(
            root_dir / "lineage_registry", dataset_registry=ds_reg
        ),
        "split_registry": LocalSplitRegistry(root_dir / "split_registry"),
    }


# ---------------------------------------------------------------------------
# Spawn-compatible subprocess workers (Windows safe, explicit signals only)
# ---------------------------------------------------------------------------


def _worker_usage_crash_after_write(
    reg_dir: str,
    scope_json: str,
    usages_json: list[str],
    crash_point: str,
    crash_after_write_num: int,
    signal_conn,
) -> None:
    import taqamind.core.splitting.split_registry as split_mod

    scope = RecordScope.model_validate_json(scope_json)
    usages = tuple(RecordUsage.model_validate_json(item) for item in usages_json)
    reg = LocalRecordUsageRegistry(Path(reg_dir))
    orig_marker = split_mod.write_marker_text
    orig_atomic = split_mod.atomic_write_text
    orig_load = split_mod.load_json_model
    writes = {"count": 0}

    def _marker_hook(path: Path, content: str) -> None:
        orig_marker(path, content)
        if crash_point == "after_descriptor":
            signal_conn.send(("ok", f"descriptor:{path.name}"))
            signal_conn.close()
            os._exit(99)

    def _atomic_hook(path: Path, content: str, *, fsync: bool = True) -> None:
        orig_atomic(path, content, fsync=fsync)
        writes["count"] += 1
        if crash_point == "after_write" and writes["count"] == crash_after_write_num:
            signal_conn.send(("ok", f"written:{writes['count']}:{path.name}"))
            signal_conn.close()
            os._exit(99)

    def _load_hook(path: Path, model_type):
        res = orig_load(path, model_type)
        if crash_point == "before_completion" and writes["count"] >= len(usages):
            signal_conn.send(("ok", f"before_completion:{path.name}"))
            signal_conn.close()
            os._exit(99)
        return res

    split_mod.write_marker_text = _marker_hook
    split_mod.atomic_write_text = _atomic_hook
    split_mod.load_json_model = _load_hook
    try:
        reg.record_usage(scope=scope, usages=usages)
    except BaseException as exc:
        signal_conn.send(("err", f"{type(exc).__name__}:{exc}"))
        signal_conn.close()
        os._exit(98)


def _worker_read_usage_history(
    reg_dir: str,
    scope_json: str,
    record_ids_str: list[str],
    result_q,
) -> None:
    try:
        reg = LocalRecordUsageRegistry(Path(reg_dir))
        scope = RecordScope.model_validate_json(scope_json)
        rec_ids = tuple(UUID(val) for val in record_ids_str)
        history = reg.get_history(scope=scope, record_ids=rec_ids)
        result_q.put(("ok", [str(u.usage_id) for u in history]))
    except BaseException as exc:
        result_q.put(("error", f"{type(exc).__name__}:{exc}"))


def _worker_usage_concurrent_record(
    reg_dir: str,
    scope_json: str,
    usages_json: list[str],
    barrier_q,
    result_q,
) -> None:
    try:
        reg = LocalRecordUsageRegistry(Path(reg_dir))
        scope = RecordScope.model_validate_json(scope_json)
        usages = tuple(RecordUsage.model_validate_json(item) for item in usages_json)
        barrier_q.get(timeout=15.0)
        reg.record_usage(scope=scope, usages=usages)
        result_q.put(("ok", [str(u.usage_id) for u in usages]))
    except BaseException as exc:
        result_q.put(("error", f"{type(exc).__name__}:{exc}"))


def _worker_training_crash_after_write(
    root_dir_str: str,
    factory_id_str: str,
    key_json: str,
    result_json: str,
    crash_after_write_num: int,
    signal_conn,
) -> None:
    import taqamind.core.automl.training_registry as train_mod

    root_dir = Path(root_dir_str)
    reg = LocalTrainingRegistry(
        root_dir / "training_registry",
        model_storage=LocalModelArtifactStorage(root_dir / "model_storage"),
        **_training_deps(root_dir),
    )
    key = TrainingReuseKey.model_validate_json(key_json)
    result = TrainingRunResult.model_validate_json(result_json)
    orig_atomic = train_mod.atomic_write_text
    writes = {"count": 0}

    def _crash_hook(path: Path, content: str, *, fsync: bool = True) -> None:
        orig_atomic(path, content, fsync=fsync)
        writes["count"] += 1
        if writes["count"] == crash_after_write_num:
            signal_conn.send(("ok", f"written:{writes['count']}:{path.name}"))
            signal_conn.close()
            os._exit(99)

    train_mod.atomic_write_text = _crash_hook
    try:
        reg.register_result(factory_id=UUID(factory_id_str), key=key, result=result)
    except BaseException as exc:
        signal_conn.send(("err", f"{type(exc).__name__}:{exc}"))
        signal_conn.close()
        os._exit(98)


def _worker_training_concurrent_register(
    root_dir_str: str,
    factory_id_str: str,
    key_json: str,
    result_json: str,
    barrier_q,
    result_q,
) -> None:
    try:
        root_dir = Path(root_dir_str)
        reg = LocalTrainingRegistry(
            root_dir / "training_registry",
            model_storage=LocalModelArtifactStorage(root_dir / "model_storage"),
            **_training_deps(root_dir),
        )
        key = TrainingReuseKey.model_validate_json(key_json)
        result = TrainingRunResult.model_validate_json(result_json)
        barrier_q.get(timeout=15.0)
        reg.register_result(factory_id=UUID(factory_id_str), key=key, result=result)
        result_q.put(("registered", str(result.training_run_id)))
    except RegistryConflictError as exc:
        result_q.put(("conflict", str(exc)))
    except BaseException as exc:
        result_q.put(("error", f"{type(exc).__name__}:{exc}"))


def _worker_read_training_state(
    root_dir_str: str,
    factory_id_str: str,
    training_run_id_str: str,
    key_json: str,
    result_q,
) -> None:
    root_dir = Path(root_dir_str)
    reg = LocalTrainingRegistry(
        root_dir / "training_registry",
        model_storage=LocalModelArtifactStorage(root_dir / "model_storage"),
        **_training_deps(root_dir),
    )
    key = TrainingReuseKey.model_validate_json(key_json)
    out: dict[str, tuple[str, str]] = {}
    try:
        res = reg.get_result(
            factory_id=UUID(factory_id_str),
            training_run_id=UUID(training_run_id_str),
        )
        out["get_result"] = ("ok", str(res.training_run_id))
    except BaseException as exc:
        out["get_result"] = ("error", f"{type(exc).__name__}:{exc}")

    try:
        reused = reg.find_reusable_result(key=key)
        out["find_reusable_result"] = (
            "ok" if reused is not None else "none",
            str(reused.training_run_id) if reused is not None else "None",
        )
    except BaseException as exc:
        out["find_reusable_result"] = ("error", f"{type(exc).__name__}:{exc}")

    result_q.put(out)


def _worker_lineage_read(
    reg_dir: str, scope_json: str, bk_sha: str, content_sha: str, result_q
) -> None:
    try:
        lin = LocalRecordLineageRegistry(Path(reg_dir))
        scope = RecordScope.model_validate_json(scope_json)
        match = lin.match(
            scope=scope,
            business_key_sha256=bk_sha,
            content_sha256=content_sha,
            content_fingerprint_version="3.0.0",
        )
        result_q.put(("ok", match.status.value))
    except BaseException as exc:
        result_q.put(("error", f"{type(exc).__name__}:{exc}"))


def _run_spawn_and_expect_exit(target, args: tuple, *, expected_exit: int = 99) -> str:
    ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=target, args=(*args, child_conn))
    proc.start()
    child_conn.close()
    try:
        assert parent_conn.poll(20.0), "Timed out waiting for post-write crash signal."
        kind, signal = parent_conn.recv()
        proc.join(timeout=20.0)
        assert kind == "ok", f"Child raised unexpected error before crash: {signal}"
        assert proc.exitcode == expected_exit, f"Expected exit {expected_exit}, got {proc.exitcode}"
        return signal
    finally:
        parent_conn.close()
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=5.0)


def _spawn_read(target, args: tuple):
    ctx = multiprocessing.get_context("spawn")
    res_q = ctx.Queue()
    proc = ctx.Process(target=target, args=(*args, res_q))
    proc.start()
    try:
        result = res_q.get(timeout=20.0)
        proc.join(timeout=20.0)
        assert proc.exitcode == 0, f"Reader exited with {proc.exitcode}"
        return result
    finally:
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=5.0)
        res_q.close()


def _build_full_training_fixture(
    base_dir: Path,
    *,
    seed: int = 42,
    factory_id: UUID | None = None,
    services: CorePlatformServices | None = None,
    mode: TrainingMode = TrainingMode.INITIAL,
    previous_model_version_id: UUID | None = None,
    candidates: tuple[CandidateConfiguration, ...] | None = None,
    impl_sha: str | None = None,
    row_offset: int = 0,
) -> dict:
    svc = services or CorePlatformServices.create_local(base_dir)
    contract = _build_contract()
    fid = factory_id or uuid4()
    t0 = datetime.now(UTC) - timedelta(hours=1)
    ctx = PipelineContext(
        factory_id=fid,
        dataset_revision_id=uuid4(),
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=DatasetPurpose.TRAINING,
        created_at=t0 + timedelta(minutes=10),
    )

    lines = ["run_id,lot_id,run_ts,planned_mass_kg,line_code,scrap_kg"]
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    for idx in range(36):
        n = row_offset + idx
        lot = f"LOT_{n // 2:03d}"
        ts = (base_ts + timedelta(hours=n)).isoformat()
        mass = 100.0 + (idx % 7) * 50.0
        line = "L1" if idx % 2 == 0 else "L2"
        scrap = round(0.05 * mass + (12.0 if line == "L2" else 2.0), 3)
        lines.append(f"R{n:03d},{lot},{ts},{mass},{line},{scrap}")
    payload = ("\n".join(lines) + "\n").encode("utf-8")

    engineered = _ingest_through_engineered(svc, ctx=ctx, contract=contract, csv_payload=payload)
    scope = RecordScope(
        factory_id=fid,
        domain=ctx.domain,
        process=ctx.process,
        dataset_id=ctx.dataset_id,
        identity_namespace="production_record",
    )
    membership = svc.lineage_registry.get_membership(
        scope=scope, dataset_revision_id=engineered.metadata.revision_id
    )
    readiness = svc.readiness_checker.assess(context=ctx, artifact=engineered, contract=contract)
    readiness.require_split_eligibility()
    manifest = svc.splitter.split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.GROUP_TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=seed,
            justification="Chronological split for REM03 fixture.",
        ),
    )
    svc.split_registry.register_split(factory_id=fid, manifest=manifest)
    leakage = svc.leakage_validator.validate(readiness=readiness, manifest=manifest)
    leakage.require_training_eligibility()
    svc.split_registry.register_leakage_validation(factory_id=fid, validation=leakage)
    auth = svc.split_registry.issue_training_authorization(
        factory_id=fid, validation_id=leakage.validation_id
    )

    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        maximum_test_mae=25.0,
        justification="Require >= 1% improvement.",
        created_at=ctx.created_at - timedelta(minutes=5),
    )
    config = TrainingConfiguration(
        random_seed=seed,
        candidates=candidates
        or (
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER),
        ),
        justification="Minimal AutoML config for REM03 tests.",
    )
    intent = TrainingIntent(
        context=ctx,
        mode=mode,
        requested_by="rem03-test",
        reason="REM03 verification fixture.",
        previous_model_version_id=previous_model_version_id,
    )
    trainer = ControlledAutoMLTrainer(
        development_data_provider=svc.development_data_provider,
        model_storage=svc.model_storage,
        implementation_override_sha256=impl_sha or _sha("rem03-core-impl"),
    )
    effective_impl = trainer.implementation_sha256
    svc.training_registry.register_intent(
        factory_id=fid,
        intent=intent,
        contract=contract,
        policy=policy,
        implementation_sha256=effective_impl,
    )

    run_result = trainer.train(
        authorization=auth,
        contract=contract,
        configuration=config,
        policy=policy,
    )

    reuse_key = TrainingReuseKey.from_intent(
        intent=intent,
        dataset_content_sha256=engineered.reference.content_sha256,
        contract_sha256=calculate_contract_fingerprint(contract),
        split_sha256=calculate_split_fingerprint(manifest, membership),
        training_configuration_sha256=trainer.configuration_fingerprint(config, policy),
        implementation_sha256=effective_impl,
    )
    return {
        "root_dir": base_dir,
        "services": svc,
        "factory_id": fid,
        "scope": scope,
        "ctx": ctx,
        "contract": contract,
        "engineered": engineered,
        "readiness": readiness,
        "manifest": manifest,
        "membership": membership,
        "auth": auth,
        "policy": policy,
        "config": config,
        "intent": intent,
        "impl_sha": effective_impl,
        "run_result": run_result,
        "reuse_key": reuse_key,
        "training_registry": svc.training_registry,
    }


def _make_usage(
    scope: RecordScope, *, role: RecordUsageRole = RecordUsageRole.PROTECTED_TEST
) -> RecordUsage:
    return RecordUsage(
        scope=scope,
        record_id=uuid4(),
        record_version_id=uuid4(),
        execution_id=uuid4(),
        split_id=uuid4(),
        role=role,
    )


# ---------------------------------------------------------------------------
# Defect Reproduction Proofs & Acceptance Tests
# ---------------------------------------------------------------------------


def test_repro_rem03_r02_usage_crash_after_first_write_never_exposes_partial_history(
    tmp_path: Path,
) -> None:
    reg_dir = tmp_path / "usage"
    scope = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="r02_repro",
        identity_namespace="production_record",
    )
    u1, u2 = _make_usage(scope), _make_usage(scope)

    _run_spawn_and_expect_exit(
        _worker_usage_crash_after_write,
        (
            str(reg_dir),
            scope.model_dump_json(),
            [u1.model_dump_json(), u2.model_dump_json()],
            "after_write",
            1,
        ),
    )

    status, payload = _spawn_read(
        _worker_read_usage_history,
        (str(reg_dir), scope.model_dump_json(), [str(u1.record_id), str(u2.record_id)]),
    )
    assert status == "ok"
    assert sorted(payload) == sorted([str(u1.usage_id), str(u2.usage_id)])


def test_repro_rem03_r01_rebuild_preserves_pending_marker_when_index_build_fails(
    tmp_path: Path,
) -> None:
    lin = LocalRecordLineageRegistry(tmp_path / "lineage")
    scope = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="r01_repro",
        identity_namespace="production_record",
    )
    ident = RecordIdentity(
        scope=scope,
        business_key_sha256=_sha("r01-bk"),
        business_key_fingerprint_version="3.0.0",
        business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
        status=RecordIdentityStatus.CONFIRMED,
    )
    lin.register_identity(scope=scope, identity=ident)
    marker = lin._pending_mutation_path(scope)
    marker.write_text(json.dumps({"operation": "register_identity"}), encoding="utf-8")

    with (
        patch.object(
            lin,
            "_build_index_from_validated_json",
            side_effect=OSError("Injected index build failure"),
        ),
        pytest.raises(OSError, match="Injected index build failure"),
    ):
        lin.rebuild_scope_index(
            scope=scope,
            authorized_by="sre",
            reason="Test recovery failure retention",
            clear_pending_marker=True,
        )

    assert marker.is_file(), "Pending marker disappeared despite failed index rebuild!"
    fresh = LocalRecordLineageRegistry(tmp_path / "lineage")
    with pytest.raises(RegistryConsistencyError, match="REGISTRY_RECOVERY_REQUIRED"):
        fresh.match(
            scope=scope,
            business_key_sha256=_sha("r01-bk"),
            content_sha256=_sha("r01-content"),
            content_fingerprint_version="3.0.0",
        )


@pytest.mark.parametrize("crash_write_num", [1, 2, 3])
def test_repro_rem03_r03_training_crash_after_every_write_recovers_consistently(
    tmp_path: Path, crash_write_num: int
) -> None:
    fx = _build_full_training_fixture(tmp_path)
    run_result = fx["run_result"]
    reuse_key = fx["reuse_key"]

    _run_spawn_and_expect_exit(
        _worker_training_crash_after_write,
        (
            str(fx["root_dir"]),
            str(fx["factory_id"]),
            reuse_key.model_dump_json(),
            run_result.model_dump_json(),
            crash_write_num,
        ),
    )

    out = _spawn_read(
        _worker_read_training_state,
        (
            str(fx["root_dir"]),
            str(fx["factory_id"]),
            str(run_result.training_run_id),
            reuse_key.model_dump_json(),
        ),
    )
    assert out["get_result"] == ("ok", str(run_result.training_run_id))
    assert out["find_reusable_result"] == ("ok", str(run_result.training_run_id))


def test_repro_rem03_r04_tampered_training_configuration_sha256_is_rejected(
    tmp_path: Path,
) -> None:
    fx = _build_full_training_fixture(tmp_path)
    tampered_key = fx["reuse_key"].model_copy(
        update={"training_configuration_sha256": _sha("tampered-training-config")}
    )
    with pytest.raises(RegistryConflictError):
        fx["training_registry"].register_result(
            factory_id=fx["factory_id"],
            key=tampered_key,
            result=fx["run_result"],
        )


# ---------------------------------------------------------------------------
# REM03-R02 Acceptance Suite
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("crash_point", "crash_num"),
    [
        ("after_descriptor", 0),
        ("after_write", 2),
        ("before_completion", 0),
    ],
)
def test_rem03_r02_crash_points_and_leakage_validator_recovery(
    tmp_path: Path, crash_point: str, crash_num: int
) -> None:
    svc = CorePlatformServices.create_local(tmp_path / "store")
    fx = _build_full_training_fixture(tmp_path / "store", services=svc)
    scope = fx["scope"]
    manifest = fx["manifest"]
    membership = fx["membership"]
    versions = {m.record_id: m.record_version_id for m in membership.memberships}

    usages = tuple(
        RecordUsage(
            scope=scope,
            record_id=rid,
            record_version_id=versions[rid],
            execution_id=fx["ctx"].execution_id,
            split_id=manifest.split_id,
            role=RecordUsageRole.PROTECTED_TEST,
        )
        for rid in manifest.test.record_ids[:4]
    )
    if len(usages) < 4:
        extra = (_make_usage(scope), _make_usage(scope), _make_usage(scope))
        usages = usages + extra[: 4 - len(usages)]

    _run_spawn_and_expect_exit(
        _worker_usage_crash_after_write,
        (
            str(tmp_path / "store" / "usage_registry"),
            scope.model_dump_json(),
            [u.model_dump_json() for u in usages],
            crash_point,
            crash_num,
        ),
    )

    # First recovery attempt fails -> descriptor preserved; retry succeeds & recovers all 4!
    fresh_reg = LocalRecordUsageRegistry(tmp_path / "store" / "usage_registry")
    scope_dir = fresh_reg._scope_dir(scope)
    assert any(p.name.startswith(".pending_usage_") for p in scope_dir.iterdir())

    orig_atomic = __import__(
        "taqamind.core.splitting.split_registry", fromlist=["atomic_write_text"]
    ).atomic_write_text
    if crash_point != "before_completion":
        with (
            patch(
                "taqamind.core.splitting.split_registry.atomic_write_text",
                side_effect=OSError("Transient recovery disk fault"),
            ),
            pytest.raises(OSError, match="Transient recovery disk fault"),
        ):
            fresh_reg.get_history(scope=scope, record_ids=tuple(u.record_id for u in usages))
        assert any(p.name.startswith(".pending_usage_") for p in scope_dir.iterdir())
        _ = orig_atomic

    # LeakageValidator reads usage history in a clean instance -> recovers all & blocks reuse!
    leakage2 = CoreLeakageValidator(svc.dataset_storage, svc.lineage_registry, fresh_reg).validate(
        readiness=fx["readiness"], manifest=manifest
    )
    by_check = {c.check: c.status for c in leakage2.checks}
    assert by_check[LeakageCheck.HISTORICAL_USAGE] == LeakageCheckStatus.FAILED
    assert not any(p.name.startswith(".pending_usage_") for p in scope_dir.iterdir())


def test_rem03_r02_corrupt_descriptor_mismatched_scope_and_evaluation_failure(
    tmp_path: Path,
) -> None:
    reg = LocalRecordUsageRegistry(tmp_path / "usage")
    scope = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="r02_corrupt",
        identity_namespace="production_record",
    )
    u1 = _make_usage(scope)
    reg.record_usage(scope=scope, usages=(u1,))

    # Retry identical is idempotent; conflicting duplicate in batch & vs disk rejected before write.
    reg.record_usage(scope=scope, usages=(u1,))
    u2 = _make_usage(scope)
    with pytest.raises(RegistryConflictError):
        reg.record_usage(
            scope=scope, usages=(u2, u2.model_copy(update={"role": RecordUsageRole.TRAIN}))
        )
    assert reg.get_history(scope=scope, record_ids=(u2.record_id,)) == ()

    # Corrupt descriptor blocks readers fail-closed and remains intact.
    bad_desc = reg._pending_descriptor_path(scope, uuid4())
    bad_desc.write_text("{corrupt-descriptor", encoding="utf-8")
    with pytest.raises(RegistryConsistencyError, match="USAGE_RECOVERY_FAILED"):
        reg.get_history(scope=scope, record_ids=(u1.record_id,))
    assert bad_desc.is_file()
    bad_desc.unlink()

    # Scope mismatch in descriptor fails closed.
    other_scope = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="other",
        identity_namespace="production_record",
    )
    wrong_id = uuid4()
    wrong_desc = reg._pending_descriptor_path(scope, wrong_id)
    wrong_desc.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "operation": "record_usage_batch",
                "operation_id": str(wrong_id),
                "scope": other_scope.model_dump(mode="json"),
                "records": [_make_usage(other_scope).model_dump(mode="json")],
                "started_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RegistryConsistencyError, match="USAGE_RECOVERY_FAILED"):
        reg.get_history(scope=scope, record_ids=(u1.record_id,))
    wrong_desc.unlink()

    # Recorded PROTECTED_TEST usage stays persisted if evaluation fails post-exposure.
    svc = CorePlatformServices.create_local(tmp_path / "eval_fail_store")
    fx = _build_full_training_fixture(tmp_path / "eval_fail_store", services=svc)
    svc.training_registry.register_result(
        factory_id=fx["factory_id"], key=fx["reuse_key"], result=fx["run_result"]
    )
    selection = FrozenModelSelection.from_training_run(
        training_run=fx["run_result"], policy=fx["policy"]
    )
    evaluator = svc.create_evaluator(fx["contract"])
    selected_cand = next(
        r
        for r in fx["run_result"].successful_results
        if r.candidate_id == selection.selected_candidate_id
    )
    assert selected_cand.model_reference is not None
    # Inject scoring failure after the protected provider commits exposure.
    with (
        patch.object(
            evaluator,
            "_score_fitted",
            side_effect=RuntimeError("Simulated scoring artifact failure"),
        ),
        pytest.raises(RuntimeError, match="Simulated scoring artifact failure"),
    ):
        evaluator.evaluate(selection=selection, manifest=fx["manifest"])

    exposed = svc.usage_registry.get_history(
        scope=fx["scope"], record_ids=fx["manifest"].test.record_ids
    )
    assert len(exposed) == len(fx["manifest"].test.record_ids)
    assert all(item.role == RecordUsageRole.PROTECTED_TEST for item in exposed)


def test_rem03_r02_concurrent_processes_same_and_different_scopes(tmp_path: Path) -> None:
    reg_dir = tmp_path / "usage_mp"
    scope_a = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="mp_a",
        identity_namespace="production_record",
    )
    scope_b = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="mp_b",
        identity_namespace="production_record",
    )
    batch_a1 = [_make_usage(scope_a) for _ in range(3)]
    batch_a2 = [_make_usage(scope_a) for _ in range(3)]
    batch_b = [_make_usage(scope_b) for _ in range(2)]

    ctx = multiprocessing.get_context("spawn")
    barrier_q = ctx.Queue()
    result_q = ctx.Queue()
    procs = [
        ctx.Process(
            target=_worker_usage_concurrent_record,
            args=(
                str(reg_dir),
                scope_a.model_dump_json(),
                [u.model_dump_json() for u in batch_a1],
                barrier_q,
                result_q,
            ),
        ),
        ctx.Process(
            target=_worker_usage_concurrent_record,
            args=(
                str(reg_dir),
                scope_a.model_dump_json(),
                [u.model_dump_json() for u in batch_a2],
                barrier_q,
                result_q,
            ),
        ),
        ctx.Process(
            target=_worker_usage_concurrent_record,
            args=(
                str(reg_dir),
                scope_b.model_dump_json(),
                [u.model_dump_json() for u in batch_b],
                barrier_q,
                result_q,
            ),
        ),
    ]
    for p in procs:
        p.start()
    try:
        for _ in procs:
            barrier_q.put("go")
        outcomes = [result_q.get(timeout=20.0) for _ in procs]
        for p in procs:
            p.join(timeout=20.0)
            assert p.exitcode == 0
    finally:
        for p in procs:
            if p.is_alive():
                p.kill()
                p.join(timeout=5.0)
        barrier_q.close()
        result_q.close()

    assert all(status == "ok" for status, _ in outcomes)
    reg = LocalRecordUsageRegistry(reg_dir)
    hist_a = reg.get_history(
        scope=scope_a, record_ids=tuple(u.record_id for u in (*batch_a1, *batch_a2))
    )
    hist_b = reg.get_history(scope=scope_b, record_ids=tuple(u.record_id for u in batch_b))
    assert len(hist_a) == 6
    assert len(hist_b) == 2


# ---------------------------------------------------------------------------
# REM03-R01 Acceptance Suite
# ---------------------------------------------------------------------------


def test_rem03_r01_failure_phases_partial_batch_cache_and_unrelated_scope(
    tmp_path: Path,
) -> None:
    lin = LocalRecordLineageRegistry(tmp_path / "lin")
    scope_a = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="ds_a",
        identity_namespace="production_record",
    )
    scope_b = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="ds_b",
        identity_namespace="production_record",
    )
    id_a = RecordIdentity(
        scope=scope_a,
        business_key_sha256=_sha("bk-a1"),
        business_key_fingerprint_version="3.0.0",
        business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
        status=RecordIdentityStatus.CONFIRMED,
    )
    ver_a = RecordVersion(
        identity=id_a,
        content_sha256=_sha("c-a1"),
        content_fingerprint_version="3.0.0",
        source_dataset_revision_id=uuid4(),
    )
    lin.register_batch(scope=scope_a, identities=(id_a,), versions=(ver_a,))

    id_b = RecordIdentity(
        scope=scope_b,
        business_key_sha256=_sha("bk-b1"),
        business_key_fingerprint_version="3.0.0",
        business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
        status=RecordIdentityStatus.CONFIRMED,
    )
    lin.register_identity(scope=scope_b, identity=id_b)

    # Warm verified cache for scope_a.
    assert (
        lin.match(
            scope=scope_a,
            business_key_sha256=_sha("bk-a1"),
            content_sha256=_sha("c-a1"),
            content_fingerprint_version="3.0.0",
        ).status
        == RecordMatchStatus.EXACT_MATCH
    )

    # 1) Partial register_batch marker (some JSON files written, others missing) cannot be cleared!
    missing_id = uuid4()
    marker = lin._pending_mutation_path(scope_a)
    marker.write_text(
        json.dumps(
            {
                "operation": "register_batch",
                "identities": [str(id_a.record_id), str(missing_id)],
                "versions": [str(ver_a.record_version_id)],
                "manifest_revision_id": None,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RegistryConsistencyError, match="INCOMPLETE_BATCH_OPERATION"):
        lin.rebuild_scope_index(
            scope=scope_a,
            authorized_by="sre",
            reason="Attempt clear on partial batch",
            clear_pending_marker=True,
        )
    assert marker.is_file()
    assert lin._scope_dir(scope_a) not in lin._verified_scopes

    # Unrelated scope_b stays usable throughout!
    assert lin.get_identity(scope=scope_b, record_id=id_b.record_id) == id_b

    # 2) Complete batch marker, then inject post-os.replace fsync failure -> requires reconcile.
    marker.write_text(
        json.dumps(
            {
                "operation": "register_batch",
                "identities": [str(id_a.record_id)],
                "versions": [str(ver_a.record_version_id)],
                "manifest_revision_id": None,
            }
        ),
        encoding="utf-8",
    )
    with (
        patch(
            "taqamind.core.lineage.record_lineage.fsync_directory",
            side_effect=OSError("Post-replace fsync failure"),
        ),
        pytest.raises(RegistryConsistencyError, match="INDEX_POST_REPLACE_FSYNC_FAILED"),
    ):
        lin.rebuild_scope_index(
            scope=scope_a,
            authorized_by="sre",
            reason="Simulate post-replace fsync failure",
            clear_pending_marker=True,
        )
    assert marker.is_file()
    assert lin._scope_dir(scope_a) not in lin._verified_scopes

    # 3) Simulate failure during post-build verification -> marker remains intact.
    orig_inspect = lin._inspect_scope_inventory_internal
    call_num = {"n": 0}

    def _fail_second_inspect(*, scope, ignore_pending_marker=False):
        call_num["n"] += 1
        if call_num["n"] == 2:
            return orig_inspect(scope=scope, ignore_pending_marker=False)  # fails pre-clear verify
        return orig_inspect(scope=scope, ignore_pending_marker=ignore_pending_marker)

    with (
        patch.object(lin, "_inspect_scope_inventory_internal", side_effect=_fail_second_inspect),
        pytest.raises(RegistryConsistencyError, match="pre-clear SQLite/JSON verification failed"),
    ):
        lin.rebuild_scope_index(
            scope=scope_a,
            authorized_by="sre",
            reason="Verify failure keeps marker",
            clear_pending_marker=True,
        )
    assert marker.is_file()

    # 4) Delete/corrupt index and retry recovery -> succeeds and fresh process reads cleanly!
    lin._index_db_path(scope_a).write_bytes(b"corrupt-sqlite")
    inv = lin.rebuild_scope_index(
        scope=scope_a,
        authorized_by="sre",
        reason="Retry after transient recovery failures",
        clear_pending_marker=True,
    )
    assert inv.is_consistent
    assert not marker.is_file()

    status, match_status = _spawn_read(
        _worker_lineage_read,
        (str(tmp_path / "lin"), scope_a.model_dump_json(), _sha("bk-a1"), _sha("c-a1")),
    )
    assert (status, match_status) == ("ok", "exact_match")

    # 5) Orphan version in JSON refuses rebuild and keeps marker intact if present.
    orphan_ver = RecordVersion(
        identity=RecordIdentity(
            scope=scope_a,
            business_key_sha256=_sha("ghost-bk"),
            business_key_fingerprint_version="3.0.0",
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        ),
        content_sha256=_sha("ghost-c"),
        content_fingerprint_version="3.0.0",
        source_dataset_revision_id=uuid4(),
    )
    orphan_path = lin._version_path(scope_a, orphan_ver.record_version_id)
    orphan_path.write_text(orphan_ver.model_dump_json(), encoding="utf-8")
    marker.write_text(json.dumps({"operation": "register_version"}), encoding="utf-8")
    with pytest.raises(RegistryConsistencyError, match="ORPHAN_HISTORICAL_VERSION"):
        lin.rebuild_scope_index(
            scope=scope_a,
            authorized_by="sre",
            reason="Should refuse corrupt/orphan JSON",
            clear_pending_marker=True,
        )
    assert marker.is_file()


# ---------------------------------------------------------------------------
# REM03-R03 Acceptance Suite
# ---------------------------------------------------------------------------


def test_rem03_r03_missing_dangling_mismatched_retry_partial_recovery_and_legacy(
    tmp_path: Path,
) -> None:
    fx = _build_full_training_fixture(tmp_path / "main")
    reg: LocalTrainingRegistry = fx["training_registry"]
    fid = fx["factory_id"]
    run_res = fx["run_result"]
    key = fx["reuse_key"]

    # Idempotent retry succeeds cleanly.
    reg.register_result(factory_id=fid, key=key, result=run_res)
    reg.register_result(factory_id=fid, key=key, result=run_res)
    assert reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id) == run_res
    assert reg.find_reusable_result(key=key) == run_res

    # Missing reuse pointer detected by both get_result and find_reusable_result.
    reuse_path = reg._reuse_path(factory_id=fid, fingerprint=key.fingerprint)
    reuse_backup = reuse_path.read_text(encoding="utf-8")
    reuse_path.unlink()
    with pytest.raises(RegistryConsistencyError, match="INCOMPLETE_TRAINING_PUBLICATION"):
        reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id)
    with pytest.raises(RegistryConsistencyError, match="INCOMPLETE_TRAINING_PUBLICATION"):
        reg.find_reusable_result(key=key)
    reuse_path.write_text(reuse_backup, encoding="utf-8")

    # Missing execution pointer detected.
    exec_path = reg._execution_path(factory_id=fid, execution_id=fx["ctx"].execution_id)
    exec_backup = exec_path.read_text(encoding="utf-8")
    exec_path.unlink()
    with pytest.raises(RegistryConsistencyError, match="INCOMPLETE_TRAINING_PUBLICATION"):
        reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id)
    with pytest.raises(RegistryConsistencyError, match="INCOMPLETE_TRAINING_PUBLICATION"):
        reg.find_reusable_result(key=key)

    # Mismatched training_run_id across execution pointer rejected.
    exec_path.write_text(
        json.dumps({"execution_id": str(fx["ctx"].execution_id), "training_run_id": str(uuid4())}),
        encoding="utf-8",
    )
    with pytest.raises(RegistryConsistencyError, match="mismatches"):
        reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id)
    with pytest.raises(RegistryConsistencyError, match="mismatches"):
        reg.find_reusable_result(key=key)
    exec_path.write_text(exec_backup, encoding="utf-8")

    # Dangling pointer (missing result file) detected.
    result_path = reg._result_path(factory_id=fid, training_run_id=run_res.training_run_id)
    result_backup = result_path.read_text(encoding="utf-8")
    result_path.unlink()
    with pytest.raises(RegistryConsistencyError, match="Dangling"):
        reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id)
    with pytest.raises(RegistryConsistencyError, match="Dangling"):
        reg.find_reusable_result(key=key)
    result_path.write_text(result_backup, encoding="utf-8")

    # Legacy pre-journal triple (execution pointer lacks reuse_fingerprint):
    # - Compatible historical result stays readable via get_result
    # - Unprovable legacy result without intent/provenance fails closed on find_reusable_result
    exec_path.write_text(
        json.dumps(
            {
                "execution_id": str(fx["ctx"].execution_id),
                "training_run_id": str(run_res.training_run_id),
            }
        ),
        encoding="utf-8",
    )
    assert reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id) == run_res
    reg._intent_path(factory_id=fid, execution_id=fx["ctx"].execution_id).unlink()
    assert reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id) == run_res
    with pytest.raises(RegistryConsistencyError, match="MISSING_PROVENANCE_DATA"):
        reg.find_reusable_result(key=key)


def test_rem03_r03_partial_recovery_failure_retry_and_concurrent_conflict(tmp_path: Path) -> None:
    fx = _build_full_training_fixture(tmp_path / "rec")
    reg: LocalTrainingRegistry = fx["training_registry"]
    fid = fx["factory_id"]
    run_res = fx["run_result"]
    key = fx["reuse_key"]

    _run_spawn_and_expect_exit(
        _worker_training_crash_after_write,
        (
            str(fx["root_dir"]),
            str(fid),
            key.model_dump_json(),
            run_res.model_dump_json(),
            1,
        ),
    )
    # First recovery fails -> journal remains intact; retry succeeds cleanly!
    with (
        patch(
            "taqamind.core.automl.training_registry.atomic_write_text",
            side_effect=OSError("Recovery I/O error"),
        ),
        pytest.raises(OSError, match="Recovery I/O error"),
    ):
        reg.get_result(factory_id=fid, training_run_id=run_res.training_run_id)

    assert any(p.name.startswith(".pending_result_") for p in reg._factory_dir(fid).iterdir())
    assert reg.find_reusable_result(key=key) == run_res
    assert not any(p.name.startswith(".pending_result_") for p in reg._factory_dir(fid).iterdir())

    # Concurrent processes racing to register conflicting runs under the same key.
    fx2 = _build_full_training_fixture(tmp_path / "conc")
    res_alt = fx2["run_result"].model_copy(update={"training_run_id": uuid4()})
    mp_ctx = multiprocessing.get_context("spawn")
    barrier_q = mp_ctx.Queue()
    result_q = mp_ctx.Queue()
    procs = [
        mp_ctx.Process(
            target=_worker_training_concurrent_register,
            args=(
                str(fx2["root_dir"]),
                str(fx2["factory_id"]),
                fx2["reuse_key"].model_dump_json(),
                fx2["run_result"].model_dump_json(),
                barrier_q,
                result_q,
            ),
        ),
        mp_ctx.Process(
            target=_worker_training_concurrent_register,
            args=(
                str(fx2["root_dir"]),
                str(fx2["factory_id"]),
                fx2["reuse_key"].model_dump_json(),
                res_alt.model_dump_json(),
                barrier_q,
                result_q,
            ),
        ),
    ]
    for p in procs:
        p.start()
    try:
        for _ in procs:
            barrier_q.put("go")
        outcomes = [result_q.get(timeout=20.0) for _ in procs]
        for p in procs:
            p.join(timeout=20.0)
            assert p.exitcode == 0
    finally:
        for p in procs:
            if p.is_alive():
                p.kill()
                p.join(timeout=5.0)
        barrier_q.close()
        result_q.close()

    statuses = sorted(s for s, _ in outcomes)
    assert statuses == ["conflict", "registered"]


# ---------------------------------------------------------------------------
# REM03-R04 Acceptance Suite
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tamper_field",
    [
        "factory_id",
        "domain",
        "process",
        "task_id",
        "dataset_id",
        "contract_version",
        "task_version",
        "target_version",
        "mode",
        "dataset_content_sha256",
        "contract_sha256",
        "split_sha256",
        "training_configuration_sha256",
        "implementation_sha256",
    ],
)
def test_rem03_r04_rejects_modifying_every_influential_reuse_key_field(
    tmp_path: Path, tamper_field: str
) -> None:
    fx = _build_full_training_fixture(tmp_path)
    reg: LocalTrainingRegistry = fx["training_registry"]
    key: TrainingReuseKey = fx["reuse_key"]

    updates: dict = {}
    if tamper_field == "factory_id":
        updates["factory_id"] = uuid4()
    elif tamper_field in {"domain", "process", "task_id", "dataset_id"}:
        updates[tamper_field] = f"tampered_{tamper_field}"
    elif tamper_field in {"contract_version", "task_version", "target_version"}:
        updates[tamper_field] = "9.9.9"
    elif tamper_field == "mode":
        updates["mode"] = TrainingMode.RETRAINING
        updates["previous_model_version_id"] = uuid4()
    else:
        updates[tamper_field] = _sha(f"tampered-{tamper_field}")

    tampered = key.model_copy(update=updates)
    expected_exc = RegistryScopeError if tamper_field == "factory_id" else RegistryConflictError
    with pytest.raises(expected_exc):
        reg.register_result(factory_id=fx["factory_id"], key=tampered, result=fx["run_result"])


def test_rem03_r04_retraining_previous_model_development_split_vs_manifest_and_missing_deps(
    tmp_path: Path,
) -> None:
    svc = CorePlatformServices.create_local(tmp_path / "retrain")
    fx1 = _build_full_training_fixture(tmp_path / "retrain", services=svc, seed=42)
    svc.training_registry.register_result(
        factory_id=fx1["factory_id"], key=fx1["reuse_key"], result=fx1["run_result"]
    )
    # Also test wrong DevelopmentSplit hash vs SplitManifest is rejected.
    wrong_dev_split_hash = _sha(fx1["run_result"].development_split.model_dump_json())
    with pytest.raises(RegistryConflictError, match="split_sha256"):
        svc.training_registry.register_result(
            factory_id=fx1["factory_id"],
            key=fx1["reuse_key"].model_copy(update={"split_sha256": wrong_dev_split_hash}),
            result=fx1["run_result"],
        )

    # Different config on separate execution works and does not collide with fx1.
    fx_cfg2 = _build_full_training_fixture(
        tmp_path / "retrain",
        factory_id=fx1["factory_id"],
        services=svc,
        seed=77,
        row_offset=100,
        candidates=(
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.ELASTIC_NET, role=CandidateRole.CHALLENGER),
        ),
    )
    svc.training_registry.register_result(
        factory_id=fx_cfg2["factory_id"], key=fx_cfg2["reuse_key"], result=fx_cfg2["run_result"]
    )
    assert svc.training_registry.find_reusable_result(key=fx1["reuse_key"]) == fx1["run_result"]
    assert (
        svc.training_registry.find_reusable_result(key=fx_cfg2["reuse_key"])
        == fx_cfg2["run_result"]
    )

    # Missing model artifact rejected.
    fx_bad_art = _build_full_training_fixture(tmp_path / "bad_art")
    cand_ref = fx_bad_art["run_result"].successful_results[0].model_reference
    assert cand_ref is not None
    art_path = tmp_path / "bad_art" / "model_storage" / cand_ref.storage_key
    art_path.write_bytes(b"corrupted-model-bytes")
    with pytest.raises(RegistryConflictError, match="integrity verification"):
        fx_bad_art["training_registry"].register_result(
            factory_id=fx_bad_art["factory_id"],
            key=fx_bad_art["reuse_key"],
            result=fx_bad_art["run_result"],
        )

    # Missing verification dependencies (dataset_registry / split_registry / model_storage) fail.
    no_deps_reg = LocalTrainingRegistry(tmp_path / "retrain" / "training_registry")
    with pytest.raises(RegistryConsistencyError, match="MISSING_PROVENANCE_DEPENDENCY"):
        no_deps_reg.find_reusable_result(key=fx1["reuse_key"])

    # Retraining mode previous_model_version_id tampering rejected.
    from taqamind.core.interfaces.model_registry import (
        ModelFeatureSpecification,
        ModelScope,
        ModelVersion,
        PredictionModelIdentity,
    )

    sel = FrozenModelSelection.from_training_run(
        training_run=fx1["run_result"], policy=fx1["policy"]
    )
    ev = svc.create_evaluator(fx1["contract"]).evaluate(selection=sel, manifest=fx1["manifest"])
    sel = ev.selection
    best_cand = fx1["run_result"].best_challenger
    assert best_cand is not None and best_cand.model_reference is not None
    m_scope = ModelScope(
        factory_id=fx1["factory_id"],
        domain=fx1["ctx"].domain,
        process=fx1["ctx"].process,
        task_id=fx1["ctx"].task_id,
    )
    prev_ver = ModelVersion(
        identity=PredictionModelIdentity(
            model_version_id=uuid4(),
            factory_id=fx1["factory_id"],
            domain=fx1["ctx"].domain,
            process=fx1["ctx"].process,
            task_id=fx1["ctx"].task_id,
            dataset_id=fx1["ctx"].dataset_id,
            contract_version=fx1["ctx"].contract_version,
            task_version=fx1["ctx"].task_version,
            target_version=fx1["ctx"].target_version,
        ),
        version_number=1,
        training_run_id=fx1["run_result"].training_run_id,
        selection_id=sel.selection_id,
        training_dataset_revision_id=fx1["engineered"].metadata.revision_id,
        split_id=fx1["manifest"].split_id,
        candidate=fx1["config"].get_candidate(best_cand.candidate_id),
        artifact=best_cand.model_reference,
        feature_specification=ModelFeatureSpecification(
            feature_names=fx1["contract"].predictor_names,
            target_name=fx1["contract"].target.feature.name,
            target_unit=fx1["contract"].target.feature.unit,
        ),
        contract_sha256=calculate_contract_fingerprint(fx1["contract"]),
        implementation_sha256=fx1["impl_sha"],
    )
    svc.model_registry.register_candidate(scope=m_scope, version=prev_ver)
    svc.model_registry.apply_evaluation(
        scope=m_scope, model_version_id=prev_ver.model_version_id, evaluation=ev
    )
    fx_rt = _build_full_training_fixture(
        tmp_path / "retrain",
        factory_id=fx1["factory_id"],
        services=svc,
        seed=88,
        row_offset=300,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=prev_ver.model_version_id,
    )
    with pytest.raises(RegistryConflictError, match="previous_model_version_id"):
        svc.training_registry.register_result(
            factory_id=fx_rt["factory_id"],
            key=fx_rt["reuse_key"].model_copy(update={"previous_model_version_id": uuid4()}),
            result=fx_rt["run_result"],
        )
    svc.training_registry.register_result(
        factory_id=fx_rt["factory_id"], key=fx_rt["reuse_key"], result=fx_rt["run_result"]
    )
    assert svc.training_registry.find_reusable_result(key=fx_rt["reuse_key"]) == fx_rt["run_result"]


def test_rem03_r04_textile_workflow_integration_unaffected(tmp_path: Path) -> None:
    from taqamind.core.feature_engineering import DeterministicFeatureEngineer
    from taqamind.domains.textile.config import build_default_training_configuration
    from taqamind.domains.textile.pipeline import TextilePipelineService
    from taqamind.domains.textile.weaving import (
        build_synthetic_weaving_confirmation,
        build_weaving_dataset_contract,
        generate_synthetic_weaving_prediction_frame,
        generate_synthetic_weaving_training_frame,
    )

    orig_fe_init = DeterministicFeatureEngineer.__init__

    def _compat_fe_init(self, *args, **kwargs):
        kwargs.setdefault("allow_unverified_callbacks", True)
        orig_fe_init(self, *args, **kwargs)

    service = TextilePipelineService(tmp_path / "textile_store")
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()
    df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    csv_path = tmp_path / "weaving.csv"
    df.to_csv(csv_path, index=False)

    with patch.object(DeterministicFeatureEngineer, "__init__", _compat_fe_init):
        prep = service.ingest_and_prepare(
            factory_id=factory_id,
            process_id="weaving",
            csv_path=csv_path,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )
        res = service.train(
            factory_id=factory_id,
            process_id="weaving",
            prepared=prep,
            contract=contract,
            training_config=build_default_training_configuration(include_heavy=False),
            policy=AcceptancePolicy(
                minimum_improvement_pct=0.5,
                justification="REM03 textile check.",
                created_at=prep.context.created_at - timedelta(minutes=1),
            ),
        )
        assert res.evaluation.decision == EvaluationDecision.ACCEPTED
        pred_df = generate_synthetic_weaving_prediction_frame(num_batches=4, seed=99)
        pred_csv = tmp_path / "weaving_pred.csv"
        pred_df.to_csv(pred_csv, index=False)
        pred_res = service.predict(
            factory_id=factory_id,
            process_id="weaving",
            csv_path=pred_csv,
            contract=contract,
        )
        assert len(pred_res.predictions) == len(pred_df)


def _fail_after_replacement(module, target, message):
    original = module.atomic_write_text

    def write(path, content):
        original(path, content)
        if target(path):
            raise OSError(message)

    return patch.object(module, "atomic_write_text", write)


def test_usage_retains_recovery_after_replacement_error(tmp_path):
    from taqamind.core.splitting import split_registry

    root = tmp_path / "usage"
    registry = LocalRecordUsageRegistry(root)
    scope = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="r02_flush",
        identity_namespace="production_record",
    )
    first, second = _make_usage(scope), _make_usage(scope)
    with (
        _fail_after_replacement(
            split_registry, lambda path: path.stem == str(first.usage_id), "flush"
        ),
        pytest.raises(OSError, match="flush"),
    ):
        registry.record_usage(scope=scope, usages=(first, second))
    fresh = LocalRecordUsageRegistry(root)
    history = fresh.get_history(scope=scope, record_ids=(first.record_id, second.record_id))
    assert {usage.usage_id for usage in history} == {first.usage_id, second.usage_id}


def test_training_retains_recovery_after_replacement_error(tmp_path):
    from taqamind.core.automl import training_registry

    fx = _build_full_training_fixture(tmp_path)
    run, key, factory = fx["run_result"], fx["reuse_key"], fx["factory_id"]
    with (
        _fail_after_replacement(
            training_registry, lambda path: path.parent.name == "results", "flush"
        ),
        pytest.raises(OSError, match="flush"),
    ):
        fx["training_registry"].register_result(factory_id=factory, key=key, result=run)
    fresh = CorePlatformServices.create_local(fx["root_dir"]).training_registry
    assert fresh.get_result(factory_id=factory, training_run_id=run.training_run_id) == run
    assert fresh.find_reusable_result(key=key) == run


def test_lineage_restores_marker_if_flush_after_removal_fails(tmp_path):
    from taqamind.core.lineage import record_lineage

    registry = LocalRecordLineageRegistry(tmp_path)
    scope = RecordScope(
        factory_id=uuid4(),
        domain="textile",
        process="weaving",
        dataset_id="r01_flush",
        identity_namespace="production_record",
    )
    registry.register_identity(
        scope=scope,
        identity=RecordIdentity(
            scope=scope,
            business_key_sha256=_sha("r01-flush"),
            business_key_fingerprint_version="3.0.0",
            business_key_fingerprint_format=FingerprintFormat.CANONICAL_V3,
            status=RecordIdentityStatus.CONFIRMED,
        ),
    )
    marker = registry._pending_mutation_path(scope)
    original_text = '{"operation":"register_identity"}'
    marker.write_text(original_text, encoding="utf-8")
    original_sync = record_lineage.fsync_directory

    def flush(path):
        if not marker.exists():
            raise OSError("marker removal flush")
        original_sync(path)

    kwargs = dict(
        scope=scope, authorized_by="test", reason="recovery retry", clear_pending_marker=True
    )
    with (
        patch.object(record_lineage, "fsync_directory", flush),
        pytest.raises(OSError, match="marker removal flush"),
    ):
        registry.rebuild_scope_index(**kwargs)
    assert marker.read_text(encoding="utf-8") == original_text
    fresh = LocalRecordLineageRegistry(tmp_path)
    assert fresh.rebuild_scope_index(**kwargs).is_consistent
    assert not marker.exists()


def test_wp05_current_reuse_rejects_legacy_provenance_but_reads_result(tmp_path: Path) -> None:
    fixture = _build_full_training_fixture(tmp_path)
    registry = fixture["training_registry"]
    result, key = fixture["run_result"], fixture["reuse_key"]
    legacy_provenance = result.provenance.model_copy(
        update={"preprocessing_version": None, "implementation_override_sha256": None}
    )
    legacy_result = result.model_copy(update={"provenance": legacy_provenance})
    registry.register_result(factory_id=key.factory_id, key=key, result=legacy_result)
    assert (
        registry.get_result(factory_id=key.factory_id, training_run_id=result.training_run_id)
        == legacy_result
    )
    assert registry.find_reusable_result(key=key) is None
    standalone = LocalTrainingRegistry(
        fixture["root_dir"] / "training_registry", model_storage=fixture["services"].model_storage
    )
    assert standalone.find_reusable_result(key=key) is None

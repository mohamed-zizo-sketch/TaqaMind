"""Regressions for current-policy execution before access."""

import multiprocessing
from multiprocessing.connection import wait
from time import monotonic, sleep
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_info

from taqamind.core.automl import _candidate_supervisor
from taqamind.core.automl._candidate_transport import read_partition, stage_partition
from taqamind.core.automl.candidate_preprocessing import _validate_predictors, predictor_schema
from taqamind.core.automl.data_access import LocalDevelopmentDataProvider
from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts.enums import DataType, MissingValuePolicy
from taqamind.core.interfaces.candidates import CandidateStatus, TrainingRunResult
from taqamind.core.interfaces.execution_policy import execution_plan, resolve_candidate
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    ModelParameter,
    TrainingBudget,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import (
    TrainingIntent,
    TrainingMode,
    TrainingReuseKey,
    calculate_contract_fingerprint,
    calculate_current_configuration_fingerprint,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
)
from tests.core.test_automl_and_evaluation import (
    AcceptancePolicy,
    _build_contract,
    _setup_split_and_registries,
)
from tests.core.wp06_worker_fixtures import (
    crash_worker,
    hold_worker,
    malformed_worker,
    memory_worker,
)


def configuration(*parameters, budget=None, extra=()):
    return TrainingConfiguration(
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
                parameters=tuple(ModelParameter(name=k, value=v) for k, v in parameters),
            ),
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            *extra,
        ),
        budget=budget or TrainingBudget(),
        justification="Synthetic WP06 regression.",
    )


@pytest.mark.parametrize(
    ("parameters", "budget", "message"),
    [
        ((("alhpa", 2),), None, "alhpa"),
        ((("alpha", True),), None, "alpha"),
        ((("alpha", "2"),), None, "alpha"),
        ((), TrainingBudget(max_parallel_jobs=2), "max_parallel_jobs"),
    ],
)
def test_invalid_current_policy_is_rejected_before_preparation(parameters, budget, message):
    provider = Mock()
    provider.prepare.side_effect = AssertionError("invalid configuration reached data preparation")
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=Mock())
    with pytest.raises(ValueError, match=message):
        trainer.train(
            authorization=None,
            contract=_build_contract(),
            configuration=configuration(*parameters, budget=budget),
            policy=AcceptancePolicy(
                minimum_improvement_pct=0.5, justification="Synthetic regression."
            ),
        )
    provider.prepare.assert_not_called()


_APPROVAL = AcceptancePolicy(minimum_improvement_pct=0.5, justification="Synthetic WP06 data.")


def test_resolved_defaults_and_independent_historical_hash():
    implicit = configuration()
    explicit = configuration(("alpha", 1))
    assert implicit.candidates[0].candidate_id != explicit.candidates[0].candidate_id
    get_hash = calculate_current_configuration_fingerprint
    assert get_hash(implicit, _APPROVAL, xgboost=True) == get_hash(
        explicit, _APPROVAL, xgboost=True
    )
    assert get_hash(implicit, _APPROVAL, xgboost=True) != get_hash(
        implicit, _APPROVAL, xgboost=False
    )
    assert calculate_training_configuration_fingerprint(
        implicit, _APPROVAL
    ) != calculate_training_configuration_fingerprint(explicit, _APPROVAL)
    for family in ModelFamily:
        role = (
            CandidateRole.BASELINE
            if family
            in {
                ModelFamily.DUMMY_REGRESSOR,
                ModelFamily.HISTORICAL_RATE,
            }
            else CandidateRole.CHALLENGER
        )
        resolved = resolve_candidate(CandidateConfiguration(family=family, role=role))
        assert dict(resolved.parameters) or family == ModelFamily.HISTORICAL_RATE


def test_preflight_duplicate_schedule_and_legacy_decode():
    equivalent_ridge = configuration(("alpha", 1.0)).candidates[0]
    with pytest.raises(ValueError, match="Duplicate effective"):
        execution_plan(configuration(extra=(equivalent_ridge,)))
    with pytest.raises(ValueError, match="hard memory enforcement"):
        execution_plan(configuration(budget=TrainingBudget(memory_mode="hard_required")))
    old = configuration(("alpha", "1"), budget=TrainingBudget(max_parallel_jobs=5))
    assert TrainingConfiguration.model_validate_json(old.model_dump_json()) == old
    rate = CandidateConfiguration(family=ModelFamily.HISTORICAL_RATE, role=CandidateRole.BASELINE)
    alternative = configuration(("alpha", 0.8)).candidates[0]
    plan = execution_plan(configuration(extra=(alternative, rate)))
    assert [entry.requested.family for entry in plan] == [
        ModelFamily.DUMMY_REGRESSOR,
        ModelFamily.HISTORICAL_RATE,
        ModelFamily.RIDGE,
        ModelFamily.RIDGE,
    ]
    assert plan[-1].requested == alternative


@pytest.mark.parametrize(
    "family, key, value",
    [
        (ModelFamily.RANDOM_FOREST, "n_estimators", 1.5),
        (ModelFamily.RANDOM_FOREST, "max_depth", None),
        (ModelFamily.ELASTIC_NET, "l1_ratio", 0),
        (ModelFamily.XGBOOST, "max_depth", 0),
        (ModelFamily.HIST_GRADIENT_BOOSTING, "max_iter", 1001),
        (ModelFamily.HURDLE_REGRESSION, "max_iter", True),
    ],
)
def test_complexity_and_family_contracts(family, key, value):
    entry = CandidateConfiguration(
        family=family,
        role=CandidateRole.CHALLENGER,
        parameters=(ModelParameter(name=key, value=value),),
    )
    with pytest.raises(ValueError, match=key):
        resolve_candidate(entry)


@pytest.mark.parametrize("scalar", [float("inf"), float("nan")])
def test_nonfinite_values_are_rejected(scalar):
    with pytest.raises(ValueError):
        ModelParameter(name="alpha", value=scalar)


def test_nullable_typed_round_trip(tmp_path):
    source_contract = _build_contract()
    names = tuple(source_contract.predictor_names)
    mass, category = names
    contract = source_contract.model_copy(
        update={
            "features": tuple(
                f.model_copy(
                    update={
                        "data_type": DataType.INTEGER,
                        "nullable": True,
                        "missing_policy": MissingValuePolicy.ALLOW,
                    }
                )
                if f.name == mass
                else f.model_copy(
                    update={
                        "nullable": True,
                        "missing_policy": MissingValuePolicy.ALLOW,
                    }
                )
                if f.name == category
                else f
                for f in source_contract.features
            )
        }
    )
    big = 2**53 + 1
    frame = pd.DataFrame(
        {
            category: ["fit", None, "not_seen"],
            mass: pd.Series([big, None, 0], dtype=object),
        }
    )
    snap = _validate_predictors(frame, predictor_schema(contract))
    path = tmp_path / "train.jsonl"
    target = np.array([1.0, 2.0, 3.0])
    desc = stage_partition(
        path, snap, target, byte_limit=4096, deadline=monotonic() + 2, partition="train"
    )
    actual, values = read_partition(
        path, desc, contract, byte_limit=4096, partition="train", expected_rows=3
    )
    assert tuple(actual.columns) == names
    for name in names:
        pd.testing.assert_series_equal(snap.columns[name], actual.columns[name])
    assert int(actual.columns[mass].iloc[0]) == big
    np.testing.assert_array_equal(values, target)
    with pytest.raises(ValueError, match="digest"):
        read_partition(
            path, (desc[0], "0" * 64), contract, byte_limit=4096, partition="train", expected_rows=3
        )
    with pytest.raises(ValueError, match="limit"):
        stage_partition(
            tmp_path / "too_big.jsonl",
            snap,
            target,
            byte_limit=3,
            deadline=monotonic() + 2,
            partition="train",
        )


@pytest.mark.parametrize(
    ("worker", "reason", "seconds", "memory", "ready"),
    [
        (hold_worker, "CANDIDATE_TIMEOUT", 0.10, 1024**3, False),
        (hold_worker, "CANDIDATE_TIMEOUT", 2.00, 1024**3, True),
        (memory_worker, "MEMORY_LIMIT", 8.00, 32 * 1024**2, True),
        (crash_worker, "WORKER_EXIT", 8.00, 1024**3, False),
        (malformed_worker, "WORKER_PROTOCOL_ERROR", 8.00, 1024**3, True),
    ],
)
def test_real_windows_worker_lifecycle(tmp_path, worker, reason, seconds, memory, ready):
    observed = _candidate_supervisor.supervise(
        tmp_path,
        tmp_path,
        {"ready": ready, "limit": memory},
        monotonic() + seconds,
        worker=worker,
    )
    assert observed.reason == reason
    assert observed.exit_code is not None
    if reason in {"MEMORY_LIMIT", "CANDIDATE_TIMEOUT"}:
        assert observed.terminated
    if reason == "MEMORY_LIMIT":
        assert observed.peak_rss > memory
        assert observed.parent_rss_before > 0


def _flow(tmp_path):
    fixture = _setup_split_and_registries(tmp_path)
    (
        contract,
        ctx,
        ing,
        membership,
        manifest,
        auth,
        data,
        storage,
        ds,
        lineage,
        splits,
        usage,
        registry,
        _,
    ) = fixture
    provider = LocalDevelopmentDataProvider(
        partition_root=tmp_path / "dev",
        storage=data,
        dataset_registry=ds,
        lineage_registry=lineage,
        split_registry=splits,
        usage_registry=usage,
    )
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=storage)
    return trainer, provider, storage, contract, ctx, ing, membership, manifest, auth, registry


def _publish(flow, cfg, run):
    trainer, _, _, contract, ctx, ing, membership, manifest, _, registry = flow
    intent = TrainingIntent(
        context=ctx,
        mode=TrainingMode.INITIAL,
        requested_by="wp06-test",
        reason="Synthetic controlled reuse.",
    )
    registry.register_intent(factory_id=ctx.factory_id, intent=intent)
    key = TrainingReuseKey.from_intent(
        intent=intent,
        dataset_content_sha256=ing.reference.content_sha256,
        contract_sha256=calculate_contract_fingerprint(contract),
        split_sha256=calculate_split_fingerprint(manifest, membership),
        training_configuration_sha256=trainer.configuration_fingerprint(cfg, _APPROVAL),
        implementation_sha256=trainer.implementation_sha256,
    )
    registry.register_result(factory_id=ctx.factory_id, key=key, result=run)
    return registry, key


@pytest.mark.parametrize("truncated", [False, True])
def test_real_registry_complete_negative_or_truncated(tmp_path, monkeypatch, truncated):
    flow = _flow(tmp_path)
    trainer, provider, _, contract, ctx, _, _, _, auth, _ = flow
    # Huge alpha is valid and makes the challenger effectively a mean predictor.
    # A Dummy mean baseline makes its tiny differences scientifically unimportant.
    cfg = configuration(("alpha", 1e100))
    ridge, dummy = cfg.candidates
    dummy = dummy.model_copy(
        update={"parameters": (ModelParameter(name="strategy", value="mean"),)}
    )
    cfg = cfg.model_copy(update={"candidates": (ridge, dummy)})
    if truncated:
        cfg = configuration(budget=TrainingBudget(max_training_seconds=1))
        original = provider.prepare

        def delayed(**kwargs):
            access = original(**kwargs)
            sleep(0.8)
            return access

        monkeypatch.setattr(provider, "prepare", delayed)
    parent = threadpool_info()
    run = trainer.train(authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL)
    assert threadpool_info() == parent
    assert [entry.candidate_id for entry in run.results] == [c.candidate_id for c in cfg.candidates]
    assert [entry.execution.schedule_position for entry in run.results] == [1, 0]
    assert TrainingRunResult.model_validate_json(run.model_dump_json()) == run
    registry, key = _publish(flow, cfg, run)
    assert (
        registry.get_result(factory_id=ctx.factory_id, training_run_id=run.training_run_id) == run
    )
    reused = registry.find_reusable_result(key=key)
    if truncated:
        assert reused is None and not run.eligible_for_final_evaluation
        assert all(entry.status == CandidateStatus.SKIPPED for entry in run.results)
        assert all(entry.execution.reason == "RUN_BUDGET_EXHAUSTED" for entry in run.results)
    else:
        assert reused == run
        assert not run.eligible_for_final_evaluation
        assert all(entry.status == CandidateStatus.SUCCEEDED for entry in run.results)
        assert all(entry.execution.native_pools for entry in run.results)
        assert all(limit == 1 for entry in run.results for _, limit in entry.execution.native_pools)


@pytest.mark.parametrize("fault", ["late_message", "late_put", "wrong_digest", "wrong_profile"])
def test_coordinator_checks_completion_window_and_publication(tmp_path, monkeypatch, fault):
    from datetime import UTC, datetime
    from hashlib import sha256
    from types import SimpleNamespace
    from uuid import uuid4

    from taqamind.core.automl import _candidate_execution
    from taqamind.core.automl._candidate_supervisor import Completion, Observation
    from taqamind.core.interfaces.candidates import ValidationMetric
    from taqamind.core.interfaces.training import RegressionMetric

    clock = [1.0]
    monkeypatch.setattr(_candidate_execution, "monotonic", lambda: clock[0])
    cfg = configuration()
    planned = execution_plan(cfg)[0]
    context = SimpleNamespace(
        factory_id=uuid4(), execution_id=uuid4(), created_at=datetime.now(UTC)
    )
    storage = Mock()

    def put(**kwargs):
        assert kwargs["stream"].read() == b"bounded test payload"
        if fault == "late_put":
            clock[0] = 3.1

    storage.put.side_effect = put

    def worker_output(folder, inputs, request, deadline):
        payload = b"bounded test payload"
        (folder / "bundle").write_bytes(payload)
        if fault == "late_message":
            clock[0] = 3.1
        return Observation(
            pid=1234,
            exit_code=0,
            completion=Completion(
                version=1,
                run=request["run"],
                candidate_id=request["candidate_id"],
                status="succeeded",
                bundle_version=1,
                family=ModelFamily.DUMMY_REGRESSOR,
                profile=("wrong" if fault == "wrong_profile" else "dummy"),
                preprocessing_version=2,
                phases={},
                native_pools=[],
                size=len(payload),
                digest="0" * 64 if fault == "wrong_digest" else sha256(payload).hexdigest(),
                validation_rows=3,
                metrics=(ValidationMetric(metric=RegressionMetric.MAE, value=1.0),),
            ),
        )

    result = _candidate_execution.execute_trial(
        planned,
        0,
        workspace=tmp_path,
        request={
            "run": str(uuid4()),
            "limit": 1024,
            "validation_rows": 3,
            "metrics": ["mae"],
        },
        context=context,
        execution_deadline=3,
        run_deadline=3.25,
        xgboost=False,
        model_storage=storage,
        supervisor=worker_output,
    )
    assert result.status == CandidateStatus.FAILED
    assert result.model_reference is None
    assert not list(tmp_path.iterdir())
    if fault == "late_put":
        storage.put.assert_called_once()
        assert result.execution.unreferenced_artifact == storage.put.call_args.kwargs["reference"]
        assert result.execution.reason == "CANDIDATE_TIMEOUT"
    else:
        storage.put.assert_not_called()
        assert result.execution.reason == (
            "CANDIDATE_TIMEOUT" if fault == "late_message" else "WORKER_PROTOCOL_ERROR"
        )


def test_sampling_dependency_failure_prevents_preparation(monkeypatch):
    import builtins

    imported = builtins.__import__

    def import_without_psutil(name, *args, **kwargs):
        if name == "psutil":
            raise ModuleNotFoundError(name="psutil")
        return imported(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_psutil)
    provider = Mock()
    trainer = ControlledAutoMLTrainer(development_data_provider=provider, model_storage=Mock())
    with pytest.raises(ValueError, match="sampled monitoring"):
        trainer.train(
            authorization=None,
            contract=_build_contract(),
            configuration=configuration(),
            policy=_APPROVAL,
        )
    provider.prepare.assert_not_called()


@pytest.mark.parametrize("fault", ["oversized", "wrong_identity", "duplicate", "no_completion"])
def test_real_worker_rejects_invalid_protocol(tmp_path, fault):
    from functools import partial
    from uuid import uuid4

    from tests.core.wp06_worker_fixtures import rejected_protocol_worker

    worker = partial(rejected_protocol_worker, fault=fault)
    observation = _candidate_supervisor.supervise(
        tmp_path,
        tmp_path,
        {"run": str(uuid4()), "candidate_id": str(uuid4()), "limit": 1024**3},
        monotonic() + 5,
        worker=worker,
    )
    assert observation.reason == "WORKER_PROTOCOL_ERROR"
    assert observation.completion is None and observation.exit_code == 0


def test_exact_mae_tie_is_independent_of_candidate_uuid_order(tmp_path):
    from uuid import UUID, uuid4

    flow = _flow(tmp_path)
    trainer, _, _, contract, _, _, _, _, auth, _ = flow
    alternative = configuration(("alpha", 2)).candidates[0]
    cfg = configuration(extra=(alternative,))
    result = trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL
    )
    first, _, last = result.results
    assert first.status == last.status == CandidateStatus.SUCCEEDED
    last = last.model_copy(update={"validation_metrics": first.validation_metrics})
    for flipped in (False, True):
        # Deliberately make UUID order prefer a different candidate in each run.
        low, high = UUID(int=1), UUID(int=2)
        first_id, last_id = (low, high) if flipped else (high, low)
        replacements = {first.candidate_id: first_id, last.candidate_id: last_id}
        candidates = tuple(
            candidate.model_copy(
                update={
                    "candidate_id": replacements.get(candidate.candidate_id, candidate.candidate_id)
                }
            )
            for candidate in cfg.candidates
        )
        records = []
        for entry in (first, result.results[1], last):
            candidate_id = replacements.get(entry.candidate_id, entry.candidate_id)
            records.append(
                entry.model_copy(
                    update={
                        "candidate_id": candidate_id,
                        "result_id": uuid4(),
                        "model_reference": entry.model_reference.model_copy(
                            update={"candidate_id": candidate_id}
                        ),
                    }
                )
            )
        tied = TrainingRunResult.model_validate(
            result.model_copy(
                update={
                    "configuration": cfg.model_copy(update={"candidates": candidates}),
                    "results": tuple(records),
                }
            ).model_dump()
        )
        assert tied.best_challenger.candidate_id == first_id


@pytest.mark.parametrize("cause", ["memory", "crash"])
def test_resource_truncated_results_register_and_remain_nonreusable(tmp_path, monkeypatch, cause):
    flow = _flow(tmp_path)
    trainer, _, _, contract, ctx, _, _, _, auth, _ = flow
    if cause == "crash":
        monkeypatch.setattr(_candidate_supervisor, "candidate_worker", crash_worker)
    cfg = configuration(budget=TrainingBudget(max_memory_mb=1 if cause == "memory" else 1024))
    result = trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL
    )
    registry, key = _publish(flow, cfg, result)
    expected = "MEMORY_LIMIT" if cause == "memory" else "WORKER_EXIT"
    assert {entry.execution.reason for entry in result.results} == {expected}
    assert all(entry.model_reference is None for entry in result.results)
    assert not result.execution_complete and not result.eligible_for_final_evaluation
    assert (
        registry.get_result(factory_id=ctx.factory_id, training_run_id=result.training_run_id)
        == result
    )
    assert registry.find_reusable_result(key=key) is None
    assert not registry._reuse_path(factory_id=ctx.factory_id, fingerprint=key.fingerprint).exists()


def test_deterministic_optional_absence_is_reusable_only_for_matching_capability(
    tmp_path, monkeypatch
):
    from taqamind.core.automl import trainer as trainer_module
    from taqamind.core.automl import training_registry

    monkeypatch.setattr(trainer_module, "xgboost_available", lambda: False)
    monkeypatch.setattr(training_registry, "xgboost_available", lambda: False)
    flow = _flow(tmp_path)
    trainer, _, _, contract, _, _, _, _, auth, _ = flow
    xgb = CandidateConfiguration(family=ModelFamily.XGBOOST, role=CandidateRole.CHALLENGER)
    cfg = configuration(extra=(xgb,))
    result = trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL
    )
    registry, key = _publish(flow, cfg, result)
    assert result.results[-1].execution.reason == "OPTIONAL_DEPENDENCY_UNAVAILABLE"
    assert result.execution_complete
    assert registry.find_reusable_result(key=key) == result
    monkeypatch.setattr(training_registry, "xgboost_available", lambda: True)
    assert registry.find_reusable_result(key=key) is None


# ---------------------------------------------------------------------------
# Checkpoint C (R01-R05) targeted remediation & adversarial regressions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case",
    ["missing_mae", "undefined_mae", "duplicate_metrics", "storage_error"],
)
def test_r01_semantic_validation_blocks_publication_before_put(tmp_path, case):
    from datetime import UTC, datetime
    from hashlib import sha256
    from types import SimpleNamespace
    from uuid import uuid4

    from taqamind.core.automl import _candidate_execution
    from taqamind.core.automl._candidate_supervisor import Completion, Observation
    from taqamind.core.interfaces.candidates import ValidationMetric
    from taqamind.core.interfaces.training import RegressionMetric

    cfg = configuration()
    planned = execution_plan(cfg)[0]
    context = SimpleNamespace(
        factory_id=uuid4(), execution_id=uuid4(), created_at=datetime.now(UTC)
    )
    storage = Mock()
    if case == "storage_error":
        storage.put.side_effect = OSError("disk full")

    def worker_output(folder, inputs, request, deadline):
        payload = b"bounded test payload"
        (folder / "bundle").write_bytes(payload)
        if case == "missing_mae":
            metrics = [ValidationMetric(metric=RegressionMetric.RMSE, value=1.0)]
        elif case == "undefined_mae":
            metrics = [
                ValidationMetric(
                    metric=RegressionMetric.MAE, value=None, undefined_reason="zero_denom"
                )
            ]
        elif case == "duplicate_metrics":
            metrics = [
                ValidationMetric(metric=RegressionMetric.MAE, value=1.0),
                ValidationMetric(metric=RegressionMetric.MAE, value=1.0),
            ]
        else:
            metrics = [ValidationMetric(metric=RegressionMetric.MAE, value=1.0)]
        return Observation(
            pid=1234,
            exit_code=0,
            monitoring_samples=1,
            peak_rss=1024,
            completion=Completion(
                version=1,
                run=request["run"],
                candidate_id=request["candidate_id"],
                status="succeeded",
                bundle_version=1,
                family=ModelFamily.DUMMY_REGRESSOR,
                profile="dummy",
                preprocessing_version=2,
                phases={},
                native_pools=[],
                size=len(payload),
                digest=sha256(payload).hexdigest(),
                validation_rows=3,
                metrics=metrics,
            ),
        )

    req = {
        "run": str(uuid4()),
        "limit": 1024,
        "validation_rows": 3,
        "metrics": (
            ["rmse"]
            if case == "missing_mae"
            else ["mae", "mae"]
            if case == "duplicate_metrics"
            else ["mae"]
        ),
    }
    if case == "storage_error":
        with pytest.raises(OSError, match="disk full"):
            _candidate_execution.execute_trial(
                planned,
                0,
                workspace=tmp_path,
                request=req,
                context=context,
                execution_deadline=monotonic() + 10,
                run_deadline=monotonic() + 11,
                xgboost=False,
                model_storage=storage,
                supervisor=worker_output,
            )
        storage.put.assert_called_once()
        return

    res = _candidate_execution.execute_trial(
        planned,
        0,
        workspace=tmp_path,
        request=req,
        context=context,
        execution_deadline=monotonic() + 10,
        run_deadline=monotonic() + 11,
        xgboost=False,
        model_storage=storage,
        supervisor=worker_output,
    )
    assert res.status == CandidateStatus.FAILED
    assert res.execution.reason == "WORKER_PROTOCOL_ERROR"
    assert res.model_reference is None
    storage.put.assert_not_called()


def test_r02_monitoring_failure_boundaries_and_fast_exit(tmp_path, monkeypatch):
    import psutil

    # 1) AccessDenied while worker is alive fails closed with MONITORING_UNAVAILABLE and reaps it.
    class _DeniedPsutil:
        NoSuchProcess = psutil.NoSuchProcess
        AccessDenied = psutil.AccessDenied

        @staticmethod
        def Process(pid=None):
            if pid is None:
                return psutil.Process()
            raise psutil.AccessDenied(pid)

        wait_procs = staticmethod(psutil.wait_procs)

    monkeypatch.setattr(_candidate_supervisor, "require_monitoring", lambda: (_DeniedPsutil, None))
    denied_dir = tmp_path / "denied"
    denied_dir.mkdir()
    obs_denied = _candidate_supervisor.supervise(
        denied_dir,
        denied_dir,
        {"ready": True, "limit": 1024**3},
        monotonic() + 5,
        worker=hold_worker,
    )
    assert obs_denied.reason == "MONITORING_UNAVAILABLE"
    assert obs_denied.terminated
    assert obs_denied.exit_code is not None
    assert obs_denied.monitoring_samples == 0

    # 2) NoSuchProcess during initial lookup while worker is still alive also fails closed.
    class _MissingWhileAlivePsutil:
        NoSuchProcess = psutil.NoSuchProcess
        AccessDenied = psutil.AccessDenied

        @staticmethod
        def Process(pid=None):
            if pid is None:
                return psutil.Process()
            raise psutil.NoSuchProcess(pid)

        wait_procs = staticmethod(psutil.wait_procs)

    monkeypatch.setattr(
        _candidate_supervisor, "require_monitoring", lambda: (_MissingWhileAlivePsutil, None)
    )
    missing_dir = tmp_path / "missing"
    missing_dir.mkdir()
    obs_missing = _candidate_supervisor.supervise(
        missing_dir,
        missing_dir,
        {"ready": True, "limit": 1024**3},
        monotonic() + 5,
        worker=hold_worker,
    )
    assert obs_missing.reason == "MONITORING_UNAVAILABLE"
    assert obs_missing.terminated

    # 3) Normal worker exit before first sample is NOT treated as MONITORING_UNAVAILABLE.
    spawn_context = multiprocessing.get_context("spawn")
    create_worker = spawn_context.Process
    worker_process = None

    def capture_worker(*args, **kwargs):
        nonlocal worker_process
        worker_process = create_worker(*args, **kwargs)
        return worker_process

    class _FastExitPsutil:
        NoSuchProcess = psutil.NoSuchProcess
        AccessDenied = psutil.AccessDenied

        @staticmethod
        def Process(pid=None):
            if pid is None:
                return psutil.Process()
            # Observe exit readiness without consuming the supervisor's POSIX wait status.
            assert worker_process is not None and worker_process.pid == pid
            assert wait([worker_process.sentinel], timeout=5), "Spawned worker did not exit"
            raise psutil.NoSuchProcess(pid)

        wait_procs = staticmethod(psutil.wait_procs)

    fast_dir = tmp_path / "fast"
    fast_dir.mkdir()
    with monkeypatch.context() as fast_exit:
        fast_exit.setattr(spawn_context, "Process", capture_worker)
        fast_exit.setattr(
            _candidate_supervisor, "require_monitoring", lambda: (_FastExitPsutil, None)
        )
        obs_fast = _candidate_supervisor.supervise(
            fast_dir,
            fast_dir,
            {"ready": True, "limit": 1024**3},
            monotonic() + 5,
            worker=crash_worker,
        )
    # The supervisor owns the reap and retains crash_worker's actual exit status.
    assert obs_fast.reason == "WORKER_EXIT"
    assert obs_fast.exit_code == 9
    assert not obs_fast.terminated
    assert obs_fast.monitoring_samples == 0

    # 4) Unconfirmed cleanup raises RuntimeError and prevents subsequent candidate admission.
    monkeypatch.undo()
    monkeypatch.setattr(
        _candidate_supervisor,
        "_reap",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            RuntimeError("Candidate worker cleanup could not be verified")
        ),
    )
    reap_dir = tmp_path / "reap"
    reap_dir.mkdir()
    with pytest.raises(RuntimeError, match="cleanup could not be verified"):
        _candidate_supervisor.supervise(
            reap_dir,
            reap_dir,
            {"ready": False, "limit": 1024**3},
            monotonic() + 0.1,
            worker=hold_worker,
        )


def test_r03_versioned_execution_evidence_consistency(tmp_path):
    from pydantic import ValidationError

    from taqamind.core.interfaces.candidates import (
        CandidateExecutionEvidence,
        CandidateModelReference,
        RunExecutionEvidence,
    )
    from taqamind.core.interfaces.results import ExecutionError

    # Negative phase durations rejected in CandidateExecutionEvidence and RunExecutionEvidence
    with pytest.raises(ValidationError):
        CandidateExecutionEvidence(
            schedule_position=0,
            effective_parameters={"strategy": "median"},
            elapsed_seconds=1.0,
            phases={"fit": -0.1},
        )
    with pytest.raises(ValidationError):
        RunExecutionEvidence(
            xgboost_available=False,
            threshold_bytes=1024,
            sample_seconds=0.025,
            elapsed_seconds=1.0,
            phases={"preflight": -0.01},
        )

    # Produce a valid baseline run and mutate single invariants to confirm rejection
    flow = _flow(tmp_path)
    trainer, _, _, contract, _, _, _, _, auth, _ = flow
    cfg = configuration()
    valid_run = trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL
    )
    res_ridge, res_dummy = (
        valid_run.results
    )  # request order: ridge, dummy (schedule: dummy=0, ridge=1)

    def _revalidate(updated_run: TrainingRunResult) -> None:
        TrainingRunResult.model_validate(updated_run.model_dump())

    # 1) SUCCEEDED with peak_worker_rss > threshold_bytes
    _bad_rss = res_ridge.model_copy(
        update={
            "execution": res_ridge.execution.model_copy(
                update={"peak_worker_rss": valid_run.execution.threshold_bytes + 1}
            )
        }
    )
    with pytest.raises(ValidationError):
        _revalidate(valid_run.model_copy(update={"results": (_bad_rss, res_dummy)}))

    # 2) FAILED with skip-only reason
    _bad_failed = res_ridge.model_copy(
        update={
            "status": CandidateStatus.FAILED,
            "model_reference": None,
            "validation_metrics": (),
            "evaluated_row_count": None,
            "error": ExecutionError(code="RUN_BUDGET_EXHAUSTED", message="skip"),
            "execution": res_ridge.execution.model_copy(update={"reason": "RUN_BUDGET_EXHAUSTED"}),
        }
    )
    with pytest.raises(ValidationError):
        _revalidate(valid_run.model_copy(update={"results": (_bad_failed, res_dummy)}))

    # 3) SKIPPED with failure-only reason
    _bad_skipped = res_ridge.model_copy(
        update={
            "status": CandidateStatus.SKIPPED,
            "model_reference": None,
            "validation_metrics": (),
            "evaluated_row_count": None,
            "skip_reason": "memory",
            "execution": res_ridge.execution.model_copy(update={"reason": "MEMORY_LIMIT"}),
        }
    )
    with pytest.raises(ValidationError):
        _revalidate(valid_run.model_copy(update={"results": (_bad_skipped, res_dummy)}))

    # 4) OPTIONAL_DEPENDENCY_UNAVAILABLE for non-XGBoost family
    _bad_opt = res_ridge.model_copy(
        update={
            "status": CandidateStatus.SKIPPED,
            "model_reference": None,
            "validation_metrics": (),
            "evaluated_row_count": None,
            "skip_reason": "absent",
            "execution": res_ridge.execution.model_copy(
                update={"reason": "OPTIONAL_DEPENDENCY_UNAVAILABLE"}
            ),
        }
    )
    with pytest.raises(ValidationError):
        _revalidate(valid_run.model_copy(update={"results": (_bad_opt, res_dummy)}))

    # 5) Effective parameter exact type mismatch (int 1 vs float 1.0)
    _bad_ptype = res_ridge.model_copy(
        update={
            "execution": res_ridge.execution.model_copy(
                update={"effective_parameters": {"alpha": 1}}
            )
        }
    )
    with pytest.raises(ValidationError):
        _revalidate(valid_run.model_copy(update={"results": (_bad_ptype, res_dummy)}))

    # 6) unreferenced_artifact belonging to another candidate_id
    from uuid import uuid4

    _bad_unref = res_ridge.model_copy(
        update={
            "status": CandidateStatus.FAILED,
            "model_reference": None,
            "validation_metrics": (),
            "evaluated_row_count": None,
            "error": ExecutionError(code="CANDIDATE_TIMEOUT", message="late"),
            "execution": res_ridge.execution.model_copy(
                update={
                    "reason": "CANDIDATE_TIMEOUT",
                    "unreferenced_artifact": CandidateModelReference(
                        factory_id=valid_run.development_split.context.factory_id,
                        execution_id=valid_run.development_split.context.execution_id,
                        candidate_id=uuid4(),
                        content_sha256="a" * 64,
                        size_bytes=128,
                    ),
                }
            ),
        }
    )
    with pytest.raises(ValidationError):
        _revalidate(valid_run.model_copy(update={"results": (_bad_unref, res_dummy)}))


def test_r04_reuse_identity_stripped_markers_partial_then_complete_and_journal(
    tmp_path, monkeypatch
):
    # 1) Partial runs followed by a complete run for the SAME logical key recover cleanly
    from uuid import uuid4

    from taqamind.core.automl import trainer as trainer_module
    from taqamind.core.automl import training_registry
    from taqamind.core.automl.candidate_preprocessing import current_execution_fingerprint
    from taqamind.core.interfaces.dataset_registry import RegistryConflictError
    from taqamind.core.interfaces.results import ExecutionError
    from taqamind.core.registry._json_store import atomic_write_text

    flow_run = _flow(tmp_path / "partial_then_complete")
    trainer_p, provider_p, storage_p, contract_p, ctx_p, ing_p, mem_p, man_p, auth_p, reg_p = (
        flow_run
    )
    cfg_complete = configuration()
    complete_run = trainer_p.train(
        authorization=auth_p, contract=contract_p, configuration=cfg_complete, policy=_APPROVAL
    )
    assert complete_run.eligible_for_reuse

    # Publish two partial runs with distinct execution_ids against the SAME logical key first
    orig_leak = reg_p._split_registry.get_leakage_validation(
        factory_id=ctx_p.factory_id,
        validation_id=complete_run.provenance.leakage_validation_id,
    )
    for _ in range(2):
        exec_partial = uuid4()
        split_id_part = uuid4()
        leak_id_part = uuid4()
        ctx_part = ctx_p.model_copy(update={"execution_id": exec_partial})
        man_part = man_p.model_copy(update={"split_id": split_id_part, "context": ctx_part})
        reg_p._split_registry.register_split(factory_id=ctx_p.factory_id, manifest=man_part)
        readiness_part = orig_leak.readiness.model_copy(
            update={"result": orig_leak.readiness.result.model_copy(update={"context": ctx_part})}
        )
        leak_part = orig_leak.model_copy(
            update={
                "validation_id": leak_id_part,
                "readiness": readiness_part,
                "manifest": man_part,
            }
        )
        reg_p._split_registry.register_leakage_validation(
            factory_id=ctx_p.factory_id, validation=leak_part
        )
        split_part = complete_run.development_split.model_copy(
            update={"split_id": split_id_part, "context": ctx_part}
        )
        part_results = tuple(
            r.model_copy(
                update={
                    "status": CandidateStatus.FAILED,
                    "model_reference": None,
                    "validation_metrics": (),
                    "evaluated_row_count": None,
                    "error": ExecutionError(code="MEMORY_LIMIT", message="mem"),
                    "execution": r.execution.model_copy(
                        update={"reason": "MEMORY_LIMIT", "termination_requested": True}
                    ),
                }
            )
            for r in complete_run.results
        )
        partial_run = complete_run.model_copy(
            update={
                "training_run_id": uuid4(),
                "development_split": split_part,
                "results": part_results,
                "provenance": complete_run.provenance.model_copy(
                    update={
                        "execution_id": exec_partial,
                        "split_id": split_id_part,
                        "leakage_validation_id": leak_id_part,
                    }
                ),
            }
        )
        assert not partial_run.eligible_for_reuse
        flow_part = (
            trainer_p,
            provider_p,
            storage_p,
            contract_p,
            ctx_part,
            ing_p,
            mem_p,
            man_part,
            auth_p,
            reg_p,
        )
        _, part_key = _publish(flow_part, cfg_complete, partial_run)
        assert reg_p.find_reusable_result(key=part_key) is None

    # Now publish complete run on the exact same logical key -> must succeed and be reusable
    _, complete_key = _publish(flow_run, cfg_complete, complete_run)
    assert reg_p.find_reusable_result(key=complete_key) == complete_run

    # Simulate interrupted pending journal for complete run and verify recovery
    pending_path = reg_p._pending_result_path(
        factory_id=ctx_p.factory_id, operation_id=complete_run.training_run_id
    )
    from taqamind.core.automl.training_registry import _PendingTrainingResultJournal

    journal = _PendingTrainingResultJournal(
        operation_id=complete_run.training_run_id,
        factory_id=ctx_p.factory_id,
        training_run_id=complete_run.training_run_id,
        execution_id=ctx_p.execution_id,
        fingerprint=complete_key.fingerprint,
        reusable=True,
        key=complete_key,
        result=complete_run,
    )
    atomic_write_text(pending_path, journal.model_dump_json(indent=2))
    assert reg_p.find_reusable_result(key=complete_key) == complete_run
    assert not pending_path.exists()

    # 2) Stripped WP06 execution markers with legacy config hash + WP06 impl hash (xgboost=False)
    # must still be rejected even after environment capability flips to xgboost=True!
    monkeypatch.setattr(trainer_module, "xgboost_available", lambda: False)
    monkeypatch.setattr(training_registry, "xgboost_available", lambda: False)
    trainer_no_xgb = ControlledAutoMLTrainer(
        development_data_provider=provider_p, model_storage=storage_p
    )
    run_no_xgb = trainer_no_xgb.train(
        authorization=auth_p, contract=contract_p, configuration=cfg_complete, policy=_APPROVAL
    )
    legacy_cfg_hash = calculate_training_configuration_fingerprint(cfg_complete, _APPROVAL)
    wp06_impl_false = current_execution_fingerprint(None, xgboost=False)
    stripped = run_no_xgb.model_copy(
        update={
            "execution": None,
            "provenance": run_no_xgb.provenance.model_copy(
                update={
                    "execution_policy_version": None,
                    "training_configuration_sha256": legacy_cfg_hash,
                    "implementation_sha256": wp06_impl_false,
                }
            ),
            "results": tuple(r.model_copy(update={"execution": None}) for r in run_no_xgb.results),
        }
    )
    monkeypatch.setattr(training_registry, "xgboost_available", lambda: True)
    stripped_key = TrainingReuseKey(
        factory_id=ctx_p.factory_id,
        domain=ctx_p.domain,
        process=ctx_p.process,
        task_id=ctx_p.task_id,
        dataset_id=ctx_p.dataset_id,
        contract_version=ctx_p.contract_version,
        task_version=ctx_p.task_version,
        target_version=ctx_p.target_version,
        mode=TrainingMode.INITIAL,
        dataset_content_sha256=ing_p.reference.content_sha256,
        contract_sha256=calculate_contract_fingerprint(contract_p),
        split_sha256=calculate_split_fingerprint(man_p, mem_p),
        training_configuration_sha256=legacy_cfg_hash,
        implementation_sha256=wp06_impl_false,
    )
    with pytest.raises(RegistryConflictError, match="missing WP06 execution evidence"):
        reg_p.register_result(factory_id=ctx_p.factory_id, key=stripped_key, result=stripped)


def test_r05_transport_and_completion_strictness_with_temporal_types(tmp_path):
    from datetime import UTC, date, datetime
    from hashlib import sha256
    from uuid import uuid4

    from pydantic import ValidationError

    from taqamind.core.automl._candidate_supervisor import parse_completion_payload
    from taqamind.core.contracts.enums import FeatureAvailability, FeatureOrigin, FeatureRole
    from taqamind.core.contracts.feature import FeatureContract

    # 1) Reject duplicate JSON keys in Completion payload and transport JSONL
    dup_completion = (
        f'{{"version":1,"run":"{uuid4()}","candidate_id":"{uuid4()}",'
        f'"status":"failed","status":"succeeded","bundle_version":1,'
        f'"family":"dummy_regressor","profile":"dummy","preprocessing_version":2,'
        f'"phases":{{}},"native_pools":[]}}'
    ).encode()
    with pytest.raises(ValueError, match="Duplicate JSON object key"):
        parse_completion_payload(dup_completion)

    # Reject negative phase duration in Completion
    neg_phase_completion = (
        f'{{"version":1,"run":"{uuid4()}","candidate_id":"{uuid4()}",'
        f'"status":"failed","bundle_version":1,"family":"dummy_regressor",'
        f'"profile":"dummy","preprocessing_version":2,"phases":{{"fit":-0.5}},"native_pools":[]}}'
    ).encode()
    with pytest.raises(ValidationError):
        parse_completion_payload(neg_phase_completion)

    # 2) Reject non-strict bool header scalars and duplicate predictor definitions in transport
    base_contract = _build_contract()
    mass_feat = base_contract.get_feature(tuple(base_contract.predictor_names)[0])
    p_path = tmp_path / "bad_hdr.jsonl"
    raw_bool_hdr = (
        f'[true,2,"train",true,[["{mass_feat.name}","{mass_feat.data_type.value}"]]]\n[1.0,2.0]\n'
    ).encode()
    p_path.write_bytes(raw_bool_hdr)
    with pytest.raises(ValueError, match="Transport identity mismatch"):
        read_partition(
            p_path,
            (len(raw_bool_hdr), sha256(raw_bool_hdr).hexdigest()),
            base_contract,
            byte_limit=4096,
            partition="train",
            expected_rows=1,
        )

    dup_pred_hdr = (
        f'[1,2,"train",1,[["{mass_feat.name}","{mass_feat.data_type.value}"],'
        f'["{mass_feat.name}","{mass_feat.data_type.value}"]]]\n[1.0,1.0,2.0]\n'
    ).encode()
    p_dup = tmp_path / "dup_pred.jsonl"
    p_dup.write_bytes(dup_pred_hdr)
    with pytest.raises(ValueError, match="Duplicate transport predictor"):
        read_partition(
            p_dup,
            (len(dup_pred_hdr), sha256(dup_pred_hdr).hexdigest()),
            base_contract,
            byte_limit=4096,
            partition="train",
            expected_rows=1,
        )

    # 3) Actual datetime, date, pd.Timestamp, nullable temporal, and big int round-trip
    dt_feat = FeatureContract(
        name="scheduled_ts",
        display_name="Scheduled TS",
        description="Timestamp predictor",
        data_type=DataType.DATETIME,
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        nullable=True,
        missing_policy=MissingValuePolicy.ALLOW,
    )
    d_feat = FeatureContract(
        name="scheduled_day",
        display_name="Scheduled Day",
        description="Date predictor",
        data_type=DataType.DATE,
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        nullable=True,
        missing_policy=MissingValuePolicy.ALLOW,
    )
    temporal_contract = base_contract.model_copy(
        update={"features": (*base_contract.features, dt_feat, d_feat)}
    )
    names = tuple(temporal_contract.predictor_names)
    frame = pd.DataFrame(
        {
            names[0]: [10.0, 20.0, 30.0],
            names[1]: ["a", "b", "c"],
            "scheduled_ts": pd.Series(
                [datetime(2026, 1, 1, 8, 30, tzinfo=UTC), pd.Timestamp("2026-01-02T09:00Z"), None],
                dtype=object,
            ),
            "scheduled_day": pd.Series([date(2026, 1, 1), None, date(2026, 1, 3)], dtype=object),
        }
    )
    snap = _validate_predictors(frame, predictor_schema(temporal_contract))
    t_path = tmp_path / "temporal.jsonl"
    y = np.array([1.0, 2.0, 3.0])
    desc = stage_partition(
        t_path, snap, y, byte_limit=8192, deadline=monotonic() + 2, partition="train"
    )
    actual, actual_y = read_partition(
        t_path, desc, temporal_contract, byte_limit=8192, partition="train", expected_rows=3
    )
    assert len(actual) == 3
    np.testing.assert_array_equal(actual_y, y)
    assert pd.isna(actual.columns["scheduled_ts"].iloc[2])
    assert pd.isna(actual.columns["scheduled_day"].iloc[1])


# ---------------------------------------------------------------------------
# Final Acceptance Gate (FA-01 / FA-02)
# ---------------------------------------------------------------------------


def test_fa01_native_threadpool_control_across_all_supported_families(tmp_path):
    """FA-01: Verify all 8 families enforce 1-thread native pools after lazy estimator imports."""
    from taqamind.core.interfaces.execution_policy import xgboost_available

    flow = _flow(tmp_path)
    trainer, _, _, contract, _, _, _, _, auth, _ = flow
    cfg = TrainingConfiguration(
        candidates=(
            CandidateConfiguration(family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.HISTORICAL_RATE, role=CandidateRole.BASELINE),
            CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER),
            CandidateConfiguration(
                family=ModelFamily.ELASTIC_NET,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="max_iter", value=50),),
            ),
            CandidateConfiguration(
                family=ModelFamily.RANDOM_FOREST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=3),
                    ModelParameter(name="max_depth", value=3),
                ),
            ),
            CandidateConfiguration(
                family=ModelFamily.HIST_GRADIENT_BOOSTING,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="max_iter", value=5),
                    ModelParameter(name="max_depth", value=3),
                ),
            ),
            CandidateConfiguration(
                family=ModelFamily.HURDLE_REGRESSION,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="max_iter", value=10),),
            ),
            CandidateConfiguration(
                family=ModelFamily.XGBOOST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=3),
                    ModelParameter(name="max_depth", value=3),
                ),
            ),
        ),
        budget=TrainingBudget(max_training_seconds=180),
        justification="FA-01 8-family native threadpool verification.",
    )
    parent_pools_before = threadpool_info()
    run = trainer.train(authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL)
    assert threadpool_info() == parent_pools_before

    xgb_present = xgboost_available()
    for entry in run.results:
        cand = cfg.get_candidate(entry.candidate_id)
        if cand.family == ModelFamily.XGBOOST and not xgb_present:
            assert entry.status == CandidateStatus.SKIPPED
            assert entry.execution.reason == "OPTIONAL_DEPENDENCY_UNAVAILABLE"
            continue
        assert entry.status == CandidateStatus.SUCCEEDED, (cand.family, entry.error)
        assert entry.execution.native_pools
        assert all(threads == 1 for _, threads in entry.execution.native_pools)


def test_fa02_post_publication_fault_reconciliation(tmp_path, monkeypatch):
    """FA-02: Post-put cleanup or run-level faults retain published artifact IDs for cleanup."""
    import tempfile
    from datetime import UTC, datetime
    from hashlib import sha256
    from pathlib import Path
    from types import SimpleNamespace
    from uuid import uuid4

    from taqamind.core.automl import _candidate_execution
    from taqamind.core.automl import trainer as trainer_module
    from taqamind.core.automl._candidate_supervisor import Completion, Observation
    from taqamind.core.interfaces.candidates import ValidationMetric
    from taqamind.core.interfaces.training import RegressionMetric
    from taqamind.core.registry.artifact_storage import LocalModelArtifactStorage

    # 1) Trial scratch-directory cleanup fails AFTER authoritative ModelArtifactStorage.put
    cfg = configuration()
    planned = execution_plan(cfg)[0]
    storage = LocalModelArtifactStorage(tmp_path / "models")
    context = SimpleNamespace(
        factory_id=uuid4(), execution_id=uuid4(), created_at=datetime.now(UTC)
    )

    def worker_output(folder, inputs, request, deadline):
        payload = b"bounded test payload"
        (folder / "bundle").write_bytes(payload)
        return Observation(
            pid=1234,
            exit_code=0,
            monitoring_samples=1,
            peak_rss=1024,
            completion=Completion(
                version=1,
                run=request["run"],
                candidate_id=request["candidate_id"],
                status="succeeded",
                bundle_version=1,
                family=ModelFamily.DUMMY_REGRESSOR,
                profile="dummy",
                preprocessing_version=2,
                phases={},
                native_pools=[],
                size=len(payload),
                digest=sha256(payload).hexdigest(),
                validation_rows=3,
                metrics=[ValidationMetric(metric=RegressionMetric.MAE, value=1.0)],
            ),
        )

    class _FailingCleanupDir:
        def __init__(self, *args, **kwargs):
            self._inner = tempfile.TemporaryDirectory(*args, **kwargs)

        def __enter__(self):
            return self._inner.__enter__()

        def __exit__(self, exc_type, exc, tb):
            self._inner.__exit__(exc_type, exc, tb)
            raise PermissionError("simulated post-put scratch cleanup failure")

    monkeypatch.setattr(_candidate_execution, "TemporaryDirectory", _FailingCleanupDir)
    with pytest.raises(PermissionError, match="scratch cleanup failure") as exc_info:
        _candidate_execution.execute_trial(
            planned,
            0,
            workspace=tmp_path,
            request={"run": str(uuid4()), "limit": 1024, "validation_rows": 3, "metrics": ["mae"]},
            context=context,
            execution_deadline=monotonic() + 10,
            run_deadline=monotonic() + 11,
            xgboost=False,
            model_storage=storage,
            supervisor=worker_output,
        )
    notes_text = "\n".join(getattr(exc_info.value, "__notes__", []))
    assert str(context.execution_id) in notes_text
    assert str(planned.requested.candidate_id) in notes_text
    assert "Verify publication ownership for artifact " in notes_text
    # Durable artifact must NOT be unsafely deleted; it remains in storage for reconciliation.
    stored_files = [p for p in Path(tmp_path / "models").rglob("*.bundle")]
    assert len(stored_files) == 1

    # 2) Final CandidateResult return path fails AFTER authoritative ModelArtifactStorage.put
    monkeypatch.undo()
    storage_ret = LocalModelArtifactStorage(tmp_path / "models_return_fault")
    context_ret = SimpleNamespace(
        factory_id=uuid4(), execution_id=uuid4(), created_at=datetime.now(UTC)
    )
    orig_candidate_result = _candidate_execution.CandidateResult
    calls = {"count": 0}

    def _fail_second_candidate_result(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return orig_candidate_result(*args, **kwargs)
        raise RuntimeError("simulated post-put return construction failure")

    # Simulate late put forcing fallback to final CandidateResult(...) construction after put
    clock = [1.0]
    monkeypatch.setattr(_candidate_execution, "monotonic", lambda: clock[0])
    orig_put = storage_ret.put

    def _late_put(**kwargs):
        orig_put(**kwargs)
        clock[0] = 999.0

    monkeypatch.setattr(storage_ret, "put", _late_put)
    monkeypatch.setattr(_candidate_execution, "CandidateResult", _fail_second_candidate_result)
    with pytest.raises(RuntimeError, match="post-put return construction failure") as ret_exc:
        _candidate_execution.execute_trial(
            planned,
            0,
            workspace=tmp_path,
            request={"run": str(uuid4()), "limit": 1024, "validation_rows": 3, "metrics": ["mae"]},
            context=context_ret,
            execution_deadline=10.0,
            run_deadline=11.0,
            xgboost=False,
            model_storage=storage_ret,
            supervisor=worker_output,
        )
    ret_notes = "\n".join(getattr(ret_exc.value, "__notes__", []))
    assert str(context_ret.execution_id) in ret_notes
    assert str(planned.requested.candidate_id) in ret_notes
    assert "Verify publication ownership for artifact " in ret_notes
    assert len([p for p in Path(tmp_path / "models_return_fault").rglob("*.bundle")]) == 1

    # 3) Run-level TrainingRunResult construction fails AFTER candidates published artifacts
    monkeypatch.undo()
    flow = _flow(tmp_path / "run_level_fault")
    trainer, _, model_storage, contract, ctx, _, _, _, auth, _ = flow

    def _fail_run_result(*_args, **_kwargs):
        raise ValueError("simulated run-level validation fault after candidate publication")

    monkeypatch.setattr(trainer_module, "TrainingRunResult", _fail_run_result)
    with pytest.raises(ValueError, match="simulated run-level validation fault") as run_exc:
        trainer.train(authorization=auth, contract=contract, configuration=cfg, policy=_APPROVAL)
    run_notes = "\n".join(getattr(run_exc.value, "__notes__", []))
    assert str(ctx.execution_id) in run_notes
    assert "unpublished artifact IDs" in run_notes

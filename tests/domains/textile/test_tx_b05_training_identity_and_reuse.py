"""TX-B05 Adversarial Regression Suite: Training Identity, Provenance, and Safe Reuse.

Exercises real WP05 registries, ControlledAutoMLTrainer, and TextilePipelineService
across Scenarios A through P using small synthetic Weaving and Knitting datasets.
"""

from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from taqamind.core.contracts import DatasetContract, DatasetPurpose
from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator
from taqamind.core.interfaces import (
    AcceptancePolicy,
    CandidateConfiguration,
    CandidateResult,
    CandidateRole,
    CandidateStatus,
    DataAccessDeniedError,
    ExecutionError,
    FrozenModelSelection,
    ModelFamily,
    ModelScope,
    RecordScope,
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
    SplitConfiguration,
    SplitManifest,
    SplitStrategy,
    StageTiming,
    TrainingConfiguration,
    TrainingIntent,
    TrainingMode,
    calculate_bytes_sha256,
    calculate_contract_fingerprint,
    calculate_split_fingerprint,
    calculate_training_configuration_fingerprint,
)
from taqamind.domains.textile.knitting import (
    KNITTING_PROCESS_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.pipeline import PreparedDatasetResult, TextilePipelineService
from taqamind.domains.textile.weaving import (
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_training_frame,
)


def _fast_training_config(
    *, random_seed: int = 42, ridge_alpha: float = 1.0
) -> TrainingConfiguration:
    """Resource-bounded synthetic TrainingConfiguration for fast deterministic tests."""
    return TrainingConfiguration(
        random_seed=random_seed,
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
                parameters=({"name": "strategy", "value": "median"},),
            ),
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
                parameters=({"name": "alpha", "value": ridge_alpha},),
            ),
        ),
        justification="TX-B05 fast bounded test configuration.",
    )


def _prepare_small_dataset(
    service: TextilePipelineService,
    tmp_path: Path,
    *,
    factory_id: UUID,
    process_id: str,
    seed: int = 42,
    tag: str = "base",
) -> tuple[DatasetContract, PreparedDatasetResult, Path]:
    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        df = generate_synthetic_weaving_training_frame(
            num_orders=14, batches_per_order=3, seed=seed, zero_inflation_prob=0.2
        )
        if tag != "base":
            df = df.copy()
            df["batch_record_id"] = [f"{tag}-{v}" for v in df["batch_record_id"]]
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        df = generate_synthetic_knitting_training_frame(
            num_lots=18, runs_per_lot=3, seed=seed, zero_inflation_prob=0.15
        )
        if tag != "base":
            df = df.copy()
            df["run_id"] = [f"{tag}-{v}" for v in df["run_id"]]
    csv_path = tmp_path / f"{process_id}_{tag}_{seed}.csv"
    df.to_csv(csv_path, index=False)
    prepared = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    return contract, prepared, csv_path


def _split_and_authorize(
    service: TextilePipelineService,
    *,
    factory_id: UUID,
    prepared: PreparedDatasetResult,
    contract: DatasetContract,
    process_id: str,
    split_seed: int = 42,
    train_ratio: float = 0.70,
):
    readiness = service.stores.readiness_checker.assess(
        context=prepared.context,
        artifact=prepared.engineered_artifact,
        contract=contract,
    )
    readiness.require_split_eligibility()
    strategy = (
        SplitStrategy.GROUP if process_id == WEAVING_PROCESS_ID else SplitStrategy.GROUP_TEMPORAL
    )
    split_cfg = SplitConfiguration(
        strategy=strategy,
        train_ratio=train_ratio,
        validation_ratio=0.15,
        test_ratio=round(1.0 - train_ratio - 0.15, 4),
        random_seed=split_seed,
        justification="TX-B05 test split.",
    )
    manifest = service.stores.splitter.split(readiness=readiness, configuration=split_cfg)
    service.stores.split_registry.register_split(factory_id=factory_id, manifest=manifest)
    leakage = service.stores.leakage_validator.validate(readiness=readiness, manifest=manifest)
    leakage.require_training_eligibility()
    service.stores.split_registry.register_leakage_validation(
        factory_id=factory_id, validation=leakage
    )
    auth = service.stores.split_registry.issue_training_authorization(
        factory_id=factory_id, validation_id=leakage.validation_id
    )
    return split_cfg, manifest, auth


# ---------------------------------------------------------------------------
# Scenarios A, B, D: Canonical Key, Authoritative Split, & Trainer Identity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_canonical_reuse_key_authoritative_split_and_trainer_identity(
    tmp_path: Path, process_id: str
) -> None:
    """Scenarios A, B, D: Key uses authoritative Core fingerprints and trainer identity."""
    service = TextilePipelineService(tmp_path / f"store_{process_id}")
    factory_id = uuid4()
    contract, prepared, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=process_id
    )
    cfg = _fast_training_config()
    policy = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="TX-B05 test policy.",
        created_at=prepared.context.created_at,
    )
    _, manifest, auth = _split_and_authorize(
        service,
        factory_id=factory_id,
        prepared=prepared,
        contract=contract,
        process_id=process_id,
    )
    intent = TrainingIntent(
        context=prepared.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="Canonical key verification.",
    )
    service.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent,
        contract=contract,
        policy=policy,
        implementation_sha256=service.stores.trainer.implementation_sha256,
    )
    key = service.build_training_reuse_key(
        intent=intent,
        engineered_artifact=prepared.engineered_artifact,
        contract=contract,
        manifest=manifest,
        training_config=cfg,
        policy=policy,
    )

    rec_scope = RecordScope(
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        dataset_id=contract.dataset_id,
        identity_namespace="production_record",
    )
    membership = service.stores.lineage_registry.get_membership(
        scope=rec_scope, dataset_revision_id=manifest.dataset_revision_id
    )
    assert key.contract_sha256 == calculate_contract_fingerprint(contract)
    assert key.split_sha256 == calculate_split_fingerprint(manifest, membership)
    assert key.training_configuration_sha256 == calculate_training_configuration_fingerprint(
        cfg, policy
    )
    assert key.implementation_sha256 == service.stores.trainer.implementation_sha256
    assert key.dataset_content_sha256 == prepared.engineered_artifact.reference.content_sha256

    run = service.stores.trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=policy
    )
    service.stores.training_registry.register_result(factory_id=factory_id, key=key, result=run)
    found = service.stores.training_registry.find_reusable_result(key=key)
    assert found is not None
    assert found.training_run_id == run.training_run_id


# ---------------------------------------------------------------------------
# Scenarios C, E, O: Legacy Fingerprints Rejected & Failed Registration Safe
# ---------------------------------------------------------------------------


def test_legacy_split_hash_and_wrong_implementation_identity_rejected_without_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenarios C, E, O: Legacy hashes fail closed; failed registration never succeeds."""
    service = TextilePipelineService(tmp_path / "store_reject")
    factory_id = uuid4()
    contract, prepared, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID
    )
    cfg = _fast_training_config()
    policy = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="TX-B05 reject test.",
        created_at=prepared.context.created_at,
    )
    _, manifest, auth = _split_and_authorize(
        service,
        factory_id=factory_id,
        prepared=prepared,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
    )
    intent = TrainingIntent(
        context=prepared.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="Legacy hash rejection.",
    )
    service.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent,
        contract=contract,
        policy=policy,
        implementation_sha256=service.stores.trainer.implementation_sha256,
    )
    good_key = service.build_training_reuse_key(
        intent=intent,
        engineered_artifact=prepared.engineered_artifact,
        contract=contract,
        manifest=manifest,
        training_config=cfg,
        policy=policy,
    )
    run = service.stores.trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=policy
    )

    # Scenario C: Legacy manifest.model_dump_json() hash rejected
    legacy_split_key = good_key.model_copy(
        update={"split_sha256": calculate_bytes_sha256(manifest.model_dump_json().encode("utf-8"))}
    )
    with pytest.raises(RegistryConflictError, match="split_sha256"):
        service.stores.training_registry.register_result(
            factory_id=factory_id, key=legacy_split_key, result=run
        )

    # Scenario E: Incorrect hardcoded implementation_sha256 rejected
    bad_impl_key = good_key.model_copy(
        update={"implementation_sha256": hashlib.sha256(b"taqamind-textile-v1.0.0").hexdigest()}
    )
    with pytest.raises(RegistryConflictError, match="implementation_sha256"):
        service.stores.training_registry.register_result(
            factory_id=factory_id, key=bad_impl_key, result=run
        )

    # Scenario O: Failed registration inside service.train never reports success or activates
    def _fail_register(*args, **kwargs):
        raise RegistryConflictError("Simulated provenance registration failure.")

    monkeypatch.setattr(service.stores.training_registry, "register_result", _fail_register)
    _, prepared_o, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=77, tag="o"
    )
    with pytest.raises(RegistryConflictError, match="Simulated provenance registration failure"):
        service.train(
            factory_id=factory_id,
            process_id=WEAVING_PROCESS_ID,
            prepared=prepared_o,
            contract=contract,
            training_config=cfg,
            policy=policy,
        )
    scope = ModelScope(
        factory_id=factory_id,
        domain="textile",
        process=WEAVING_PROCESS_ID,
        task_id="weaving_waste_regression",
    )
    assert service.stores.model_registry.list_versions(scope=scope) == ()
    assert service.stores.model_registry.get_active(scope=scope) is None


# ---------------------------------------------------------------------------
# Scenarios F & P: Zero-Fit Reuse & No Automatic Activation/Promotion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_identical_authorized_request_reuses_without_fitting_and_never_auto_activates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_id: str
) -> None:
    """Scenarios F & P: Eligible prior result is reused with 0 fit calls and no auto-activation."""
    service = TextilePipelineService(tmp_path / f"store_reuse_{process_id}")
    factory_id = uuid4()
    contract, prep_1, csv_path = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=process_id, seed=42
    )
    cfg_1 = _fast_training_config(random_seed=42)
    policy_1 = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="First run policy.",
        created_at=prep_1.context.created_at,
    )
    split_cfg, manifest_1, auth_1 = _split_and_authorize(
        service,
        factory_id=factory_id,
        prepared=prep_1,
        contract=contract,
        process_id=process_id,
        split_seed=42,
    )
    intent_1 = TrainingIntent(
        context=prep_1.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="Initial training to populate reusable registry entry.",
    )
    service.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent_1,
        contract=contract,
        policy=policy_1,
        implementation_sha256=service.stores.trainer.implementation_sha256,
    )
    key_1 = service.build_training_reuse_key(
        intent=intent_1,
        engineered_artifact=prep_1.engineered_artifact,
        contract=contract,
        manifest=manifest_1,
        training_config=cfg_1,
        policy=policy_1,
    )
    prior_run = service.stores.trainer.train(
        authorization=auth_1, contract=contract, configuration=cfg_1, policy=policy_1
    )
    service.stores.training_registry.register_result(
        factory_id=factory_id, key=key_1, result=prior_run
    )

    # Re-prepare identical CSV (new execution_id & new candidate_id UUIDs) and spy on trainer.train
    prep_2 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    cfg_2 = _fast_training_config(random_seed=42)
    policy_2 = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Second equivalent request.",
        created_at=policy_1.created_at,
    )

    fit_calls = 0
    orig_train = service.stores.trainer.train

    def _spy_train(*args, **kwargs):
        nonlocal fit_calls
        fit_calls += 1
        return orig_train(*args, **kwargs)

    monkeypatch.setattr(service.stores.trainer, "train", _spy_train)

    res = service.train(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep_2,
        contract=contract,
        split_config=split_cfg,
        training_config=cfg_2,
        policy=policy_2,
        activate_if_accepted=True,
    )
    assert res.reused is True
    assert fit_calls == 0
    assert res.training_run.training_run_id == prior_run.training_run_id
    # Scenario P: Reused model must NOT be automatically activated or promoted.
    assert res.activated is False
    scope = ModelScope(
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        task_id=prep_2.context.task_id,
    )
    assert service.stores.model_registry.get_active(scope=scope) is None


# ---------------------------------------------------------------------------
# Scenarios G, H, I, J: Incompatible Config / Dataset / Split / Scope Blocked
# ---------------------------------------------------------------------------


def test_incompatible_config_dataset_split_and_scope_cannot_reuse(tmp_path: Path) -> None:
    """Scenarios G, H, I, J: Changed config, dataset, split, factory, or process cannot reuse."""
    service = TextilePipelineService(tmp_path / "store_incompat")
    factory_a = uuid4()
    factory_b = uuid4()
    contract, prep_a, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_a, process_id=WEAVING_PROCESS_ID, seed=42
    )
    cfg_a = _fast_training_config(random_seed=42, ridge_alpha=1.0)
    policy_a = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Policy A.",
        created_at=prep_a.context.created_at,
    )
    _, manifest_a, auth_a = _split_and_authorize(
        service,
        factory_id=factory_a,
        prepared=prep_a,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        split_seed=42,
    )
    intent_a = TrainingIntent(
        context=prep_a.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="Base run.",
    )
    service.stores.training_registry.register_intent(
        factory_id=factory_a,
        intent=intent_a,
        contract=contract,
        policy=policy_a,
        implementation_sha256=service.stores.trainer.implementation_sha256,
    )
    key_a = service.build_training_reuse_key(
        intent=intent_a,
        engineered_artifact=prep_a.engineered_artifact,
        contract=contract,
        manifest=manifest_a,
        training_config=cfg_a,
        policy=policy_a,
    )
    run_a = service.stores.trainer.train(
        authorization=auth_a, contract=contract, configuration=cfg_a, policy=policy_a
    )
    service.stores.training_registry.register_result(factory_id=factory_a, key=key_a, result=run_a)

    # Scenario G: Changed training configuration (ridge alpha / seed / policy)
    cfg_diff = _fast_training_config(random_seed=42, ridge_alpha=5.0)
    key_g = service.build_training_reuse_key(
        intent=intent_a,
        engineered_artifact=prep_a.engineered_artifact,
        contract=contract,
        manifest=manifest_a,
        training_config=cfg_diff,
        policy=policy_a,
    )
    assert key_g.training_configuration_sha256 != key_a.training_configuration_sha256
    assert service.stores.training_registry.find_reusable_result(key=key_g) is None

    # Scenario H: Changed engineered dataset content
    _, prep_h, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_a, process_id=WEAVING_PROCESS_ID, seed=99, tag="h"
    )
    _, manifest_h, _ = _split_and_authorize(
        service,
        factory_id=factory_a,
        prepared=prep_h,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
        split_seed=42,
    )
    intent_h = TrainingIntent(
        context=prep_h.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="Changed dataset.",
    )
    key_h = service.build_training_reuse_key(
        intent=intent_h,
        engineered_artifact=prep_h.engineered_artifact,
        contract=contract,
        manifest=manifest_h,
        training_config=cfg_a,
        policy=policy_a,
    )
    assert key_h.dataset_content_sha256 != key_a.dataset_content_sha256
    assert service.stores.training_registry.find_reusable_result(key=key_h) is None

    # Scenario I: Changed split assignment (different split_seed)
    readiness_a = service.stores.readiness_checker.assess(
        context=prep_a.context,
        artifact=prep_a.engineered_artifact,
        contract=contract,
    )
    manifest_i = service.stores.splitter.split(
        readiness=readiness_a,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.GROUP,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=101,
            justification="TX-B05 alt split.",
        ),
    )
    key_i = service.build_training_reuse_key(
        intent=intent_a,
        engineered_artifact=prep_a.engineered_artifact,
        contract=contract,
        manifest=manifest_i,
        training_config=cfg_a,
        policy=policy_a,
    )
    assert key_i.split_sha256 != key_a.split_sha256
    assert service.stores.training_registry.find_reusable_result(key=key_i) is None

    # Scenario J: Cross-factory and cross-process reuse blocked
    key_factory_b = key_a.model_copy(update={"factory_id": factory_b})
    assert service.stores.training_registry.find_reusable_result(key=key_factory_b) is None
    key_other_proc = key_a.model_copy(
        update={
            "process": KNITTING_PROCESS_ID,
            "task_id": "knitting_waste_regression",
            "dataset_id": "knitting_waste_runs",
        }
    )
    assert service.stores.training_registry.find_reusable_result(key=key_other_proc) is None


# ---------------------------------------------------------------------------
# Scenarios K, L, M, N: Corrupt Provenance, Ineligible Runs, & Retraining Mode
# ---------------------------------------------------------------------------


def test_corrupt_provenance_ineligible_runs_and_retraining_mode(tmp_path: Path) -> None:
    """Scenarios K, L, M, N: Fail closed on corrupt provenance; block ineligible & mode mix."""
    service = TextilePipelineService(tmp_path / "store_klmn")
    factory_id = uuid4()
    contract, prep, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=42
    )
    cfg = _fast_training_config()
    policy = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="KLMN policy.",
        created_at=prep.context.created_at,
    )
    _, manifest, auth = _split_and_authorize(
        service,
        factory_id=factory_id,
        prepared=prep,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
    )
    intent = TrainingIntent(
        context=prep.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="KLMN base.",
    )
    service.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent,
        contract=contract,
        policy=policy,
        implementation_sha256=service.stores.trainer.implementation_sha256,
    )

    # Scenario K (part 1): Missing authoritative membership fails closed
    bad_manifest: SplitManifest = manifest.model_copy(update={"dataset_revision_id": uuid4()})
    with pytest.raises(RegistryNotFoundError):
        service.build_training_reuse_key(
            intent=intent,
            engineered_artifact=prep.engineered_artifact,
            contract=contract,
            manifest=bad_manifest,
            training_config=cfg,
            policy=policy,
        )

    key = service.build_training_reuse_key(
        intent=intent,
        engineered_artifact=prep.engineered_artifact,
        contract=contract,
        manifest=manifest,
        training_config=cfg,
        policy=policy,
    )
    run = service.stores.trainer.train(
        authorization=auth, contract=contract, configuration=cfg, policy=policy
    )

    # Scenario L: All-failed (ineligible) training result cannot be reused
    base_timing = run.results[0].timing
    failed_candidates = tuple(
        CandidateResult(
            candidate_id=c.candidate_id,
            status=CandidateStatus.FAILED,
            timing=StageTiming(
                started_at=base_timing.started_at, finished_at=base_timing.finished_at
            ),
            error=ExecutionError(code="FIT_FAILED", message="Simulated fit failure."),
        )
        for c in cfg.candidates
    )
    failed_run = run.model_copy(update={"training_run_id": uuid4(), "results": failed_candidates})
    service.stores.training_registry.register_result(
        factory_id=factory_id, key=key, result=failed_run
    )
    assert service.stores.training_registry.find_reusable_result(key=key) is None

    # Scenario M: Explicit RETRAINING mode & previous_model_version_id distinct from INITIAL
    retrain_intent = TrainingIntent(
        context=prep.context,
        mode=TrainingMode.RETRAINING,
        requested_by="tx_b05_test",
        reason="Explicit retraining request.",
        previous_model_version_id=uuid4(),
    )
    retrain_key = service.build_training_reuse_key(
        intent=retrain_intent,
        engineered_artifact=prep.engineered_artifact,
        contract=contract,
        manifest=manifest,
        training_config=cfg,
        policy=policy,
    )
    assert retrain_key.mode == TrainingMode.RETRAINING
    assert retrain_key.previous_model_version_id == retrain_intent.previous_model_version_id
    assert retrain_key.fingerprint != key.fingerprint

    # Scenario N: Historical incompatible preprocessing_version cannot be reused
    service_n = TextilePipelineService(tmp_path / "store_hist")
    _, prep_n, _ = _prepare_small_dataset(
        service_n, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=42, tag="n"
    )
    _, manifest_n, auth_n = _split_and_authorize(
        service_n,
        factory_id=factory_id,
        prepared=prep_n,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
    )
    intent_n = TrainingIntent(
        context=prep_n.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05_test",
        reason="Historical preprocessing compatibility.",
    )
    service_n.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent_n,
        contract=contract,
        policy=policy,
        implementation_sha256=service_n.stores.trainer.implementation_sha256,
    )
    key_n = service_n.build_training_reuse_key(
        intent=intent_n,
        engineered_artifact=prep_n.engineered_artifact,
        contract=contract,
        manifest=manifest_n,
        training_config=cfg,
        policy=policy,
    )
    run_n = service_n.stores.trainer.train(
        authorization=auth_n, contract=contract, configuration=cfg, policy=policy
    )
    old_prov = run_n.provenance.model_copy(update={"preprocessing_version": 1})
    hist_run = run_n.model_copy(update={"provenance": old_prov})
    service_n.stores.training_registry.register_result(
        factory_id=factory_id, key=key_n, result=hist_run
    )
    assert service_n.stores.training_registry.find_reusable_result(key=key_n) is None

    # Scenario K (part 2): Corrupt reuse pointer fails closed with RegistryConsistencyError
    reuse_file = (
        service_n.stores.root
        / "training_registry"
        / str(factory_id)
        / "reuse"
        / f"{key_n.fingerprint}.json"
    )
    assert reuse_file.is_file()
    reuse_file.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(RegistryConsistencyError):
        service_n.stores.training_registry.find_reusable_result(key=key_n)


# ---------------------------------------------------------------------------
# TX-B05-H: Completed Workflow Idempotency, Governance, Retraining & Partial States
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_completed_workflow_retry_idempotent_with_and_without_active_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_id: str
) -> None:
    """TX-B05-R01..R04: Completed workflow retry does 0 fits, 0 evals, 0 dup models."""
    for activate_initial in (False, True):
        service = TextilePipelineService(
            tmp_path / f"store_idem_{process_id}_{int(activate_initial)}"
        )
        factory_id = uuid4()
        contract, prep1, csv_path = _prepare_small_dataset(
            service,
            tmp_path,
            factory_id=factory_id,
            process_id=process_id,
            seed=42,
            tag=f"idem{int(activate_initial)}",
        )
        strategy = (
            SplitStrategy.GROUP
            if process_id == WEAVING_PROCESS_ID
            else SplitStrategy.GROUP_TEMPORAL
        )
        split_cfg = SplitConfiguration(
            strategy=strategy,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=42,
            justification="TX-B05-H idempotency split.",
        )
        policy1 = AcceptancePolicy(
            minimum_improvement_pct=0.5,
            justification="Initial policy.",
            created_at=prep1.context.created_at,
        )
        res1 = service.train(
            factory_id=factory_id,
            process_id=process_id,
            prepared=prep1,
            contract=contract,
            split_config=split_cfg,
            training_config=_fast_training_config(random_seed=42),
            policy=policy1,
            activate_if_accepted=activate_initial,
        )
        assert res1.reused is False
        assert res1.reuse_mode == "fresh"
        assert res1.authorization is not None
        assert res1.model_version is not None

        scope = ModelScope(
            factory_id=factory_id,
            domain="textile",
            process=process_id,
            task_id=prep1.context.task_id,
        )
        versions_before = service.stores.model_registry.list_versions(scope=scope)
        active_before = service.stores.model_registry.get_active(scope=scope)
        eval_dir = service.stores.root / "evaluation_registry" / str(factory_id) / "evaluations"
        exp_dir = service.stores.root / "evaluation_registry" / str(factory_id) / "exposed"
        evals_before = len(list(eval_dir.glob("*.json"))) if eval_dir.is_dir() else 0
        exps_before = len(list(exp_dir.glob("*.json"))) if exp_dir.is_dir() else 0

        # Submit an identical authorized request on newly ingested identical CSV
        prep2 = service.ingest_and_prepare(
            factory_id=factory_id,
            process_id=process_id,
            csv_path=csv_path,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )
        fit_calls = 0
        eval_calls = 0
        test_open_calls = 0

        def _spy_train(*args, **kwargs):
            nonlocal fit_calls
            fit_calls += 1
            raise AssertionError("Trainer must not be called on completed-workflow retry.")

        def _spy_eval(*args, **kwargs):
            nonlocal eval_calls
            eval_calls += 1
            raise AssertionError("Evaluator must not be called on completed-workflow retry.")

        def _spy_open(*args, **kwargs):
            nonlocal test_open_calls
            test_open_calls += 1
            raise AssertionError("Protected test must not be opened on completed-workflow retry.")

        with monkeypatch.context() as mp:
            mp.setattr(service.stores.trainer, "train", _spy_train)
            mp.setattr(ProtectedFinalEvaluator, "evaluate", _spy_eval)
            mp.setattr(service.stores.test_provider, "open_test", _spy_open)

            res2 = service.train(
                factory_id=factory_id,
                process_id=process_id,
                prepared=prep2,
                contract=contract,
                split_config=split_cfg,
                training_config=_fast_training_config(random_seed=42),
                policy=policy1,
                activate_if_accepted=True,
            )

        assert res2.reused is True
        assert res2.reuse_mode == "completed_workflow"
        assert res2.authorization is None
        assert res2.activated is False
        assert fit_calls == 0 and eval_calls == 0 and test_open_calls == 0

        # Historical provenance matches original completed run; request provenance is distinct
        assert res2.training_run.training_run_id == res1.training_run.training_run_id
        assert res2.selection.selection_id == res1.selection.selection_id
        assert res2.evaluation.evaluation_id == res1.evaluation.evaluation_id
        assert res2.split_manifest.split_id == res1.split_manifest.split_id
        assert res2.model_version is not None
        assert res2.model_version.model_version_id == res1.model_version.model_version_id
        assert res2.request_dataset_revision_id == prep2.engineered_artifact.metadata.revision_id
        assert res2.request_dataset_revision_id != res1.split_manifest.dataset_revision_id
        assert res2.request_execution_id == prep2.context.execution_id
        assert res2.request_execution_id != res1.training_run.development_split.context.execution_id

        # Zero duplicate model versions, zero new evaluations/exposures, active model unchanged
        assert len(service.stores.model_registry.list_versions(scope=scope)) == len(versions_before)
        assert service.stores.model_registry.get_active(scope=scope) == active_before
        assert len(list(eval_dir.glob("*.json"))) == evals_before
        assert len(list(exp_dir.glob("*.json"))) == exps_before


def test_acceptance_policy_timestamp_governance_on_reuse(tmp_path: Path) -> None:
    """TX-B05-R05: Original frozen policy preserved; post-training policy not backdated."""
    service = TextilePipelineService(tmp_path / "store_pol")
    factory_id = uuid4()
    contract, prep1, csv_path = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=42
    )
    split_cfg = SplitConfiguration(
        strategy=SplitStrategy.GROUP,
        train_ratio=0.70,
        validation_ratio=0.15,
        test_ratio=0.15,
        random_seed=42,
        justification="Policy governance split.",
    )
    policy1 = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Original policy.",
        created_at=prep1.context.created_at,
    )
    res1 = service.train(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep1,
        contract=contract,
        split_config=split_cfg,
        training_config=_fast_training_config(random_seed=42),
        policy=policy1,
        activate_if_accepted=False,
    )

    # 1. Semantically equivalent newly created policy with later timestamp recovers original policy
    prep2 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    newer_equiv_policy = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Semantically equivalent retry policy.",
        created_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    res2 = service.train(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep2,
        contract=contract,
        split_config=split_cfg,
        training_config=_fast_training_config(random_seed=42),
        policy=newer_equiv_policy,
        activate_if_accepted=False,
    )
    assert res2.reused is True
    assert res2.reuse_mode == "completed_workflow"
    assert res2.selection.policy.policy_id == policy1.policy_id
    assert res2.selection.policy.created_at == policy1.created_at

    # 2. Changed acceptance criteria cannot reuse
    changed_policy = AcceptancePolicy(
        minimum_improvement_pct=15.0,
        justification="Stricter acceptance criteria.",
        created_at=policy1.created_at,
    )
    intent2 = TrainingIntent(
        context=prep2.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05h_test",
        reason="Changed policy check.",
    )
    key_changed = service.build_training_reuse_key(
        intent=intent2,
        engineered_artifact=prep2.engineered_artifact,
        contract=contract,
        manifest=res1.split_manifest,
        training_config=_fast_training_config(random_seed=42),
        policy=changed_policy,
    )
    assert service.stores.training_registry.find_reusable_result(key=key_changed) is None

    # 3. Training-only reuse with post-training policy fails closed (never backdated)
    svc_to = TextilePipelineService(tmp_path / "store_pol_train_only")
    _, prep_a, csv_a = _prepare_small_dataset(
        svc_to, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=42, tag="to"
    )
    _, manifest_a, auth_a = _split_and_authorize(
        svc_to,
        factory_id=factory_id,
        prepared=prep_a,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
    )
    pol_a = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Train-only policy.",
        created_at=prep_a.context.created_at,
    )
    intent_a = TrainingIntent(
        context=prep_a.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05h_test",
        reason="Train-only run.",
    )
    svc_to.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent_a,
        contract=contract,
        policy=pol_a,
        implementation_sha256=svc_to.stores.trainer.implementation_sha256,
    )
    key_a = svc_to.build_training_reuse_key(
        intent=intent_a,
        engineered_artifact=prep_a.engineered_artifact,
        contract=contract,
        manifest=manifest_a,
        training_config=_fast_training_config(random_seed=42),
        policy=pol_a,
    )
    run_a = svc_to.stores.trainer.train(
        authorization=auth_a,
        contract=contract,
        configuration=_fast_training_config(random_seed=42),
        policy=pol_a,
    )
    svc_to.stores.training_registry.register_result(factory_id=factory_id, key=key_a, result=run_a)

    prep_b = svc_to.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_a,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    post_training_policy = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Created after original training started.",
        created_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    with pytest.raises(ValidationError, match="Acceptance policy must be defined before training"):
        svc_to.train(
            factory_id=factory_id,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_b,
            contract=contract,
            split_config=split_cfg,
            training_config=_fast_training_config(random_seed=42),
            policy=post_training_policy,
            activate_if_accepted=False,
        )


def test_explicit_retraining_authorization_guards_and_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TX-B05-R06: Valid retraining + retry reuse; invalid previous_model_version_id rejected."""
    service = TextilePipelineService(tmp_path / "store_retrain")
    factory_a = uuid4()
    factory_b = uuid4()
    contract_w, prep_init, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_a, process_id=WEAVING_PROCESS_ID, seed=42
    )
    split_cfg = SplitConfiguration(
        strategy=SplitStrategy.GROUP,
        train_ratio=0.70,
        validation_ratio=0.15,
        test_ratio=0.15,
        random_seed=42,
        justification="Retraining split.",
    )
    pol = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Retraining policy.",
        created_at=prep_init.context.created_at,
    )
    init_res = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_init,
        contract=contract_w,
        split_config=split_cfg,
        training_config=_fast_training_config(random_seed=42),
        policy=pol,
        activate_if_accepted=False,
    )
    assert init_res.model_version is not None
    prev_id = init_res.model_version.model_version_id

    # Register a valid Knitting model in same factory to test cross-process rejection
    contract_k, prep_k, _ = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_a, process_id=KNITTING_PROCESS_ID, seed=42
    )
    k_res = service.train(
        factory_id=factory_a,
        process_id=KNITTING_PROCESS_ID,
        prepared=prep_k,
        contract=contract_k,
        training_config=_fast_training_config(random_seed=42),
        policy=AcceptancePolicy(
            minimum_improvement_pct=0.5,
            justification="Knitting initial.",
            created_at=prep_k.context.created_at,
        ),
        activate_if_accepted=False,
    )
    assert k_res.model_version is not None
    knitting_model_id = k_res.model_version.model_version_id

    # Prepare fresh Weaving dataset for explicit retraining (same distribution, distinct keys)
    _, prep_ret, csv_ret = _prepare_small_dataset(
        service,
        tmp_path,
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        seed=42,
        tag="ret1",
    )

    # Invalid previous_model_version_id cases fail closed BEFORE fitting
    with pytest.raises(ValueError, match="previous_model_version_id"):
        service.train(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_ret,
            contract=contract_w,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=None,
            activate_if_accepted=False,
        )
    for bad_prev_id, target_factory, expected_exc in (
        (uuid4(), factory_a, RegistryNotFoundError),  # unknown
        (knitting_model_id, factory_a, RegistryNotFoundError),  # cross-process
        (prev_id, factory_b, ValueError),  # cross-factory rejected upfront (TX-B05-F02)
    ):
        with pytest.raises(expected_exc):
            service.train(
                factory_id=target_factory,
                process_id=WEAVING_PROCESS_ID,
                prepared=prep_ret,
                contract=contract_w,
                mode=TrainingMode.RETRAINING,
                previous_model_version_id=bad_prev_id,
                activate_if_accepted=False,
            )

    # Valid explicit RETRAINING (activate_if_accepted=False avoids TXF-004 promotion scope)
    pol_ret = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Authorized retraining.",
        created_at=prep_ret.context.created_at,
    )
    ret_res = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_ret,
        contract=contract_w,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=prev_id,
        split_config=split_cfg,
        training_config=_fast_training_config(random_seed=42),
        policy=pol_ret,
        activate_if_accepted=False,
    )
    assert ret_res.reused is False
    assert ret_res.model_version is not None
    assert ret_res.model_version.previous_model_version_id == prev_id

    # Identical retraining retry reuses completed retraining workflow with 0 fits
    prep_ret2 = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_ret,
        purpose=DatasetPurpose.TRAINING,
        contract=contract_w,
    )
    fit_calls = 0

    def _no_fit(*args, **kwargs):
        nonlocal fit_calls
        fit_calls += 1
        raise AssertionError("Retraining retry must not refit.")

    monkeypatch.setattr(service.stores.trainer, "train", _no_fit)
    ret_retry = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_ret2,
        contract=contract_w,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=prev_id,
        split_config=split_cfg,
        training_config=_fast_training_config(random_seed=42),
        policy=pol_ret,
        activate_if_accepted=False,
    )
    assert ret_retry.reused is True
    assert ret_retry.reuse_mode == "completed_workflow"
    assert fit_calls == 0
    assert ret_retry.model_version is not None
    assert ret_retry.model_version.model_version_id == ret_res.model_version.model_version_id


def test_partial_completion_and_concurrent_reuse_miss_behavior(tmp_path: Path) -> None:
    """TX-B05-R07: Exposed partial state fails closed; concurrent miss is documented."""
    # 1. Partial State C: Evaluation exposed test partition, but ModelVersion was not registered
    service = TextilePipelineService(tmp_path / "store_partial")
    factory_id = uuid4()
    contract, prep1, csv_path = _prepare_small_dataset(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=42
    )
    split_cfg, manifest1, auth1 = _split_and_authorize(
        service,
        factory_id=factory_id,
        prepared=prep1,
        contract=contract,
        process_id=WEAVING_PROCESS_ID,
    )
    pol = AcceptancePolicy(
        minimum_improvement_pct=0.5,
        justification="Partial test.",
        created_at=prep1.context.created_at,
    )
    intent1 = TrainingIntent(
        context=prep1.context,
        mode=TrainingMode.INITIAL,
        requested_by="tx_b05h_test",
        reason="Partial evaluation without model registration.",
    )
    service.stores.training_registry.register_intent(
        factory_id=factory_id,
        intent=intent1,
        contract=contract,
        policy=pol,
        implementation_sha256=service.stores.trainer.implementation_sha256,
    )
    key1 = service.build_training_reuse_key(
        intent=intent1,
        engineered_artifact=prep1.engineered_artifact,
        contract=contract,
        manifest=manifest1,
        training_config=_fast_training_config(random_seed=42),
        policy=pol,
    )
    run1 = service.stores.trainer.train(
        authorization=auth1,
        contract=contract,
        configuration=_fast_training_config(random_seed=42),
        policy=pol,
    )
    service.stores.training_registry.register_result(factory_id=factory_id, key=key1, result=run1)
    sel1 = FrozenModelSelection.from_training_run(training_run=run1, policy=pol)
    service.stores.core.create_evaluator(contract).evaluate(selection=sel1, manifest=manifest1)

    # Without ModelRegistryEntry holding evaluation_id, retry fails closed (DataAccessDeniedError)
    prep2 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    with pytest.raises(DataAccessDeniedError):
        service.train(
            factory_id=factory_id,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep2,
            contract=contract,
            split_config=split_cfg,
            training_config=_fast_training_config(random_seed=42),
            policy=pol,
            activate_if_accepted=False,
        )

    # 2. Concurrent lookup before registration: both threads observe miss (no Core single-flight)
    svc_c = TextilePipelineService(tmp_path / "store_conc")
    _, prep_c1, csv_c = _prepare_small_dataset(
        svc_c, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID, seed=42, tag="c"
    )
    prep_c2 = svc_c.ingest_and_prepare(
        factory_id=factory_id,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_c,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    barrier = threading.Barrier(2)
    misses: list[bool] = []
    lock = threading.Lock()

    def _lookup_worker(prep: PreparedDatasetResult) -> None:
        r = svc_c.stores.readiness_checker.assess(
            context=prep.context, artifact=prep.engineered_artifact, contract=contract
        )
        m = svc_c.stores.splitter.split(readiness=r, configuration=split_cfg)
        i = TrainingIntent(
            context=prep.context,
            mode=TrainingMode.INITIAL,
            requested_by="conc_test",
            reason="Concurrent lookup.",
        )
        k = svc_c.build_training_reuse_key(
            intent=i,
            engineered_artifact=prep.engineered_artifact,
            contract=contract,
            manifest=m,
            training_config=_fast_training_config(random_seed=42),
            policy=pol,
        )
        barrier.wait(timeout=5)
        found = svc_c.stores.training_registry.find_reusable_result(key=k)
        with lock:
            misses.append(found is None)

    t1 = threading.Thread(target=_lookup_worker, args=(prep_c1,))
    t2 = threading.Thread(target=_lookup_worker, args=(prep_c2,))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert misses == [True, True]

"""TX-B08: Honest challenger-vs-active model promotion governance regression suite."""

from __future__ import annotations

import functools
import json
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

from taqamind.core.automl import LocalProtectedTestDataProvider
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactIntegrityError,
    EvaluationDecision,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    PredictionStatus,
    PromotionComparison,
    RegistryNotFoundError,
    RegressionMetric,
    TrainingMode,
)
from taqamind.domains.textile.config import build_default_training_configuration
from taqamind.domains.textile.knitting import (
    KNITTING_PROCESS_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
    generate_synthetic_knitting_prediction_frame,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.pipeline import TextilePipelineService
from taqamind.domains.textile.weaving import (
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
)


def _read_transitions(store_dir: Path, scope: ModelScope) -> list[dict]:
    audit_path = (
        store_dir
        / "model_registry"
        / str(scope.factory_id)
        / scope.domain
        / scope.process
        / scope.task_id
        / "transitions.jsonl"
    )
    if not audit_path.is_file():
        return []
    return [
        json.loads(line)
        for line in audit_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _make_dataset(
    tmp_path: Path,
    *,
    process_id: str,
    seed: int,
    prefix: str,
):
    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        df = generate_synthetic_weaving_training_frame(
            num_orders=28, batches_per_order=3, seed=seed, zero_inflation_prob=0.25
        )
        df["batch_record_id"] = [f"{prefix}-WB-{i:04d}" for i in range(len(df))]
        df["order_id"] = [f"{prefix}-ORD-{i // 3:04d}" for i in range(len(df))]
        pred_df = generate_synthetic_weaving_prediction_frame(
            num_batches=5, seed=seed + 100, start_index=seed * 100
        )
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        df = generate_synthetic_knitting_training_frame(
            num_lots=36, runs_per_lot=3, seed=seed, zero_inflation_prob=0.15
        )
        df["run_id"] = [f"{prefix}-KN-{i:04d}" for i in range(len(df))]
        df["order_lot_id"] = [f"{prefix}-LOT-{i // 3:04d}" for i in range(len(df))]
        pred_df = generate_synthetic_knitting_prediction_frame(
            num_runs=5, seed=seed + 100, start_index=seed * 100
        )
    train_csv = tmp_path / f"{process_id}_{prefix}_train.csv"
    pred_csv = tmp_path / f"{process_id}_{prefix}_pred.csv"
    df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)
    return contract, train_csv, pred_csv


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_initial_activation_blocked_promotion_and_active_model_continuity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_id: str
) -> None:
    """TX-B08 A, C, D, K, L, M, N, O, P & Section 15: Honest fail-closed promotion + continuity."""
    store_dir = tmp_path / f"store_{process_id}"
    service = TextilePipelineService(store_dir)
    factory_id = uuid4()

    # 1. Train and legitimately activate first model V1 (Scenario A).
    contract, csv_v1, pred_csv = _make_dataset(
        tmp_path, process_id=process_id, seed=42, prefix="V1"
    )
    policy_v1 = AcceptancePolicy(minimum_improvement_pct=0.5, justification="V1 initial.")
    prep_v1 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv_v1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    res_v1 = service.train(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep_v1,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy_v1,
        activate_if_accepted=True,
    )
    assert res_v1.evaluation.decision == EvaluationDecision.ACCEPTED
    assert res_v1.activated is True
    assert res_v1.promotion_status == "initially_activated"
    assert res_v1.model_version is not None
    v1_id = res_v1.model_version.model_version_id
    v1_sha = res_v1.model_version.artifact.content_sha256

    scope = ModelScope(
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        task_id=prep_v1.context.task_id,
    )
    active_before = service.stores.model_registry.get_active(scope=scope)
    assert active_before is not None
    assert active_before.version.model_version_id == v1_id
    transitions_before = _read_transitions(store_dir, scope)
    assert [t["action"] for t in transitions_before] == ["first_activation"]

    # 2. Perform valid prediction using V1 before challenger training.
    pred_before = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=pred_csv, contract=contract
    )
    assert pred_before.model.model_version_id == v1_id
    assert all(p.status == PredictionStatus.SUCCEEDED for p in pred_before.predictions)

    # 3. Train accepted challenger V2 on authorized new dataset with activate_if_accepted=True
    # (Scenarios C, D, L, P). Count protected evaluations & test opens to ensure zero extra reads.
    eval_calls = 0
    test_open_calls = 0
    orig_eval = ProtectedFinalEvaluator.evaluate
    orig_open_test = LocalProtectedTestDataProvider.open_test

    @functools.wraps(orig_eval)
    def _spy_eval(self, *args, **kwargs):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(self, *args, **kwargs)

    @functools.wraps(orig_open_test)
    def _spy_open_test(self, *args, **kwargs):
        nonlocal test_open_calls
        test_open_calls += 1
        return orig_open_test(self, *args, **kwargs)

    _, csv_v2, _ = _make_dataset(tmp_path, process_id=process_id, seed=77, prefix="V2")
    policy_v2 = AcceptancePolicy(minimum_improvement_pct=0.5, justification="V2 challenger.")
    prep_v2 = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=csv_v2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    with monkeypatch.context() as mp:
        mp.setattr(ProtectedFinalEvaluator, "evaluate", _spy_eval)
        mp.setattr(LocalProtectedTestDataProvider, "open_test", _spy_open_test)
        res_v2 = service.train(
            factory_id=factory_id,
            process_id=process_id,
            prepared=prep_v2,
            contract=contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=v1_id,
            training_config=build_default_training_configuration(include_heavy=False),
            policy=policy_v2,
            activate_if_accepted=True,
        )

    # Challenger V2 passed protected evaluation vs baseline, is registered as VALIDATED,
    # but promotion MUST be blocked fail-closed (no baseline-as-active substitution!).
    assert res_v2.evaluation.decision == EvaluationDecision.ACCEPTED
    assert res_v2.activated is False
    assert res_v2.promotion_status == "blocked_no_comparable_evidence"
    assert res_v2.promotion_reason is not None and "CIR-TEXTILE-004" in res_v2.promotion_reason
    assert res_v2.model_version is not None
    v2_entry = service.stores.model_registry.get(
        scope=scope, model_version_id=res_v2.model_version.model_version_id
    )
    assert v2_entry.status == ModelStatus.VALIDATED
    assert eval_calls == 1
    assert test_open_calls == 1

    # 4. Active model V1 identity, artifact SHA-256, and transition history unchanged (N, O).
    active_after = service.stores.model_registry.get_active(scope=scope)
    assert active_after is not None
    assert active_after.version.model_version_id == v1_id
    assert active_after.version.artifact.content_sha256 == v1_sha
    assert len(service.stores.model_registry.list_versions(scope=scope)) == 2
    transitions_after = _read_transitions(store_dir, scope)
    assert transitions_after == transitions_before

    # 5. Completed-workflow retry of V2 performs 0 fits, 0 evals, 0 transitions (Scenario K).
    res_v2_retry = service.train(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep_v2,
        contract=contract,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=v1_id,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy_v2,
        activate_if_accepted=True,
    )
    assert res_v2_retry.reused is True
    assert res_v2_retry.reuse_mode == "completed_workflow"
    assert res_v2_retry.activated is False
    assert res_v2_retry.promotion_status == "completed_workflow_reuse"
    assert _read_transitions(store_dir, scope) == transitions_before

    # 6. Original active model V1 remains loadable & produces identical numerical predictions (M).
    pred_after = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=pred_csv, contract=contract
    )
    assert pred_after.model.model_version_id == v1_id
    assert np.allclose(
        [p.predicted_value for p in pred_after.predictions],
        [p.predicted_value for p in pred_before.predictions],
        rtol=1e-12,
        atol=1e-12,
    )


def test_rejected_and_not_requested_activation_states(tmp_path: Path) -> None:
    """TX-B08 B, J: Rejected candidate & activate_if_accepted=False leave scope inactive."""
    store_dir = tmp_path / "store_states"
    service = TextilePipelineService(store_dir)
    factory_a = uuid4()
    factory_b = uuid4()
    contract, csv_a, _ = _make_dataset(
        tmp_path, process_id=WEAVING_PROCESS_ID, seed=42, prefix="REJ"
    )

    # Scenario B: Rejected first model cannot be activated.
    strict_policy = AcceptancePolicy(minimum_improvement_pct=99.9, justification="Force rejection.")
    prep_a = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_a,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    res_rej = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_a,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=strict_policy,
        activate_if_accepted=True,
    )
    assert res_rej.evaluation.decision == EvaluationDecision.REJECTED
    assert res_rej.activated is False
    assert res_rej.promotion_status == "candidate_rejected"
    scope_a = ModelScope(
        factory_id=factory_a,
        domain="textile",
        process=WEAVING_PROCESS_ID,
        task_id=prep_a.context.task_id,
    )
    assert service.stores.model_registry.get_active(scope=scope_a) is None
    assert _read_transitions(store_dir, scope_a) == []

    # Scenario J: Accepted candidate with activate_if_accepted=False performs no activation.
    ok_policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="No auto-activate.")
    prep_b = service.ingest_and_prepare(
        factory_id=factory_b,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_a,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    res_no_act = service.train(
        factory_id=factory_b,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_b,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=ok_policy,
        activate_if_accepted=False,
    )
    assert res_no_act.evaluation.decision == EvaluationDecision.ACCEPTED
    assert res_no_act.activated is False
    assert res_no_act.promotion_status == "not_requested"
    scope_b = ModelScope(
        factory_id=factory_b,
        domain="textile",
        process=WEAVING_PROCESS_ID,
        task_id=prep_b.context.task_id,
    )
    assert service.stores.model_registry.get_active(scope=scope_b) is None
    assert _read_transitions(store_dir, scope_b) == []


def test_core_promotion_guards_worse_challenger_missing_evidence_scope_and_corrupt_artifact(
    tmp_path: Path,
) -> None:
    """TX-B08 E, F, G, H, I: Core transition guards reject missing/worse/wrong-scope/corrupt."""
    store_dir = tmp_path / "store_core_guards"
    service = TextilePipelineService(store_dir)
    factory_a = uuid4()
    factory_b = uuid4()
    contract, csv_v1, _ = _make_dataset(
        tmp_path, process_id=WEAVING_PROCESS_ID, seed=42, prefix="G1"
    )
    policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="Guard fixture.")
    prep1 = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_v1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    res1 = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep1,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy,
        activate_if_accepted=True,
    )
    assert res1.model_version is not None
    v1_id = res1.model_version.model_version_id

    _, csv_v2, _ = _make_dataset(tmp_path, process_id=WEAVING_PROCESS_ID, seed=88, prefix="G2")
    prep2 = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_v2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    res2 = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep2,
        contract=contract,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=v1_id,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy,
        activate_if_accepted=True,
    )
    assert res2.model_version is not None
    assert res2.activated is False
    v2_id = res2.model_version.model_version_id

    scope_a = ModelScope(
        factory_id=factory_a,
        domain="textile",
        process=WEAVING_PROCESS_ID,
        task_id=prep1.context.task_id,
    )
    scope_b = ModelScope(
        factory_id=factory_b,
        domain="textile",
        process=WEAVING_PROCESS_ID,
        task_id=prep1.context.task_id,
    )

    # Scenario F: Missing comparison evidence on PROMOTION fails closed.
    with pytest.raises(ValueError, match="Promotion requires a model comparison"):
        ModelTransitionRequest(
            scope=scope_a,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v2_id,
            expected_active_model_version_id=v1_id,
            requested_by="audit",
            reason="Missing evidence.",
            comparison=None,
        )

    # Scenario E: Challenger worse than active (5.0 vs 8.0) fails closed.
    worse_comp = PromotionComparison(
        scope=scope_a,
        active_model_version_id=v1_id,
        challenger_model_version_id=v2_id,
        evaluation_dataset_revision_id=prep2.engineered_artifact.metadata.revision_id,
        evaluation_record_ids=res2.split_manifest.test.record_ids,
        metric=RegressionMetric.MAE,
        active_mae=5.0,
        challenger_mae=8.0,
        minimum_improvement_pct=0.5,
    )
    assert worse_comp.passes is False
    with pytest.raises(ValueError, match="does not meet promotion requirements"):
        ModelTransitionRequest(
            scope=scope_a,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v2_id,
            expected_active_model_version_id=v1_id,
            requested_by="audit",
            reason="Worse challenger.",
            comparison=worse_comp,
        )

    # Scenario H: Wrong factory scope comparison rejected.
    wrong_scope_comp = PromotionComparison(
        scope=scope_b,
        active_model_version_id=v1_id,
        challenger_model_version_id=v2_id,
        evaluation_dataset_revision_id=prep2.engineered_artifact.metadata.revision_id,
        evaluation_record_ids=res2.split_manifest.test.record_ids,
        metric=RegressionMetric.MAE,
        active_mae=10.0,
        challenger_mae=5.0,
        minimum_improvement_pct=0.5,
    )
    with pytest.raises(ValueError, match="scope mismatch"):
        ModelTransitionRequest(
            scope=scope_a,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=v2_id,
            expected_active_model_version_id=v1_id,
            requested_by="audit",
            reason="Wrong scope.",
            comparison=wrong_scope_comp,
        )

    # Scenario I: Corrupt challenger model artifact cannot be promoted even with valid comparison.
    v2_art_id = res2.model_version.artifact.artifact_id
    v2_bundle_path = next((store_dir / "model_storage").rglob(f"*{v2_art_id}*"))
    orig_bytes = v2_bundle_path.read_bytes()
    valid_comp = PromotionComparison(
        scope=scope_a,
        active_model_version_id=v1_id,
        challenger_model_version_id=v2_id,
        evaluation_dataset_revision_id=prep2.engineered_artifact.metadata.revision_id,
        evaluation_record_ids=res2.split_manifest.test.record_ids,
        metric=RegressionMetric.MAE,
        active_mae=10.0,
        challenger_mae=5.0,
        minimum_improvement_pct=0.5,
    )
    req_corrupt = ModelTransitionRequest(
        scope=scope_a,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2_id,
        expected_active_model_version_id=v1_id,
        requested_by="audit",
        reason="Corrupt bundle test.",
        comparison=valid_comp,
    )
    try:
        v2_bundle_path.write_bytes(orig_bytes + b"tampered")
        with pytest.raises(ArtifactIntegrityError):
            service.stores.model_registry.transition(request=req_corrupt)
    finally:
        v2_bundle_path.write_bytes(orig_bytes)

    # Active model remains V1 after all failed attempts.
    active_final = service.stores.model_registry.get_active(scope=scope_a)
    assert active_final is not None and active_final.version.model_version_id == v1_id


def test_retraining_invalid_previous_model_references_rejected(tmp_path: Path) -> None:
    """TX-B08 Section 13: Invalid retraining previous_model_version_id fails closed upfront."""
    service = TextilePipelineService(tmp_path / "store_retrain_guards")
    factory_a = uuid4()
    factory_b = uuid4()
    w_contract, w_csv, _ = _make_dataset(
        tmp_path, process_id=WEAVING_PROCESS_ID, seed=42, prefix="RT"
    )
    policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="Retrain guard.")
    prep_a = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=w_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=w_contract,
    )
    res_a = service.train(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep_a,
        contract=w_contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy,
        activate_if_accepted=True,
    )
    assert res_a.model_version is not None

    # Missing previous_model_version_id
    with pytest.raises(ValueError, match="requires a previous_model_version_id"):
        service.train(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_a,
            contract=w_contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=None,
            training_config=build_default_training_configuration(include_heavy=False),
            policy=policy,
        )

    # Unknown previous_model_version_id
    with pytest.raises(RegistryNotFoundError):
        service.train(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_a,
            contract=w_contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=uuid4(),
            training_config=build_default_training_configuration(include_heavy=False),
            policy=policy,
        )

    # Cross-factory previous_model_version_id
    prep_b = service.ingest_and_prepare(
        factory_id=factory_b,
        process_id=WEAVING_PROCESS_ID,
        csv_path=w_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=w_contract,
    )
    with pytest.raises(RegistryNotFoundError):
        service.train(
            factory_id=factory_b,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_b,
            contract=w_contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=res_a.model_version.model_version_id,
            training_config=build_default_training_configuration(include_heavy=False),
            policy=policy,
        )

    # Cross-process previous_model_version_id (Weaving model passed to Knitting retraining)
    k_contract, k_csv, _ = _make_dataset(
        tmp_path, process_id=KNITTING_PROCESS_ID, seed=42, prefix="RTK"
    )
    prep_k = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=KNITTING_PROCESS_ID,
        csv_path=k_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=k_contract,
    )
    with pytest.raises(RegistryNotFoundError):
        service.train(
            factory_id=factory_a,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep_k,
            contract=k_contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=res_a.model_version.model_version_id,
            training_config=build_default_training_configuration(include_heavy=False),
            policy=policy,
        )

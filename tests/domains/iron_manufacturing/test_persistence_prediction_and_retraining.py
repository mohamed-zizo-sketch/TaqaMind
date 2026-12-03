"""Persistence, reload, corruption checks, mandatory zero-retraining, retraining & CLI tests."""

from __future__ import annotations

import importlib
import importlib.util
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from sklearn.pipeline import Pipeline as SklearnPipeline

from taqamind.core.automl.trainer import (
    ControlledAutoMLTrainer,
)
from taqamind.core.automl.trainer import (
    TabularPreprocessor as CoreAutoMLPreprocessor,
)
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactIntegrityError,
    CandidateConfiguration,
    CandidateRole,
    DataAccessDeniedError,
    ModelFamily,
    ModelParameter,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    PromotionComparison,
    RegressionMetric,
    TrainingBudget,
    TrainingConfiguration,
    TrainingMode,
    TrainingReuseKey,
    build_promotion_comparison_from_evaluation,
    calculate_split_fingerprint,
)
from taqamind.core.preprocessing import TabularPreprocessor
from taqamind.domains.iron_manufacturing import (
    IronManufacturingPipeline,
    get_iron_task,
    make_synthetic_confirmation,
)
from taqamind.domains.iron_manufacturing._core_compat import (
    calculate_authoritative_contract_sha256,
    resolve_trainer_implementation_sha256,
)
from taqamind.domains.iron_manufacturing.cli import main as cli_main
from taqamind.domains.iron_manufacturing.common.hashing import (
    calculate_implementation_sha256,
)
from taqamind.domains.iron_manufacturing.common.synthetic import (
    generate_synthetic_eaf_dataset,
    generate_synthetic_rebar_dataset,
)
from taqamind.domains.iron_manufacturing.services.training_service import (
    IronTrainingService,
)
from tests.domains.iron_manufacturing.conftest import FACTORY_A_ID, FACTORY_B_ID


def test_mandatory_train_once_predict_many_zero_retraining(
    storage_root: Path,
    eaf_train_csv: Path,
    eaf_predict_csv: Path,
    tmp_path: Path,
    synthetic_confirmation,
) -> None:
    """CRITICAL ACCEPTANCE TEST:
    Train and activate ONCE, then execute 3+ prediction requests (including mixed
    old+new records AND a fresh reloaded pipeline instance) while spying on
    training services and sklearn fit/fit_transform/partial_fit to prove ZERO calls.
    """
    pipeline_v1 = IronManufacturingPipeline(storage_root=storage_root)
    train_outcome = pipeline_v1.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=eaf_train_csv,
        confirmation=synthetic_confirmation,
    )
    assert train_outcome.status == "succeeded"
    assert train_outcome.active_model_entry is not None

    active_id = train_outcome.active_model_entry.version.model_version_id
    active_sha = train_outcome.active_model_entry.version.artifact.content_sha256
    assert train_outcome.active_model_entry.version.version_number == 1
    training_files_before = len(list((storage_root / "training_registry").rglob("*.json")))
    assert training_files_before >= 1

    # Prepare a mixed upload: 3 previously trained records + 4 brand-new records
    hist_df = pd.read_csv(eaf_train_csv).drop(columns=["metallic_waste_loss_t"]).head(3)
    new_df = generate_synthetic_eaf_dataset(
        n_rows=4,
        seed=123,
        include_target=False,
        start_index=901,
        start_date="2026-04-01T06:00:00",
    )
    mixed_csv = tmp_path / "eaf_mixed_old_and_new.csv"
    pd.concat([hist_df, new_df], ignore_index=True).to_csv(mixed_csv, index=False)

    # Fresh pipeline instance simulates process restart reloading persisted registries/bundle
    reloaded_pipeline = IronManufacturingPipeline(storage_root=storage_root)

    with ExitStack() as stack:
        spy_train_svc = stack.enter_context(
            patch.object(
                IronTrainingService, "run_training", side_effect=AssertionError("Training called!")
            )
        )
        spy_trainer = stack.enter_context(
            patch.object(
                ControlledAutoMLTrainer, "train", side_effect=AssertionError("Trainer called!")
            )
        )
        spy_core_prep_fit = stack.enter_context(
            patch.object(
                CoreAutoMLPreprocessor,
                "fit",
                side_effect=AssertionError("CoreAutoMLPreprocessor.fit called!"),
            )
        )
        spy_fit = stack.enter_context(
            patch.object(SklearnPipeline, "fit", side_effect=AssertionError("Pipeline.fit called!"))
        )
        spy_fit_transform = stack.enter_context(
            patch.object(
                SklearnPipeline,
                "fit_transform",
                side_effect=AssertionError("Pipeline.fit_transform called!"),
            )
        )
        spy_prep_fit = stack.enter_context(
            patch.object(
                TabularPreprocessor,
                "fit",
                side_effect=AssertionError("TabularPreprocessor.fit called!"),
            )
        )
        spy_prep_fit_transform = stack.enter_context(
            patch.object(
                TabularPreprocessor,
                "fit_transform",
                side_effect=AssertionError("TabularPreprocessor.fit_transform called!"),
            )
        )
        spy_cand_fit = None
        spy_cand_fit_validated = None
        if importlib.util.find_spec("taqamind.core.automl.candidate_preprocessing") is not None:
            cp_mod = importlib.import_module("taqamind.core.automl.candidate_preprocessing")
            spy_cand_fit = stack.enter_context(
                patch.object(
                    cp_mod.CandidatePreprocessor,
                    "fit",
                    side_effect=AssertionError("CandidatePreprocessor.fit called!"),
                )
            )
            spy_cand_fit_validated = stack.enter_context(
                patch.object(
                    cp_mod.CandidatePreprocessor,
                    "_fit_validated",
                    side_effect=AssertionError("CandidatePreprocessor._fit_validated called!"),
                )
            )

        # Prediction 1 (fresh unseen batch)
        p1 = pipeline_v1.predict(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=eaf_predict_csv,
            confirmation=synthetic_confirmation,
            output_csv_path=tmp_path / "pred_1.csv",
        )
        # Prediction 2 (mixed old + new records on same pipeline)
        p2 = pipeline_v1.predict(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=mixed_csv,
            confirmation=synthetic_confirmation,
            output_csv_path=tmp_path / "pred_2.csv",
        )
        # Prediction 3 (after simulated process restart via fresh IronManufacturingPipeline)
        p3 = reloaded_pipeline.predict(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=eaf_predict_csv,
            confirmation=synthetic_confirmation,
            output_csv_path=tmp_path / "pred_3.csv",
        )

        assert spy_train_svc.call_count == 0
        assert spy_trainer.call_count == 0
        assert spy_core_prep_fit.call_count == 0
        assert spy_fit.call_count == 0
        assert spy_fit_transform.call_count == 0
        assert spy_prep_fit.call_count == 0
        assert spy_prep_fit_transform.call_count == 0
        if spy_cand_fit is not None:
            assert spy_cand_fit.call_count == 0
        if spy_cand_fit_validated is not None:
            assert spy_cand_fit_validated.call_count == 0

    for outcome in (p1, p2, p3):
        assert outcome.status == "succeeded"
        assert outcome.model_version_id == active_id
        assert outcome.model_version_number == 1
        assert outcome.model_artifact_sha256 == active_sha
        assert outcome.batch_result is not None
        assert outcome.batch_result.successful_count > 0

    # Distinct prediction execution IDs across the 3 runs
    exec_ids = {p1.execution_id, p2.execution_id, p3.execution_id}
    assert len(exec_ids) == 3

    # Mixed upload accurately distinguished 3 previously known + 4 new records
    assert p2.previously_known_record_count == 3
    assert p2.new_record_count == 4
    assert any("previously registered" in w for w in p2.warnings)

    # Confirm zero new training runs were created
    training_files_after = len(list((storage_root / "training_registry").rglob("*.json")))
    assert training_files_after == training_files_before
    model_info = reloaded_pipeline.get_model_info(
        factory_id=FACTORY_A_ID, process_id="eaf_meltshop"
    )
    assert model_info["active_model"]["model_version_id"] == str(active_id)
    assert model_info["active_model"]["artifact_sha256"] == active_sha
    assert len(model_info["versions"]) == 1


def test_corrupted_model_artifact_and_incompatible_contract_rejected(
    storage_root: Path,
    eaf_train_csv: Path,
    eaf_predict_csv: Path,
    synthetic_confirmation,
) -> None:
    pipeline = IronManufacturingPipeline(storage_root=storage_root)
    outcome = pipeline.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=eaf_train_csv,
        confirmation=synthetic_confirmation,
    )
    assert outcome.active_model_entry is not None

    # Different confirmation notes changes contract_sha256 -> incompatible contract blocked
    different_conf = make_synthetic_confirmation(
        confirmed_by="other_reviewer",
        notes="Mutated confirmation metadata",
    )
    incompat = pipeline.predict(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=eaf_predict_csv,
        confirmation=different_conf,
    )
    assert incompat.status == "blocked"
    assert "incompatible contract" in (incompat.blocked_reason or "").lower()

    # 3. Verify corrupted persisted bundle detection inside Core model_storage
    bundle_rel = outcome.active_model_entry.version.artifact.storage_key
    bundle_path = (storage_root / "model_storage").resolve() / bundle_rel
    if bundle_path.exists():
        bundle_path.write_bytes(b"CORRUPTED_BYTES_TAMPERED")
    else:
        Path(f"\\\\?\\{bundle_path}").write_bytes(b"CORRUPTED_BYTES_TAMPERED")

    with pytest.raises(ArtifactIntegrityError):
        pipeline.predict(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=eaf_predict_csv,
            confirmation=synthetic_confirmation,
        )


def test_explicit_retraining_reuse_preservation_promotion_and_rollback(
    storage_root: Path,
    eaf_train_csv: Path,
    tmp_path: Path,
    synthetic_confirmation,
) -> None:
    pipeline = IronManufacturingPipeline(storage_root=storage_root)
    v1_out = pipeline.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=eaf_train_csv,
        confirmation=synthetic_confirmation,
    )
    assert v1_out.status == "succeeded"
    assert v1_out.active_model_entry is not None
    v1_id = v1_out.active_model_entry.version.model_version_id

    # Calling initial training again when active exists must fail (explicit retraining required)
    with pytest.raises(ValueError, match="RETRAINING"):
        pipeline.train_initial(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=eaf_train_csv,
            confirmation=synthetic_confirmation,
        )

    # Fresh new labeled batch for explicit retraining (no overlap with v1 test records!)
    new_batch_df = generate_synthetic_eaf_dataset(
        n_rows=96,
        seed=777,
        include_target=True,
        start_index=1001,
        start_date="2026-05-01T06:00:00",
    )
    new_batch_csv = tmp_path / "eaf_retrain_batch.csv"
    new_batch_df.to_csv(new_batch_csv, index=False)

    # 1. Failed/rejected retraining preserves v1 as ACTIVE
    strict_policy = AcceptancePolicy(
        minimum_improvement_pct=99.9,
        justification="Strict gate to test active model preservation on rejected retrain.",
        created_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    rej_out = pipeline.retrain(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=new_batch_csv,
        confirmation=synthetic_confirmation,
        acceptance_policy=strict_policy,
    )
    assert rej_out.status == "rejected"
    assert rej_out.model_entry is not None
    assert rej_out.model_entry.status == ModelStatus.REJECTED
    assert rej_out.model_entry.version.version_number == 2
    assert pipeline.get_model_info(factory_id=FACTORY_A_ID, process_id="eaf_meltshop")[
        "active_model"
    ]["model_version_id"] == str(v1_id)

    # 2. Validated retraining on another fresh batch creates v3 (VALIDATED) while v1 stays ACTIVE
    fresh_df = generate_synthetic_eaf_dataset(
        n_rows=96,
        seed=888,
        include_target=True,
        start_index=2001,
        start_date="2026-07-01T06:00:00",
    )
    fresh_csv = tmp_path / "eaf_retrain_v3.csv"
    fresh_df.to_csv(fresh_csv, index=False)

    v3_policy = AcceptancePolicy(
        minimum_improvement_pct=5.0,
        justification="Explicit v3 retraining acceptance policy.",
        created_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    v3_out = pipeline.retrain(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=fresh_csv,
        confirmation=synthetic_confirmation,
        acceptance_policy=v3_policy,
    )
    assert v3_out.status == "succeeded"
    assert v3_out.model_entry is not None
    assert v3_out.model_entry.status == ModelStatus.VALIDATED
    assert v3_out.model_entry.version.version_number == 3
    v3_id = v3_out.model_entry.version.model_version_id

    # v1 MUST remain ACTIVE until explicit promotion
    assert pipeline.get_model_info(factory_id=FACTORY_A_ID, process_id="eaf_meltshop")[
        "active_model"
    ]["model_version_id"] == str(v1_id)

    # 3. Real TrainingReuseKey lookup + protected test exposure constraints (IR-C04)
    assert v3_out.reuse_key_fingerprint is not None
    assert v3_out.training_run is not None
    assert v3_out.split_manifest is not None
    assert v3_out.lineage_summary is not None
    v3_contract = get_iron_task(
        "eaf_meltshop", confirmation=synthetic_confirmation
    ).dataset_contract
    v3_eng_artifact = pipeline.dataset_registry.get(
        factory_id=FACTORY_A_ID,
        dataset_revision_id=v3_out.split_manifest.dataset_revision_id,
    )
    expected_contract_sha = calculate_authoritative_contract_sha256(v3_contract)
    expected_split_sha = calculate_split_fingerprint(
        v3_out.split_manifest, v3_out.lineage_summary.manifest
    )
    expected_cfg_sha = pipeline.model_trainer.configuration_fingerprint(
        v3_out.training_run.configuration, v3_policy
    )
    expected_impl_sha = resolve_trainer_implementation_sha256(
        pipeline.model_trainer,
        legacy_fallback_fn=calculate_implementation_sha256,
    )
    assert v3_out.model_entry.version.contract_sha256 == expected_contract_sha
    assert v3_out.model_entry.version.implementation_sha256 == expected_impl_sha

    v3_ctx = v3_out.training_run.development_split.context
    compatible_key = TrainingReuseKey(
        factory_id=FACTORY_A_ID,
        domain=v3_ctx.domain,
        process=v3_ctx.process,
        task_id=v3_ctx.task_id,
        dataset_id=v3_ctx.dataset_id,
        contract_version=v3_ctx.contract_version,
        task_version=v3_ctx.task_version,
        target_version=v3_ctx.target_version,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=v1_id,
        dataset_content_sha256=v3_eng_artifact.reference.content_sha256,
        contract_sha256=expected_contract_sha,
        split_sha256=expected_split_sha,
        training_configuration_sha256=expected_cfg_sha,
        implementation_sha256=expected_impl_sha,
        preparation_semantic_sha256=v3_out.training_run.provenance.preparation_semantic_sha256,
    )
    assert compatible_key.fingerprint == v3_out.reuse_key_fingerprint
    reused = pipeline.training_registry.find_reusable_result(key=compatible_key)
    assert reused is not None
    assert reused.training_run_id == v3_out.training_run.training_run_id
    assert reused.development_split.context.execution_id == v3_out.execution_id

    # Incompatible keys (config, split, contract, implementation, mode) must miss
    for field_name, bad_val in (
        ("training_configuration_sha256", "a" * 64),
        ("split_sha256", "b" * 64),
        ("contract_sha256", "c" * 64),
        ("implementation_sha256", "d" * 64),
    ):
        assert (
            pipeline.training_registry.find_reusable_result(
                key=compatible_key.model_copy(update={field_name: bad_val})
            )
            is None
        )
    assert (
        pipeline.training_registry.find_reusable_result(
            key=compatible_key.model_copy(
                update={"mode": TrainingMode.INITIAL, "previous_model_version_id": None}
            )
        )
        is None
    )

    # Re-running retrain on v3's dataset with a non-matching config cannot reuse its run and
    # cannot re-split because v3's test records were exposed during protected evaluation -> BLOCKED.
    exposed_retrain = pipeline.retrain(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=fresh_csv,
        confirmation=synthetic_confirmation,
        training_configuration=v3_out.training_run.configuration.model_copy(
            update={"random_seed": 999}
        ),
        acceptance_policy=v3_policy,
    )
    assert exposed_retrain.status == "blocked"
    assert exposed_retrain.leakage_validation is not None
    assert not exposed_retrain.leakage_validation.eligible_for_training

    # Separate valid end-to-end reuse scenario: when baseline dominates dev validation so
    # protected test data is never exposed, an equivalent second run reuses the registered
    # training run with ZERO trainer invocation.
    skewed_df = generate_synthetic_eaf_dataset(
        n_rows=60,
        seed=909,
        include_target=True,
        start_index=3001,
        start_date="2026-09-01T06:00:00",
    )
    skewed_df["metallic_waste_loss_t"] = [
        0.0 if i % 4 != 0 else 50.0 for i in range(len(skewed_df))
    ]
    skewed_csv = tmp_path / "eaf_unexposed_reuse.csv"
    skewed_df.to_csv(skewed_csv, index=False)
    reuse_cfg = TrainingConfiguration(
        primary_metric=RegressionMetric.MAE,
        secondary_metrics=(RegressionMetric.RMSE,),
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
                parameters=(ModelParameter(name="strategy", value="median"),),
            ),
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="alpha", value=1e12),),
            ),
        ),
        budget=TrainingBudget(
            max_trials=4, max_training_seconds=120, max_parallel_jobs=1, max_memory_mb=1024
        ),
        random_seed=42,
        justification="Verify zero-exposure end-to-end reuse lookup.",
    )
    first_unexposed = pipeline.train_initial(
        factory_id=FACTORY_B_ID,
        process_id="eaf_meltshop",
        csv_path=skewed_csv,
        confirmation=synthetic_confirmation,
        training_configuration=reuse_cfg,
        acceptance_policy=v3_policy,
    )
    assert first_unexposed.status == "rejected"
    assert first_unexposed.final_evaluation is None
    assert first_unexposed.training_run is not None

    with patch.object(
        ControlledAutoMLTrainer, "train", side_effect=AssertionError("Trainer should be skipped!")
    ) as spy_reuse_trainer:
        second_reused = pipeline.train_initial(
            factory_id=FACTORY_B_ID,
            process_id="eaf_meltshop",
            csv_path=skewed_csv,
            confirmation=synthetic_confirmation,
            training_configuration=reuse_cfg,
            acceptance_policy=v3_policy,
        )
    assert spy_reuse_trainer.call_count == 0
    assert second_reused.status == "reused"
    assert second_reused.reused_training_run is True
    assert second_reused.reuse_key_fingerprint == first_unexposed.reuse_key_fingerprint
    assert second_reused.training_run is not None
    assert (
        second_reused.training_run.training_run_id == first_unexposed.training_run.training_run_id
    )

    # 4. IR-C01 / CIR-IRON-005: Caller-created PromotionComparison cannot replace ACTIVE model
    assert v3_out.split_manifest is not None
    passing_comp = PromotionComparison(
        scope=v3_out.model_entry.version.scope,
        active_model_version_id=v1_id,
        challenger_model_version_id=v3_id,
        evaluation_dataset_revision_id=v3_out.split_manifest.dataset_revision_id,
        evaluation_record_ids=v3_out.split_manifest.test.record_ids,
        active_mae=1.0,
        challenger_mae=0.5,
        minimum_improvement_pct=5.0,
    )
    with pytest.raises(DataAccessDeniedError, match="PROMOTION_AUTHORITY_UNAVAILABLE"):
        pipeline.promote_model(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            target_model_version_id=v3_id,
            comparison=passing_comp,
            requested_by="plant_ml_owner",
            reason="v3 achieved superior independent test MAE.",
        )
    assert pipeline.get_model_info(factory_id=FACTORY_A_ID, process_id="eaf_meltshop")[
        "active_model"
    ]["model_version_id"] == str(v1_id)
    assert (
        pipeline.model_registry.get(
            scope=v3_out.model_entry.version.scope, model_version_id=v3_id
        ).status
        == ModelStatus.VALIDATED
    )

    # 5. Legitimate rollback works when a predecessor is legitimately ARCHIVED in Core registry
    rb_c1 = tmp_path / "rb_v1.csv"
    rb_c2 = tmp_path / "rb_v2.csv"
    generate_synthetic_rebar_dataset(
        n_rows=80,
        seed=401,
        include_target=True,
        start_index=1,
        start_date="2026-01-01T06:00:00",
    ).to_csv(rb_c1, index=False)
    generate_synthetic_rebar_dataset(
        n_rows=80,
        seed=402,
        include_target=True,
        start_index=201,
        start_date="2026-04-01T06:00:00",
    ).to_csv(rb_c2, index=False)
    rb_weak_cfg = TrainingConfiguration(
        primary_metric=RegressionMetric.MAE,
        secondary_metrics=(RegressionMetric.RMSE,),
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
                parameters=(ModelParameter(name="strategy", value="median"),),
            ),
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
                parameters=(ModelParameter(name="alpha", value=5000.0),),
            ),
        ),
        budget=TrainingBudget(
            max_trials=4, max_training_seconds=120, max_parallel_jobs=1, max_memory_mb=1024
        ),
        random_seed=42,
        justification="Initial heavily regularized weak challenger for rollback setup.",
    )
    rb_v1_pol = AcceptancePolicy(
        minimum_improvement_pct=0.01,
        justification="Allow initial activation of heavily regularized rebar model.",
        created_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    rb_v1_out = pipeline.train_initial(
        factory_id=FACTORY_B_ID,
        process_id="rebar_hot_rolling",
        csv_path=rb_c1,
        confirmation=synthetic_confirmation,
        training_configuration=rb_weak_cfg,
        acceptance_policy=rb_v1_pol,
    )
    assert rb_v1_out.status == "succeeded" and rb_v1_out.active_model_entry is not None
    rb_v1_id = rb_v1_out.active_model_entry.version.model_version_id
    rb_scope = rb_v1_out.active_model_entry.version.scope

    rb_strong_cfg = TrainingConfiguration(
        primary_metric=RegressionMetric.MAE,
        secondary_metrics=(RegressionMetric.RMSE,),
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
                parameters=(ModelParameter(name="strategy", value="median"),),
            ),
            CandidateConfiguration(
                family=ModelFamily.RANDOM_FOREST,
                role=CandidateRole.CHALLENGER,
                parameters=(
                    ModelParameter(name="n_estimators", value=50),
                    ModelParameter(name="max_depth", value=8),
                ),
            ),
        ),
        budget=TrainingBudget(
            max_trials=4, max_training_seconds=120, max_parallel_jobs=1, max_memory_mb=1024
        ),
        random_seed=42,
        justification="Strong challenger exceeding weak incumbent for promotion+rollback test.",
    )
    rb_v2_pol = AcceptancePolicy(
        minimum_improvement_pct=5.0,
        justification="Promotion policy for stronger challenger.",
        created_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    rb_v2_out = pipeline.retrain(
        factory_id=FACTORY_B_ID,
        process_id="rebar_hot_rolling",
        csv_path=rb_c2,
        confirmation=synthetic_confirmation,
        training_configuration=rb_strong_cfg,
        acceptance_policy=rb_v2_pol,
    )
    assert rb_v2_out.status == "succeeded" and rb_v2_out.model_entry is not None
    assert rb_v2_out.final_evaluation is not None
    rb_v2_id = rb_v2_out.model_entry.version.model_version_id

    auth_comp = build_promotion_comparison_from_evaluation(
        scope=rb_scope,
        active_model_version_id=rb_v1_id,
        challenger_model_version_id=rb_v2_id,
        evaluation=rb_v2_out.final_evaluation,
    )
    pipeline.model_registry.transition(
        request=ModelTransitionRequest(
            scope=rb_scope,
            action=ModelTransitionAction.PROMOTION,
            target_model_version_id=rb_v2_id,
            expected_active_model_version_id=rb_v1_id,
            comparison=auth_comp,
            requested_by="core_authority_fixture",
            reason="Promote superior v2 challenger so v1 enters ARCHIVED for rollback.",
        )
    )
    rolled_back = pipeline.rollback_model(
        factory_id=FACTORY_B_ID,
        process_id="rebar_hot_rolling",
        target_archived_version_id=rb_v1_id,
        requested_by="plant_ml_owner",
        reason="Rollback verification test.",
    )
    assert rolled_back.status == ModelStatus.ACTIVE
    assert rolled_back.version.model_version_id == rb_v1_id
    assert (
        pipeline.model_registry.get(scope=rb_scope, model_version_id=rb_v2_id).status
        == ModelStatus.ARCHIVED
    )


def test_end_to_end_rebar_rolling_and_cli_workflow(
    tmp_path: Path,
    storage_root: Path,
    rebar_train_csv: Path,
) -> None:
    store = storage_root
    pred_df = generate_synthetic_rebar_dataset(
        n_rows=8,
        seed=55,
        include_target=False,
        start_index=701,
        start_date="2026-06-01T07:00:00",
    )
    pred_csv = tmp_path / "rebar_pred.csv"
    pred_df.to_csv(pred_csv, index=False)
    out_csv = tmp_path / "rebar_predictions_out.csv"

    assert (
        cli_main(
            [
                "--storage-root",
                str(store),
                "inspect",
                "--factory-id",
                str(FACTORY_A_ID),
                "--process",
                "rebar_hot_rolling",
                "--csv",
                str(rebar_train_csv),
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "--storage-root",
                str(store),
                "train",
                "--factory-id",
                str(FACTORY_A_ID),
                "--process",
                "rebar_hot_rolling",
                "--csv",
                str(rebar_train_csv),
                "--synthetic-confirmation",
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "--storage-root",
                str(store),
                "predict",
                "--factory-id",
                str(FACTORY_A_ID),
                "--process",
                "rebar_hot_rolling",
                "--csv",
                str(pred_csv),
                "--output-csv",
                str(out_csv),
                "--synthetic-confirmation",
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "--storage-root",
                str(store),
                "model-info",
                "--factory-id",
                str(FACTORY_A_ID),
                "--process",
                "rebar_hot_rolling",
            ]
        )
        == 0
    )

    exported = pd.read_csv(out_csv)
    assert len(exported) == 8
    assert "predicted_total_rolling_waste_kg" in exported.columns
    assert (exported["prediction_status"] == "succeeded").all()
    assert (exported["predicted_total_rolling_waste_kg"] >= 0.0).all()

"""TX-B06 adversarial regression suite for Waste V1 REM02 prediction observation integration."""

from __future__ import annotations

import functools
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactIntegrityError,
    DataAccessDeniedError,
    EvaluationDecision,
    PredictionIdentityStatus,
    PredictionStatus,
    RecordScope,
)
from taqamind.core.workflow import DatasetPreparationBlocked
from taqamind.domains.textile.config import build_default_training_configuration
from taqamind.domains.textile.knitting import (
    KNITTING_DATASET_ID,
    KNITTING_PROCESS_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
    generate_synthetic_knitting_prediction_frame,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.pipeline import TextilePipelineService
from taqamind.domains.textile.weaving import (
    WEAVING_DATASET_ID,
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
)


def _train_and_activate(
    service: TextilePipelineService,
    tmp_path: Path,
    *,
    factory_id,
    process_id: str,
    tag: str = "init",
):
    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        dataset_id = WEAVING_DATASET_ID
        train_df = generate_synthetic_weaving_training_frame(
            num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
        )
        pred_df = generate_synthetic_weaving_prediction_frame(num_batches=6, seed=99)
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        dataset_id = KNITTING_DATASET_ID
        train_df = generate_synthetic_knitting_training_frame(
            num_lots=36, runs_per_lot=3, seed=42, zero_inflation_prob=0.15
        )
        pred_df = generate_synthetic_knitting_prediction_frame(num_runs=6, seed=77)

    train_csv = tmp_path / f"{process_id}_{tag}_train.csv"
    pred_csv = tmp_path / f"{process_id}_{tag}_pred.csv"
    train_df.to_csv(train_csv, index=False)
    pred_df.to_csv(pred_csv, index=False)

    policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="TX-B06 test fixture.")
    prep = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    train_res = service.train(
        factory_id=factory_id,
        process_id=process_id,
        prepared=prep,
        contract=contract,
        training_config=build_default_training_configuration(include_heavy=False),
        policy=policy,
        activate_if_accepted=True,
    )
    assert train_res.evaluation.decision == EvaluationDecision.ACCEPTED
    assert train_res.activated
    assert train_res.model_version is not None
    rec_scope = RecordScope(
        factory_id=factory_id,
        domain="textile",
        process=process_id,
        dataset_id=dataset_id,
        identity_namespace="production_record",
    )
    return contract, rec_scope, train_df, pred_df, pred_csv, prep, train_res


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_purpose_aware_preparation_and_single_rem02_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_id: str
) -> None:
    """TX-B06 items 1-5, 15: TRAINING uses historical lineage; PREDICTION uses single REM02 path."""
    service = TextilePipelineService(tmp_path / f"store_{process_id}")
    factory_id = uuid4()
    contract, rec_scope, train_df, pred_df, pred_csv, prep_train, train_res = _train_and_activate(
        service, tmp_path, factory_id=factory_id, process_id=process_id
    )
    assert prep_train.lineage_summary is not None
    assert prep_train.lineage_summary.new_records == len(train_df)

    # Spy on historical build_and_register (must NEVER be called during PREDICTION)
    # and on register_prediction_observations (must be called ONCE for the prediction revision).
    hist_calls: list[str] = []
    obs_reg_calls: list[str] = []
    orig_build = service.stores.membership_builder.build_and_register
    orig_reg_obs = service.stores.lineage_registry.register_prediction_observations

    def _spy_hist(*args, **kwargs):
        hist_calls.append("called")
        return orig_build(*args, **kwargs)

    @functools.wraps(orig_reg_obs)
    def _spy_reg_obs(*args, **kwargs):
        obs_reg_calls.append("called")
        return orig_reg_obs(*args, **kwargs)

    monkeypatch.setattr(service.stores.membership_builder, "build_and_register", _spy_hist)
    monkeypatch.setattr(
        service.stores.lineage_registry, "register_prediction_observations", _spy_reg_obs
    )

    batch = service.predict(
        factory_id=factory_id,
        process_id=process_id,
        csv_path=pred_csv,
        contract=contract,
    )

    assert hist_calls == []
    assert len(obs_reg_calls) == 1
    assert len(batch.predictions) == len(pred_df)
    assert all(p.status == PredictionStatus.SUCCEEDED for p in batch.predictions)
    assert all(
        p.predicted_value is not None and np.isfinite(p.predicted_value) for p in batch.predictions
    )
    assert train_res.model_version is not None
    assert batch.model.model_version_id == train_res.model_version.model_version_id

    # Registered verified ENGINEERED artifact provenance.
    registered_art = service.stores.dataset_registry.get(
        factory_id=factory_id,
        dataset_revision_id=batch.input_artifact.metadata.revision_id,
    )
    assert registered_art == batch.input_artifact

    # Persisted REM02 PredictionObservationBatch matches returned predictions.
    obs_batch = service.stores.lineage_registry.get_prediction_observations(
        scope=rec_scope,
        dataset_revision_id=batch.input_artifact.metadata.revision_id,
    )
    assert len(obs_batch.observations) == len(pred_df)
    for idx, (pred, obs) in enumerate(zip(batch.predictions, obs_batch.observations, strict=True)):
        assert pred.row_position == idx
        assert obs.row_position == idx
        assert pred.observation_id == obs.observation_id
        assert pred.record_id == obs.known_record_id


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_historical_lineage_isolation_across_all_scenarios(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_id: str
) -> None:
    """TX-B06 items 6-10 & Section 8: Scenarios A, B, C, D never mutate historical lineage."""
    service = TextilePipelineService(tmp_path / f"store_iso_{process_id}")
    factory_id = uuid4()
    contract, rec_scope, train_df, pred_df, pred_csv_a, prep_train, train_res = _train_and_activate(
        service, tmp_path, factory_id=factory_id, process_id=process_id
    )
    assert train_res.model_version is not None

    # Authoritative before-prediction registry snapshot.
    inv_before = service.stores.lineage_registry.inspect_scope_inventory(scope=rec_scope)
    mem_before = service.stores.lineage_registry.get_membership(
        scope=rec_scope,
        dataset_revision_id=prep_train.engineered_artifact.metadata.revision_id,
    )
    exposures_before = len(
        list(
            (service.stores.root / "usage_registry").rglob("*.json")
            if (service.stores.root / "usage_registry").exists()
            else []
        )
    )

    # Scenario A: Entirely new business keys.
    batch_a = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=pred_csv_a, contract=contract
    )
    obs_a = service.stores.lineage_registry.get_prediction_observations(
        scope=rec_scope, dataset_revision_id=batch_a.input_artifact.metadata.revision_id
    )
    assert all(
        o.resolution_status == PredictionIdentityStatus.NEW_OBSERVATION_CANDIDATE
        and o.known_record_id is None
        for o in obs_a.observations
    )

    # Scenario B: Business keys already present in historical training data (target dropped).
    target_col = contract.target.feature.name
    hist_subset = train_df.iloc[:4].drop(columns=[target_col]).copy()
    csv_b = tmp_path / f"{process_id}_scen_b.csv"
    hist_subset.to_csv(csv_b, index=False)
    batch_b = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_b, contract=contract
    )
    obs_b = service.stores.lineage_registry.get_prediction_observations(
        scope=rec_scope, dataset_revision_id=batch_b.input_artifact.metadata.revision_id
    )
    assert all(
        o.resolution_status == PredictionIdentityStatus.KNOWN_HISTORICAL
        and o.known_record_id is not None
        for o in obs_b.observations
    )
    assert all(p.record_id is not None for p in batch_b.predictions)

    # Scenario C: Existing historical business keys with changed predictors.
    changed_subset = hist_subset.copy()
    if process_id == WEAVING_PROCESS_ID:
        changed_subset["planned_beam_length_yds"] = (
            changed_subset["planned_beam_length_yds"].astype(float) + 25.0
        )
    else:
        changed_subset["planned_qty_kg"] = changed_subset["planned_qty_kg"].astype(float) + 12.5
    csv_c = tmp_path / f"{process_id}_scen_c.csv"
    changed_subset.to_csv(csv_c, index=False)
    batch_c = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_c, contract=contract
    )
    assert all(p.status == PredictionStatus.SUCCEEDED for p in batch_c.predictions)

    # Scenario D: Repeated identical prediction on same verified artifact reuses deterministic
    # observation IDs with zero extra observation registrations and fresh prediction_id.
    reg_calls: list[str] = []
    orig_reg_obs = service.stores.lineage_registry.register_prediction_observations

    @functools.wraps(orig_reg_obs)
    def _spy_reg_obs(*args, **kwargs):
        reg_calls.append("called")
        return orig_reg_obs(*args, **kwargs)

    monkeypatch.setattr(
        service.stores.lineage_registry, "register_prediction_observations", _spy_reg_obs
    )
    batch_a_retry = service.stores.prediction_engine.predict(
        context=batch_a.context,
        artifact=batch_a.input_artifact,
        contract=contract,
        model=batch_a.model,
        preparation_semantic_sha256=train_res.model_version.preparation_semantic_sha256,
    )
    assert reg_calls == []
    assert batch_a_retry.prediction_id != batch_a.prediction_id
    assert [p.observation_id for p in batch_a_retry.predictions] == [
        p.observation_id for p in batch_a.predictions
    ]
    assert np.allclose(
        [p.predicted_value for p in batch_a_retry.predictions],
        [p.predicted_value for p in batch_a.predictions],
    )

    # Authoritative after-prediction registry snapshot MUST be strictly unchanged.
    inv_after = service.stores.lineage_registry.inspect_scope_inventory(scope=rec_scope)
    mem_after = service.stores.lineage_registry.get_membership(
        scope=rec_scope,
        dataset_revision_id=prep_train.engineered_artifact.metadata.revision_id,
    )
    exposures_after = len(
        list(
            (service.stores.root / "usage_registry").rglob("*.json")
            if (service.stores.root / "usage_registry").exists()
            else []
        )
    )
    assert inv_after.is_consistent
    assert inv_after.identity_count == inv_before.identity_count
    assert inv_after.version_count == inv_before.version_count
    assert mem_after == mem_before
    assert exposures_after == exposures_before


def test_register_lineage_false_cannot_bypass_rem02_and_research_purpose_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TX-B06 item 14 & Section 6/9: register_lineage=False never bypasses REM02 controls."""
    service = TextilePipelineService(tmp_path / "store_reg_flag")
    factory_id = uuid4()
    contract, rec_scope, _, pred_df, pred_csv, _, _ = _train_and_activate(
        service, tmp_path, factory_id=factory_id, process_id=WEAVING_PROCESS_ID
    )

    hist_calls: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            service.stores.membership_builder,
            "build_and_register",
            lambda *args, **kwargs: hist_calls.append("called"),
        )
        batch = service.predict(
            factory_id=factory_id,
            process_id=WEAVING_PROCESS_ID,
            csv_path=pred_csv,
            contract=contract,
            register_lineage=False,
        )
    assert hist_calls == []
    assert len(batch.predictions) == len(pred_df)
    obs_batch = service.stores.lineage_registry.get_prediction_observations(
        scope=rec_scope,
        dataset_revision_id=batch.input_artifact.metadata.revision_id,
    )
    assert len(obs_batch.observations) == len(pred_df)
    assert [p.observation_id for p in batch.predictions] == [
        o.observation_id for o in obs_batch.observations
    ]

    # Unsupported RESEARCH purpose with historical lineage registration fails safely per Core.
    with pytest.raises(ValueError, match="Required columns are not defined for research"):
        service.ingest_and_prepare(
            factory_id=factory_id,
            process_id=WEAVING_PROCESS_ID,
            csv_path=pred_csv,
            purpose=DatasetPurpose.RESEARCH,
            contract=contract,
            register_lineage=True,
        )


def test_prediction_scope_isolation_and_provenance_integrity(tmp_path: Path) -> None:
    """TX-B06 items 12-13 & Section 10-11: Scope isolation, tamper detection, reload integrity."""
    store_dir = tmp_path / "store_scope"
    service = TextilePipelineService(store_dir)
    factory_a = uuid4()
    factory_b = uuid4()
    w_contract, _, _, w_pred_df, w_pred_csv, _, w_train = _train_and_activate(
        service, tmp_path, factory_id=factory_a, process_id=WEAVING_PROCESS_ID
    )
    k_contract = build_knitting_dataset_contract(
        confirmation=build_synthetic_knitting_confirmation()
    )
    assert w_train.model_version is not None

    # 1. Cross-factory access rejected.
    with pytest.raises(RuntimeError, match="No active model"):
        service.predict(
            factory_id=factory_b,
            process_id=WEAVING_PROCESS_ID,
            csv_path=w_pred_csv,
            contract=w_contract,
        )

    # 2. Cross-process access rejected (knitting input without knitting active model).
    k_pred_csv = tmp_path / "k_pred.csv"
    generate_synthetic_knitting_prediction_frame(num_runs=4, seed=55).to_csv(
        k_pred_csv, index=False
    )
    with pytest.raises(RuntimeError, match="No active model"):
        service.predict(
            factory_id=factory_a,
            process_id=KNITTING_PROCESS_ID,
            csv_path=k_pred_csv,
            contract=k_contract,
        )

    # 3. Wrong model_version_id rejected.
    with pytest.raises(ValueError, match="is not active"):
        service.predict(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            csv_path=w_pred_csv,
            contract=w_contract,
            model_version_id=uuid4(),
        )

    # 4. Incompatible contract rejected.
    with pytest.raises(ValueError):
        service.predict(
            factory_id=factory_a,
            process_id=WEAVING_PROCESS_ID,
            csv_path=w_pred_csv,
            contract=k_contract,
        )

    # 5. Unregistered synthetic artifact rejected at CorePredictionEngine.
    prepared = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=w_pred_csv,
        purpose=DatasetPurpose.PREDICTION,
        contract=w_contract,
        model_version_id=w_train.model_version.model_version_id,
    )
    unregistered_art = prepared.engineered_artifact.model_copy(
        update={
            "metadata": prepared.engineered_artifact.metadata.model_copy(
                update={"revision_id": uuid4()}
            )
        }
    )
    with pytest.raises(DataAccessDeniedError):
        service.stores.prediction_engine.predict(
            context=prepared.context,
            artifact=unregistered_art,
            contract=w_contract,
            model=w_train.model_version.identity,
            preparation_semantic_sha256=w_train.model_version.preparation_semantic_sha256,
        )

    # 6. Reload from disk succeeds cleanly before tamper test.
    reloaded = TextilePipelineService(store_dir)
    reloaded_batch = reloaded.predict(
        factory_id=factory_a,
        process_id=WEAVING_PROCESS_ID,
        csv_path=w_pred_csv,
        contract=w_contract,
    )
    assert len(reloaded_batch.predictions) == len(w_pred_df)

    # 7. Tampered prediction input artifact bytes rejected.
    eng_id = prepared.engineered_artifact.reference.artifact_id
    eng_path = next((service.stores.root / "dataset_storage").rglob(f"*{eng_id}*"))
    orig_eng_bytes = eng_path.read_bytes()
    try:
        eng_path.write_bytes(orig_eng_bytes + b"\n#tampered")
        with pytest.raises((ArtifactIntegrityError, DataAccessDeniedError, ValueError)):
            service.stores.prediction_engine.predict(
                context=prepared.context,
                artifact=prepared.engineered_artifact,
                contract=w_contract,
                model=w_train.model_version.identity,
                preparation_semantic_sha256=w_train.model_version.preparation_semantic_sha256,
            )
    finally:
        eng_path.write_bytes(orig_eng_bytes)

    # 8. Tampered model bundle artifact bytes rejected.
    model_id = w_train.model_version.artifact.artifact_id
    model_path = next((service.stores.root / "model_storage").rglob(f"*{model_id}*"))
    orig_model_bytes = model_path.read_bytes()
    try:
        model_path.write_bytes(orig_model_bytes + b"corrupt")
        with pytest.raises((ArtifactIntegrityError, DataAccessDeniedError, ValueError)):
            service.predict(
                factory_id=factory_a,
                process_id=WEAVING_PROCESS_ID,
                csv_path=w_pred_csv,
                contract=w_contract,
            )
    finally:
        model_path.write_bytes(orig_model_bytes)


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_target_free_semantics_row_alignment_and_malformed_inputs(
    tmp_path: Path, process_id: str
) -> None:
    """TX-B06 items 11, 16: Row alignment, special IDs, derived authority, and rejections."""
    service = TextilePipelineService(tmp_path / f"store_align_{process_id}")
    factory_id = uuid4()
    contract, _, _, pred_df, _, _, _ = _train_and_activate(
        service, tmp_path, factory_id=factory_id, process_id=process_id
    )
    key_col = contract.business_keys[0]

    # Build batch with leading-zero and literal NA/NULL business keys + distinct rows.
    df_base = pred_df.iloc[:4].copy().reset_index(drop=True)
    df_base[key_col] = ["00042", "00007", "NA", "NULL"]
    csv_base = tmp_path / f"{process_id}_base.csv"
    df_base.to_csv(csv_base, index=False)

    batch_base = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_base, contract=contract
    )
    assert len(batch_base.predictions) == 4
    base_map = {
        df_base.loc[p.row_position, key_col]: p.predicted_value for p in batch_base.predictions
    }
    assert all(v is not None and np.isfinite(v) and v >= 0.0 for v in base_map.values())

    # Reordered rows AND reordered columns -> exact row_position & identical per-key predictions.
    perm = [2, 0, 3, 1]
    df_reordered = df_base.iloc[perm][list(reversed(df_base.columns))].reset_index(drop=True)
    csv_reordered = tmp_path / f"{process_id}_reordered.csv"
    df_reordered.to_csv(csv_reordered, index=False)
    batch_reordered = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_reordered, contract=contract
    )
    assert [p.row_position for p in batch_reordered.predictions] == [0, 1, 2, 3]
    for p in batch_reordered.predictions:
        bk = df_reordered.loc[p.row_position, key_col]
        assert p.predicted_value is not None
        assert np.isclose(p.predicted_value, base_map[bk], rtol=1e-9, atol=1e-9)

    # Poisoned precomputed derived feature must be recalculated authoritatively.
    derived_col = (
        "total_thread_density_per_inch"
        if process_id == WEAVING_PROCESS_ID
        else "knitting_tightness_factor"
    )
    df_poison = df_base.copy()
    df_poison[derived_col] = 999999.0
    csv_poison = tmp_path / f"{process_id}_poison.csv"
    df_poison.to_csv(csv_poison, index=False)
    batch_poison = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_poison, contract=contract
    )
    assert np.allclose(
        [p.predicted_value for p in batch_poison.predictions],
        [p.predicted_value for p in batch_base.predictions],
        rtol=1e-9,
        atol=1e-9,
    )

    # Duplicate canonical business key in prediction CSV rejected (REM02).
    df_dup = df_base.copy()
    df_dup.loc[1, key_col] = df_dup.loc[0, key_col]
    csv_dup = tmp_path / f"{process_id}_dup.csv"
    df_dup.to_csv(csv_dup, index=False)
    with pytest.raises(DatasetPreparationBlocked) as duplicate:
        service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=csv_dup, contract=contract
        )
    assert duplicate.value.result.report is not None
    assert any(i.code == "DUPLICATE_BUSINESS_KEY" for i in duplicate.value.result.report.issues)

    # Missing required predictor column rejected.
    req_pred = "planned_beam_length_yds" if process_id == WEAVING_PROCESS_ID else "planned_qty_kg"
    df_missing = df_base.drop(columns=[req_pred])
    csv_missing = tmp_path / f"{process_id}_missing.csv"
    df_missing.to_csv(csv_missing, index=False)
    with pytest.raises((RuntimeError, ValueError)):
        service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=csv_missing, contract=contract
        )

    # Invalid physical predictor value (negative) rejected.
    df_invalid = df_base.copy()
    df_invalid.loc[0, req_pred] = -10.0
    csv_invalid = tmp_path / f"{process_id}_invalid.csv"
    df_invalid.to_csv(csv_invalid, index=False)
    with pytest.raises((RuntimeError, ValueError)):
        service.predict(
            factory_id=factory_id, process_id=process_id, csv_path=csv_invalid, contract=contract
        )

    # Incoming CSV containing target column: Core mapping drops unmapped target so target is
    # NEVER consumed as predictor or persisted in ENGINEERED artifact.
    df_with_target = df_base.copy()
    df_with_target[contract.target.feature.name] = 12345.0
    csv_with_target = tmp_path / f"{process_id}_with_target.csv"
    df_with_target.to_csv(csv_with_target, index=False)
    batch_with_target = service.predict(
        factory_id=factory_id, process_id=process_id, csv_path=csv_with_target, contract=contract
    )
    eng_cols = {c.name for c in batch_with_target.input_artifact.metadata.columns}
    assert contract.target.feature.name not in eng_cols
    assert np.allclose(
        [p.predicted_value for p in batch_with_target.predictions],
        [p.predicted_value for p in batch_base.predictions],
        rtol=1e-9,
        atol=1e-9,
    )

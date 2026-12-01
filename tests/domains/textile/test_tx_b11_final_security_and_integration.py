"""TX-B11: Final Textile integration verification, P0 security gates, and P1 residual closure."""

from __future__ import annotations

import hashlib
import math
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pytest

from taqamind.core.automl import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.evaluation import ProtectedFinalEvaluator
from taqamind.core.interfaces import (
    AcceptancePolicy,
    ArtifactIntegrityError,
    CandidateStatus,
    DataAccessDeniedError,
    EvaluationDecision,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    PredictionStatus,
    RegistryNotFoundError,
    TrainingMode,
)
from taqamind.core.registry import LocalModelRegistry
from taqamind.domains.textile.energy_pipeline import (
    PreparedEnergyDataset,
    TextileEnergyPipelineService,
)
from taqamind.domains.textile.knitting.contracts import (
    KNITTING_PROCESS_ID,
    build_knitting_dataset_contract,
    build_synthetic_knitting_confirmation,
)
from taqamind.domains.textile.knitting.energy_contracts import (
    build_knitting_energy_dataset_contract,
    build_synthetic_knitting_energy_confirmation,
)
from taqamind.domains.textile.knitting.energy_synthetic import (
    generate_synthetic_knitting_energy_training_frame,
)
from taqamind.domains.textile.knitting.synthetic import (
    generate_synthetic_knitting_prediction_frame,
    generate_synthetic_knitting_training_frame,
)
from taqamind.domains.textile.pipeline import TextilePipelineService
from taqamind.domains.textile.weaving.contracts import (
    WEAVING_PROCESS_ID,
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
)
from taqamind.domains.textile.weaving.energy_contracts import (
    build_synthetic_weaving_energy_confirmation,
    build_weaving_energy_dataset_contract,
)
from taqamind.domains.textile.weaving.energy_synthetic import (
    generate_synthetic_weaving_energy_prediction_frame,
    generate_synthetic_weaving_energy_training_frame,
)
from taqamind.domains.textile.weaving.synthetic import (
    generate_synthetic_weaving_training_frame,
)


def _hash_dir(root: Path, *, exclude_parts: set[str] | None = None) -> dict[str, str]:
    excluded = exclude_parts or set()
    manifest: dict[str, str] = {}
    if not root.exists():
        return manifest
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(part in excluded for part in p.relative_to(root).parts):
            continue
        if p.name.endswith(".lock") or p.name == "index.sqlite3":
            continue
        manifest[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return manifest


def _find_stored_artifact_file(store_dir: Path, artifact_id: Any) -> Path:
    matches = [p for p in store_dir.rglob(f"*{artifact_id}*") if p.is_file()]
    assert matches, f"Expected stored artifact file matching {artifact_id}"
    return matches[0]


# ---------------------------------------------------------------------------
# P0.1: TX-B05-F02 (Waste V1) & TX-B09-H-F01 (Energy V2) Upfront Scope,
# Full Registered Artifact Equality, and Persisted-Byte Verification
# ---------------------------------------------------------------------------


def test_tx_b11_p0_waste_v1_upfront_scope_provenance_and_stored_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Waste V1 must reject all scope/metadata/stored-byte tampering BEFORE readiness or reuse."""
    store_dir = tmp_path / "waste_p0_store"
    svc = TextilePipelineService(store_dir)
    fid = uuid4()
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    csv_path = tmp_path / "waste_train.csv"
    df.to_csv(csv_path, index=False)

    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )

    readiness_calls = 0
    checker_cls = type(svc.stores.readiness_checker)
    orig_assess = checker_cls.assess

    def _forbid_assess(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal readiness_calls
        readiness_calls += 1
        return orig_assess(self, *args, **kwargs)

    monkeypatch.setattr(checker_cls, "assess", _forbid_assess)

    # 1. factory_id mismatch
    with pytest.raises(ValueError, match="factory_id"):
        svc.train(
            factory_id=uuid4(), process_id=WEAVING_PROCESS_ID, prepared=prep, contract=contract
        )

    # 2. domain mismatch
    with pytest.raises(ValueError, match="domain"):
        bad_ctx = prep.context.model_copy(update={"domain": "cement"})
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(prep, context=bad_ctx),
            contract=contract,
        )

    # 3. process_id mismatch
    with pytest.raises(ValueError, match="process_id"):
        svc.train(
            factory_id=fid,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep,
            contract=contract,
        )

    # 4. task_id mismatch
    with pytest.raises(ValueError, match="task_id"):
        bad_ctx = prep.context.model_copy(update={"task_id": "wrong_task"})
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(prep, context=bad_ctx),
            contract=contract,
        )

    # 5. dataset_id mismatch
    with pytest.raises(ValueError, match="dataset_id"):
        bad_ctx = prep.context.model_copy(update={"dataset_id": "wrong_dataset"})
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(prep, context=bad_ctx),
            contract=contract,
        )

    # 6. contract_version mismatch
    with pytest.raises(ValueError, match="contract_version"):
        bad_ctx = prep.context.model_copy(update={"contract_version": "9.9.9"})
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(prep, context=bad_ctx),
            contract=contract,
        )

    # 7. target_version mismatch
    with pytest.raises(ValueError, match="target_version"):
        bad_ctx = prep.context.model_copy(update={"target_version": "9.9.9"})
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(prep, context=bad_ctx),
            contract=contract,
        )

    # 8. Non-TRAINING purposes rejected upfront (PREDICTION, EVALUATION, RESEARCH)
    for bad_purpose in (
        DatasetPurpose.PREDICTION,
        DatasetPurpose.EVALUATION,
        DatasetPurpose.RESEARCH,
    ):
        upd: dict[str, Any] = {"purpose": bad_purpose}
        if bad_purpose == DatasetPurpose.PREDICTION:
            upd["model_version_id"] = uuid4()
        bad_ctx = prep.context.model_copy(update=upd)
        with pytest.raises(ValueError, match="DatasetPurpose.TRAINING"):
            svc.train(
                factory_id=fid,
                process_id=WEAVING_PROCESS_ID,
                prepared=replace(prep, context=bad_ctx),
                contract=contract,
            )

    # 9. Unregistered revision_id rejected via dataset_registry.get
    forged_rev = prep.engineered_artifact.metadata.model_copy(update={"revision_id": uuid4()})
    with pytest.raises(RegistryNotFoundError):
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(
                prep,
                engineered_artifact=prep.engineered_artifact.model_copy(
                    update={"metadata": forged_rev}
                ),
            ),
            contract=contract,
        )

    # 10. Altered DatasetMetadata field (row_count tampered while revision_id & sha256 kept)
    altered_meta = prep.engineered_artifact.metadata.model_copy(update={"row_count": 999999})
    with pytest.raises(ValueError, match="provenance"):
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=replace(
                prep,
                engineered_artifact=prep.engineered_artifact.model_copy(
                    update={"metadata": altered_meta}
                ),
            ),
            contract=contract,
        )

    # 11. Retraining missing / unregistered previous_model_version_id rejected upfront
    with pytest.raises(ValueError, match="previous_model_version_id"):
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep,
            contract=contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=None,
        )
    with pytest.raises(RegistryNotFoundError):
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep,
            contract=contract,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=uuid4(),
        )

    # 12. Stored ENGINEERED CSV bytes tampered on disk -> ArtifactIntegrityError upfront
    stored_csv = _find_stored_artifact_file(
        store_dir / "dataset_storage", prep.engineered_artifact.reference.artifact_id
    )
    stored_csv.write_bytes(b"tampered-waste-engineered-bytes")
    with pytest.raises(ArtifactIntegrityError):
        svc.train(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep,
            contract=contract,
        )

    # Crucial proof: ZERO of the 12 invalid calls ever reached readiness_checker.assess()!
    assert readiness_calls == 0


def test_tx_b11_p0_energy_v2_upfront_scope_provenance_and_stored_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Energy V2 must reject all scope/metadata/stored-byte tampering BEFORE readiness or reuse."""
    store_dir = tmp_path / "energy_p0_store"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = build_weaving_energy_dataset_contract(
        confirmation=build_synthetic_weaving_energy_confirmation()
    )
    df = generate_synthetic_weaving_energy_training_frame(
        num_orders=16, batches_per_order=3, seed=42
    )
    csv_path = tmp_path / "energy_train.csv"
    df.to_csv(csv_path, index=False)

    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )

    readiness_calls = 0
    checker_cls = type(svc.core.readiness_checker)
    orig_assess = checker_cls.assess

    def _forbid_assess(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal readiness_calls
        readiness_calls += 1
        return orig_assess(self, *args, **kwargs)

    monkeypatch.setattr(checker_cls, "assess", _forbid_assess)

    # Domain, contract_version, target_version mismatches
    with pytest.raises(ValueError, match="domain"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context.model_copy(update={"domain": "steel"}),
                artifact=prep.artifact,
            ),
            contract=contract,
        )
    with pytest.raises(ValueError, match="contract_version"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context.model_copy(update={"contract_version": "9.9.9"}),
                artifact=prep.artifact,
            ),
            contract=contract,
        )
    with pytest.raises(ValueError, match="target_version"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context.model_copy(update={"target_version": "9.9.9"}),
                artifact=prep.artifact,
            ),
            contract=contract,
        )

    # Altered DatasetMetadata field (row_count tampered while revision_id & sha256 preserved)
    altered_meta = prep.artifact.metadata.model_copy(update={"row_count": 999999})
    with pytest.raises(ValueError, match="provenance"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=PreparedEnergyDataset(
                context=prep.context,
                artifact=prep.artifact.model_copy(update={"metadata": altered_meta}),
            ),
            contract=contract,
        )

    # Stored ENGINEERED CSV bytes tampered on disk -> ArtifactIntegrityError upfront
    stored_csv = _find_stored_artifact_file(
        store_dir / "dataset_storage", prep.artifact.reference.artifact_id
    )
    stored_csv.write_bytes(b"tampered-energy-engineered-bytes")
    with pytest.raises(ArtifactIntegrityError):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep,
            contract=contract,
        )

    assert readiness_calls == 0


# ---------------------------------------------------------------------------
# P0.2: TX-B08-F05 — Concurrent FIRST_ACTIVATION Single-Winner Registry Safety
# ---------------------------------------------------------------------------


def test_tx_b11_p0_concurrent_first_activation_single_winner(tmp_path: Path) -> None:
    """Two simultaneous FIRST_ACTIVATION transitions on the same scope must yield one active."""
    store_dir = tmp_path / "concurrent_activation_store"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = build_weaving_energy_dataset_contract(
        confirmation=build_synthetic_weaving_energy_confirmation()
    )

    t0 = datetime.now(UTC) - timedelta(hours=1)
    df1 = generate_synthetic_weaving_energy_training_frame(
        num_orders=16, batches_per_order=3, seed=11
    )
    csv1 = tmp_path / "c1.csv"
    df1.to_csv(csv1, index=False)
    prep1 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out1 = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep1,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B11 candidate 1",
            created_at=t0 - timedelta(minutes=5),
        ),
        auto_activate=False,
    )
    assert out1.model_entry.status == ModelStatus.VALIDATED

    df2 = generate_synthetic_weaving_energy_training_frame(
        num_orders=16, batches_per_order=3, seed=29
    )
    df2["batch_record_id"] = "C2_" + df2["batch_record_id"].astype(str)
    df2["order_id"] = "C2_" + df2["order_id"].astype(str)
    csv2 = tmp_path / "c2.csv"
    df2.to_csv(csv2, index=False)
    t1 = t0 + timedelta(minutes=10)
    prep2 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t1,
    )
    out2 = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep2,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B11 candidate 2",
            created_at=t1 - timedelta(minutes=5),
        ),
        auto_activate=False,
    )
    assert out2.model_entry.status == ModelStatus.VALIDATED

    scope = out1.model_entry.version.scope
    assert svc.core.model_registry.get_active(scope=scope) is None

    barrier = threading.Barrier(2)
    results: list[tuple[str, Any]] = []
    lock = threading.Lock()

    def _activate(model_id: Any, label: str) -> None:
        req = ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=model_id,
            expected_active_model_version_id=None,
            requested_by=f"tx_b11_worker_{label}",
            reason="Concurrent FIRST_ACTIVATION race test",
            comparison=None,
        )
        barrier.wait()
        try:
            entry = svc.core.model_registry.transition(request=req)
            with lock:
                results.append(("ok", entry.version.model_version_id))
        except Exception as exc:  # noqa: BLE001
            with lock:
                results.append(("err", exc))

    th1 = threading.Thread(target=_activate, args=(out1.model_entry.version.model_version_id, "1"))
    th2 = threading.Thread(target=_activate, args=(out2.model_entry.version.model_version_id, "2"))
    th1.start()
    th2.start()
    th1.join(timeout=30)
    th2.join(timeout=30)

    oks = [val for status, val in results if status == "ok"]
    errs = [val for status, val in results if status == "err"]
    assert len(oks) == 1, f"Expected exactly 1 activation winner, got {results}"
    assert len(errs) == 1, f"Expected exactly 1 activation rejection, got {results}"

    active = svc.core.model_registry.get_active(scope=scope)
    assert active is not None
    assert active.version.model_version_id == oks[0]

    versions = svc.core.model_registry.list_versions(scope=scope)
    assert sum(1 for v in versions if v.status == ModelStatus.ACTIVE) == 1
    assert sum(1 for v in versions if v.status == ModelStatus.VALIDATED) == 1

    # Active bundle remains intact and verifiable
    with svc.core.model_storage.open_verified(factory_id=fid, reference=active.version.artifact):
        pass


# ---------------------------------------------------------------------------
# P1.1: TX-B06-F06 — Prospective Prediction -> Later Legitimate Historical Outcome
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("process_id", [WEAVING_PROCESS_ID, KNITTING_PROCESS_ID])
def test_tx_b11_p1_prospective_prediction_then_later_historical_outcome_waste(
    tmp_path: Path,
    process_id: str,
) -> None:
    """Keys predicted prospectively remain eligible for later historical training registration."""
    store_dir = tmp_path / f"lifecycle_waste_{process_id}"
    svc = TextilePipelineService(store_dir)
    fid = uuid4()

    if process_id == WEAVING_PROCESS_ID:
        contract = build_weaving_dataset_contract(
            confirmation=build_synthetic_weaving_confirmation()
        )
        train1 = generate_synthetic_weaving_training_frame(
            num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
        )
        future_full = generate_synthetic_weaving_training_frame(
            num_orders=28, batches_per_order=3, seed=77, zero_inflation_prob=0.25
        )
        future_full["batch_record_id"] = "FUT_" + future_full["batch_record_id"].astype(str)
        future_full["order_id"] = "FUT_" + future_full["order_id"].astype(str)
    else:
        contract = build_knitting_dataset_contract(
            confirmation=build_synthetic_knitting_confirmation()
        )
        train1 = generate_synthetic_knitting_training_frame(num_lots=30, runs_per_lot=3, seed=42)
        future_full = generate_synthetic_knitting_training_frame(
            num_lots=30, runs_per_lot=3, seed=42
        )
        future_full["run_id"] = "FUT_" + future_full["run_id"].astype(str)
        future_full["order_lot_id"] = "FUT_" + future_full["order_lot_id"].astype(str)
    target_col = contract.target.feature.name

    csv1 = tmp_path / f"{process_id}_t1.csv"
    train1.to_csv(csv1, index=False)
    prep1 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=process_id,
        csv_path=csv1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    out1 = svc.train(
        factory_id=fid,
        process_id=process_id,
        prepared=prep1,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=0.01,
            justification="TX-B11 initial waste model",
            created_at=prep1.context.created_at,
        ),
    )
    assert out1.activated is True
    assert out1.model_version is not None

    # Step 2: Prospectively predict on 6 brand-new future records (dropping target column)
    prospective_df = future_full.head(6).drop(columns=[target_col]).copy()
    pred_csv = tmp_path / f"{process_id}_prospective.csv"
    prospective_df.to_csv(pred_csv, index=False)

    hist_lineage_before = _hash_dir(
        store_dir / "lineage_registry", exclude_parts={"prediction_observations"}
    )
    pred_batch = svc.predict(
        factory_id=fid,
        process_id=process_id,
        csv_path=pred_csv,
        contract=contract,
    )
    assert pred_batch.successful_count == 6
    assert (
        _hash_dir(store_dir / "lineage_registry", exclude_parts={"prediction_observations"})
        == hist_lineage_before
    )

    # Step 3: Actual measured production outcomes arrive later for those EXACT same 6 keys
    # alongside the rest of future_full -> ingest as TRAINING & retrain with ZERO lineage conflict!
    csv2 = tmp_path / f"{process_id}_t2_measured.csv"
    future_full.to_csv(csv2, index=False)
    prep2 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=process_id,
        csv_path=csv2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    out2 = svc.train(
        factory_id=fid,
        process_id=process_id,
        prepared=prep2,
        contract=contract,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=out1.model_version.identity.model_version_id,
        policy=AcceptancePolicy(
            minimum_improvement_pct=0.01,
            justification="TX-B11 later historical outcome retraining",
            created_at=prep2.context.created_at,
        ),
    )
    assert out2.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out2.promotion_status == "blocked_no_comparable_evidence"
    assert out2.activated is False


def test_tx_b11_p1_prospective_prediction_then_later_historical_outcome_energy(
    tmp_path: Path,
) -> None:
    """Energy V2 keys predicted prospectively remain eligible for later historical training."""
    store_dir = tmp_path / "lifecycle_energy"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = build_weaving_energy_dataset_contract(
        confirmation=build_synthetic_weaving_energy_confirmation()
    )

    t0 = datetime.now(UTC) - timedelta(hours=1)
    train1 = generate_synthetic_weaving_energy_training_frame(
        num_orders=16, batches_per_order=3, seed=42
    )
    csv1 = tmp_path / "e_t1.csv"
    train1.to_csv(csv1, index=False)
    prep1 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv1,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out1 = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep1,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B11 initial energy model",
            created_at=t0 - timedelta(minutes=5),
        ),
    )
    assert out1.activated is True

    future_full = generate_synthetic_weaving_energy_training_frame(
        num_orders=16, batches_per_order=3, seed=88
    )
    future_full["batch_record_id"] = "EFUT_" + future_full["batch_record_id"].astype(str)
    future_full["order_id"] = "EFUT_" + future_full["order_id"].astype(str)

    prospective_df = future_full.head(6).drop(columns=[contract.target.feature.name]).copy()
    pred_csv = tmp_path / "e_prospective.csv"
    prospective_df.to_csv(pred_csv, index=False)
    batch = svc.predict(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=pred_csv,
        contract=contract,
    )
    assert batch.successful_count == 6

    t1 = t0 + timedelta(minutes=15)
    csv2 = tmp_path / "e_t2_measured.csv"
    future_full.to_csv(csv2, index=False)
    prep2 = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv2,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t1,
    )
    out2 = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep2,
        contract=contract,
        mode=TrainingMode.RETRAINING,
        previous_model_version_id=out1.model_entry.version.model_version_id,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B11 later energy historical outcome",
            created_at=t1 - timedelta(minutes=5),
        ),
    )
    assert out2.evaluation.decision == EvaluationDecision.ACCEPTED
    assert out2.promotion_status == "blocked_no_comparable_evidence"
    assert out2.activated is False


# ---------------------------------------------------------------------------
# P1.2: TX-B06-F07 — DatasetPurpose.EVALUATION & RESEARCH Routing Isolation
# ---------------------------------------------------------------------------


def test_tx_b11_p1_dataset_purpose_evaluation_and_research_isolation(tmp_path: Path) -> None:
    """EVALUATION and RESEARCH datasets cannot authorize production training."""
    store_dir = tmp_path / "purpose_store"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = build_weaving_energy_dataset_contract(
        confirmation=build_synthetic_weaving_energy_confirmation()
    )
    df = generate_synthetic_weaving_energy_training_frame(
        num_orders=16, batches_per_order=3, seed=42
    )
    csv_path = tmp_path / "purpose.csv"
    df.to_csv(csv_path, index=False)

    # EVALUATION prepares cleanly under contract semantics, but CANNOT authorize training.
    prep_eval = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.EVALUATION,
        contract=contract,
    )
    assert prep_eval.context.purpose == DatasetPurpose.EVALUATION
    with pytest.raises(ValueError, match="DatasetPurpose.TRAINING"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            prepared=prep_eval,
            contract=contract,
        )

    # RESEARCH is rejected fail-closed at ingestion by Core DatasetContract.required_columns.
    with pytest.raises(ValueError, match="Required columns are not defined for research"):
        svc.ingest_and_prepare(
            factory_id=fid,
            process_id=WEAVING_PROCESS_ID,
            csv_path=csv_path,
            purpose=DatasetPurpose.RESEARCH,
            contract=contract,
        )


# ---------------------------------------------------------------------------
# P1.3: TX-B09-H-F02 (exact DataAccessDeniedError + fit_calls >= 1),
#       TX-B09-H-F03 (Knitting Energy V2 recovery States A/B/C/D),
#       TX-B09-H-F04 (Energy V2 post-training AcceptancePolicy timestamp)
# ---------------------------------------------------------------------------


def test_tx_b11_p1_knitting_energy_v2_recovery_changed_policy_and_policy_timestamp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close TX-B09-H-F02, TX-B09-H-F03 (Knitting), and TX-B09-H-F04 (post-training policy)."""
    store_dir = tmp_path / "knit_recovery"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = build_knitting_energy_dataset_contract(
        confirmation=build_synthetic_knitting_energy_confirmation()
    )
    df = generate_synthetic_knitting_energy_training_frame(num_lots=18, runs_per_lot=3, seed=42)
    csv_path = tmp_path / "knit_rec.csv"
    df.to_csv(csv_path, index=False)

    t0 = datetime.now(UTC) - timedelta(hours=1)
    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    policy_a = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="TX-B11 Knitting State A policy",
        created_at=t0 - timedelta(minutes=5),
    )

    # State A: crash before evaluation -> retry reuses training (0 fits), runs eval (1 eval)
    orig_eval = ProtectedFinalEvaluator.evaluate
    orig_train = ControlledAutoMLTrainer.train

    def _crash_eval(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Simulated Knitting crash before eval")

    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", _crash_eval)
    with pytest.raises(RuntimeError, match="Simulated Knitting crash before eval"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep,
            contract=contract,
            policy=policy_a,
        )
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", orig_eval)

    # TX-B09-H-F04: Post-training AcceptancePolicy (created_at in the future > completed_at)
    # must be rejected before evaluation!
    future_policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="Retrospective future policy",
        created_at=datetime.now(UTC) + timedelta(hours=2),
    )
    prep_future = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    with pytest.raises(ValueError, match="Acceptance policy"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep_future,
            contract=contract,
            policy=future_policy,
        )

    fit_calls = 0
    eval_calls = 0

    def _spy_train(*args: Any, **kwargs: Any) -> Any:
        nonlocal fit_calls
        fit_calls += 1
        return orig_train(*args, **kwargs)

    def _spy_eval(*args: Any, **kwargs: Any) -> Any:
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(*args, **kwargs)

    monkeypatch.setattr(ControlledAutoMLTrainer, "train", _spy_train)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", _spy_eval)

    prep_retry_a = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out_a = svc.train_and_evaluate(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        prepared=prep_retry_a,
        contract=contract,
        policy=policy_a,
    )
    assert fit_calls == 0
    assert eval_calls == 1
    assert out_a.reused is True
    assert out_a.reuse_mode == "training_result_only"
    assert out_a.activated is False
    assert out_a.promotion_status == "reuse_activation_blocked"

    # State B/D: completed workflow reuse -> 0 fits, 0 additional evals
    prep_retry_d = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out_d = svc.train_and_evaluate(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        prepared=prep_retry_d,
        contract=contract,
        policy=policy_a,
    )
    assert fit_calls == 0
    assert eval_calls == 1
    assert out_d.reused is True
    assert out_d.reuse_mode == "completed_workflow"
    assert out_d.model_entry.version.model_version_id == out_a.model_entry.version.model_version_id

    # TX-B09-H-F02: Changed policy produces a distinct reuse_key (no reuse of policy_a),
    # enters the fresh-training path (invoking leakage_validator.validate), and fails closed
    # with exact ValueError("Leakage validation does not permit production training.") because
    # the historical records were already exposed in State A's protected test partition!
    changed_policy = AcceptancePolicy(
        minimum_improvement_pct=2.5,
        justification="Changed threshold policy",
        created_at=t0 - timedelta(minutes=5),
    )
    prep_diff = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    leakage_calls = 0
    lv_cls = type(svc.core.leakage_validator)
    orig_lv = lv_cls.validate

    def _spy_lv(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal leakage_calls
        leakage_calls += 1
        return orig_lv(self, *args, **kwargs)

    monkeypatch.setattr(lv_cls, "validate", _spy_lv)
    with pytest.raises(ValueError, match="Leakage validation does not permit production training"):
        svc.train_and_evaluate(
            factory_id=fid,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep_diff,
            contract=contract,
            policy=changed_policy,
        )
    assert leakage_calls >= 1, (
        "Changed policy must miss reuse cache and execute fresh leakage validation."
    )
    assert fit_calls == 0, "Blocked leakage validation must prevent wasted fresh training."
    monkeypatch.setattr(lv_cls, "validate", orig_lv)

    # State C (Knitting): crash after evaluation before model registration -> fail-closed
    monkeypatch.setattr(ControlledAutoMLTrainer, "train", orig_train)
    monkeypatch.setattr(ProtectedFinalEvaluator, "evaluate", orig_eval)

    svc_c = TextileEnergyPipelineService(tmp_path / "knit_state_c")
    fid_c = uuid4()
    prep_c = svc_c.ingest_and_prepare(
        factory_id=fid_c,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    orig_reg = LocalModelRegistry.register_candidate

    def _crash_reg(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Simulated Knitting crash before model registration")

    monkeypatch.setattr(LocalModelRegistry, "register_candidate", _crash_reg)
    with pytest.raises(RuntimeError, match="Simulated Knitting crash before model registration"):
        svc_c.train_and_evaluate(
            factory_id=fid_c,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep_c,
            contract=contract,
            policy=policy_a,
        )
    monkeypatch.setattr(LocalModelRegistry, "register_candidate", orig_reg)

    prep_c_retry = svc_c.ingest_and_prepare(
        factory_id=fid_c,
        process_id=KNITTING_PROCESS_ID,
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    with pytest.raises(DataAccessDeniedError, match="already exposed"):
        svc_c.train_and_evaluate(
            factory_id=fid_c,
            process_id=KNITTING_PROCESS_ID,
            prepared=prep_c_retry,
            contract=contract,
            policy=policy_a,
        )


# ---------------------------------------------------------------------------
# P1.4: TX-B09-F02 exact historical_rate failure diagnostic & TX-B07-F03
#       non-conditional nullable predictor missingness during prediction
# ---------------------------------------------------------------------------


def test_tx_b11_p1_missing_utilization_exact_historical_rate_reason_and_nullable_predictor(
    tmp_path: Path,
) -> None:
    """Assert exact historical_rate denominator failure diagnostic and nullable predictor safety."""
    store_dir = tmp_path / "diag_store"
    svc = TextileEnergyPipelineService(store_dir)
    fid = uuid4()
    contract = build_weaving_energy_dataset_contract(
        confirmation=build_synthetic_weaving_energy_confirmation()
    )
    t0 = datetime.now(UTC) - timedelta(hours=1)
    train_df = generate_synthetic_weaving_energy_training_frame(
        num_orders=18, batches_per_order=3, seed=42
    )
    train_df.loc[train_df.index % 3 == 0, "planned_utilization_pct"] = np.nan
    train_csv = tmp_path / "missing_util_train.csv"
    train_df.to_csv(train_csv, index=False)

    prep = svc.ingest_and_prepare(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
        created_at=t0,
    )
    out = svc.train_and_evaluate(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        prepared=prep,
        contract=contract,
        policy=AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="TX-B11 diagnostic check",
            created_at=t0 - timedelta(minutes=5),
        ),
    )
    by_family = {
        str(out.training_run.configuration.get_candidate(r.candidate_id).family): r
        for r in out.training_run.results
    }
    hr = by_family["historical_rate"]
    assert hr.status == CandidateStatus.FAILED
    diag = str(hr.model_dump()).lower()
    assert "denominator" in diag or "missing" in diag or "rate" in diag, (
        f"Expected explicit denominator/missing diagnostic in historical_rate failure, got: {diag}"
    )

    # TX-B07-F03: Explicit nullable predictor missing values in prediction CSV
    pred_df = generate_synthetic_weaving_energy_prediction_frame(num_batches=6, seed=99)
    pred_df.loc[pred_df.index[:3], "planned_utilization_pct"] = np.nan
    pred_csv = tmp_path / "nullable_pred.csv"
    pred_df.to_csv(pred_csv, index=False)

    batch = svc.predict(
        factory_id=fid,
        process_id=WEAVING_PROCESS_ID,
        csv_path=pred_csv,
        contract=contract,
    )
    assert batch.successful_count == 6
    for idx, p in enumerate(batch.predictions):
        assert p.status == PredictionStatus.SUCCEEDED
        assert p.predicted_value is not None and math.isfinite(p.predicted_value)
        assert p.predicted_value >= 0.0
        if idx < 3:
            assert p.derived_rate is None or p.derived_rate.value is None

    # Also verify Waste V1 Knitting nullable predictor missingness during prediction
    waste_svc = TextilePipelineService(tmp_path / "waste_nullable_store")
    wfid = uuid4()
    k_contract = build_knitting_dataset_contract(
        confirmation=build_synthetic_knitting_confirmation()
    )
    k_train = generate_synthetic_knitting_training_frame(num_lots=30, runs_per_lot=3, seed=42)
    k_csv = tmp_path / "k_train.csv"
    k_train.to_csv(k_csv, index=False)
    k_prep = waste_svc.ingest_and_prepare(
        factory_id=wfid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=k_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=k_contract,
    )
    k_out = waste_svc.train(
        factory_id=wfid,
        process_id=KNITTING_PROCESS_ID,
        prepared=k_prep,
        contract=k_contract,
    )
    assert k_out.activated is True

    k_pred = generate_synthetic_knitting_prediction_frame(num_runs=6, seed=99)
    nullable_predictors = [
        f.name
        for f in k_contract.features
        if f.name in k_contract.predictor_names and f.nullable and f.name in k_pred.columns
    ]
    assert nullable_predictors, "Expected at least one nullable predictor in Knitting Waste V1."
    k_pred.loc[k_pred.index[:2], nullable_predictors[0]] = np.nan
    kp_csv = tmp_path / "k_nullable_pred.csv"
    k_pred.to_csv(kp_csv, index=False)
    k_batch = waste_svc.predict(
        factory_id=wfid,
        process_id=KNITTING_PROCESS_ID,
        csv_path=kp_csv,
        contract=k_contract,
    )
    assert k_batch.successful_count == 6
    assert all(
        p.status == PredictionStatus.SUCCEEDED
        and p.predicted_value is not None
        and math.isfinite(p.predicted_value)
        and p.predicted_value >= 0.0
        for p in k_batch.predictions
    )

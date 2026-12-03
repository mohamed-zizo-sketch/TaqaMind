"""Exercise ordinary Textile authority in independent synthetic scopes."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import AcceptancePolicy, EvaluationDecision, TrainingMode
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.dataset_registry import RegistryConflictError, RegistryNotFoundError
from taqamind.core.interfaces.storage import ArtifactIntegrityError
from taqamind.core.prediction import prediction_engine
from taqamind.domains.textile.config import build_default_training_configuration
from taqamind.domains.textile.knitting import generate_synthetic_knitting_training_frame
from taqamind.domains.textile.pipeline import TextilePipelineService, resolve_process_spec
from taqamind.domains.textile.weaving import generate_synthetic_weaving_training_frame


def test_independently_active_textile_scopes_keep_training_and_prediction_authority_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = TextilePipelineService(tmp_path / "state")
    registry = service.stores.model_registry
    factory_a, factory_b = uuid4(), uuid4()
    config = build_default_training_configuration(include_heavy=False)
    policy = AcceptancePolicy(
        minimum_improvement_pct=0.5, justification="Authorized Textile scope regression"
    )
    scope_inputs = {
        "local": ("weaving", factory_a),
        "other_factory": ("weaving", factory_b),
        "other_process": ("knitting", factory_a),
    }

    def inputs(process: str, tag: str, seed: int):
        _, _, contract, _ = resolve_process_spec(process, use_synthetic_confirmation=True)
        if process == "weaving":
            frame = generate_synthetic_weaving_training_frame(
                num_orders=28, batches_per_order=3, seed=seed, zero_inflation_prob=0.25
            )
        else:
            frame = generate_synthetic_knitting_training_frame(
                num_lots=36, runs_per_lot=3, seed=seed, zero_inflation_prob=0.15
            )
        for column in (*contract.business_keys, *contract.grouping_columns):
            frame[column] = tag + frame[column].astype(str)
        training = tmp_path / f"{tag}-training.csv"
        forecast = tmp_path / f"{tag}-forecast.csv"
        frame.to_csv(training, index=False)
        frame.head(6).drop(columns=[contract.target.feature.name]).to_csv(forecast, index=False)
        return contract, training, forecast

    versions = {}
    for name, (process, factory) in scope_inputs.items():
        contract, training, _ = inputs(process, name, 42)
        prepared = service.ingest_and_prepare(
            factory_id=factory,
            process_id=process,
            csv_path=training,
            purpose=DatasetPurpose.TRAINING,
            contract=contract,
        )
        outcome = service.train(
            factory_id=factory,
            process_id=process,
            prepared=prepared,
            contract=contract,
            training_config=config,
            policy=policy,
        )
        assert outcome.evaluation.decision == EvaluationDecision.ACCEPTED and outcome.activated
        versions[name] = outcome.model_version
        assert registry.get_active_snapshot(scope=outcome.model_version.scope).entry.version == (
            outcome.model_version
        )
    assert len({version.model_version_id for version in versions.values()}) == 3

    def registry_state():
        return {
            name: (
                registry.get_active_snapshot(scope=version.scope),
                registry.list_versions(scope=version.scope),
                registry.list_transitions(scope=version.scope),
            )
            for name, version in versions.items()
        }

    original = registry_state()
    contract, training, _ = inputs("weaving", "local_challenger", 77)
    prepared = service.ingest_and_prepare(
        factory_id=factory_a,
        process_id="weaving",
        csv_path=training,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )

    def retrain(previous: UUID):
        return service.train(
            factory_id=factory_a,
            process_id="weaving",
            prepared=prepared,
            contract=contract,
            training_config=config,
            policy=policy,
            mode=TrainingMode.RETRAINING,
            previous_model_version_id=previous,
        )

    with patch.object(service.stores.trainer, "train", autospec=True) as trainer:
        for name in ("other_factory", "other_process"):
            previous = versions[name]
            with pytest.raises(RegistryNotFoundError):
                registry.get(
                    scope=versions["local"].scope, model_version_id=previous.model_version_id
                )
            with pytest.raises(RegistryConflictError, match="current active predecessor"):
                retrain(previous.model_version_id)
            assert registry_state() == original
        trainer.assert_not_called()

    accepted_predecessor = versions["local"].model_version_id
    result = retrain(accepted_predecessor)
    assert result.model_version.previous_model_version_id == accepted_predecessor
    assert not result.activated and result.evaluation.evidence is not None
    after_own_training = registry_state()
    for name in versions:
        active, entries, transitions = after_own_training[name]
        prior_active, prior_entries, prior_transitions = original[name]
        assert active == prior_active and transitions == prior_transitions
        assert len(entries) == len(prior_entries) + (name == "local")

    calls = []
    verify = prediction_engine.read_verified_model_payload

    def observe_payload(stream, *, reference):
        payload = verify(stream, reference=reference)
        assert len(payload) == reference.size_bytes
        assert calculate_bytes_sha256(payload) == reference.content_sha256
        calls.append(reference)
        return payload

    monkeypatch.setattr(prediction_engine, "read_verified_model_payload", observe_payload)
    forecasts = []
    for name, (process, factory) in scope_inputs.items():
        contract, _, forecast = inputs(process, f"{name}_future", 81)
        options = dict(factory_id=factory, process_id=process, contract=contract, csv_path=forecast)
        prediction = service.predict(**options)
        assert prediction.model.model_version_id == versions[name].model_version_id
        assert prediction.successful_count == 6
        forecasts.append(options)
    assert calls == [version.artifact for version in versions.values()]
    assert registry_state() == after_own_training

    def reject_snapshot(stream, *, reference):
        raise ArtifactIntegrityError("Injected integrity-check failure.")

    def unexpected_consumer(*args, **kwargs):
        pytest.fail("Rejected payload reached decoding, scoring or observation publication.")

    with monkeypatch.context() as failure:
        failure.setattr(prediction_engine, "read_verified_model_payload", reject_snapshot)
        failure.setattr(prediction_engine, "pickle", SimpleNamespace(loads=unexpected_consumer))
        failure.setattr(prediction_engine, "bundle_prediction", unexpected_consumer)
        failure.setattr(
            service.stores.lineage_registry, "register_prediction_observations", unexpected_consumer
        )
        with pytest.raises(ArtifactIntegrityError, match="Injected integrity-check failure"):
            service.predict(**forecasts[0])
    assert registry_state() == after_own_training
    print(
        "active_scopes=3 cross_factory_denials=1 cross_process_denials=1 "
        "unexpected_training=0 legitimate_retraining=1 legitimate_predictions=3 "
        "rejected_payload_consumer_calls=0"
    )

"""Windows-spawn fixtures that exercise the same worker boundary as production."""

import json
from time import sleep
from unittest.mock import patch


def guarded_worker(folder, inputs, request, *, fault=None):
    from taqamind.core.automl._candidate_worker import candidate_worker
    from taqamind.core.automl.candidate_preprocessing import (
        CandidatePreprocessor,
        PreprocessingError,
    )
    from taqamind.core.automl.trainer import ControlledAutoMLTrainer, pickle
    from taqamind.core.contracts.dataset import DatasetContract
    from taqamind.core.interfaces.training import ModelFamily

    expected = DatasetContract.model_validate_json(request["contract"])
    fit = CandidatePreprocessor._fit_validated
    build = ControlledAutoMLTrainer._build_estimator
    dump = pickle.dump

    def check_train_only(frame, **kwargs):
        assert tuple(frame.columns) == tuple(expected.predictor_names)
        assert len(frame) == request["train_rows"]
        assert "test" not in request and not list(inputs.glob("*test*"))
        if fault == "forest_guard" and kwargs["family"] == ModelFamily.RANDOM_FOREST:
            kwargs["allocation_limit_bytes"] = 1
        return fit(frame, **kwargs)

    def build_with_fault(**kwargs):
        family = kwargs["candidate"].requested.family
        if family == ModelFamily.XGBOOST and fault == "import_error":
            raise ImportError("synthetic estimator initialization")
        estimator = build(**kwargs)
        if family == ModelFamily.DUMMY_REGRESSOR and fault in {"fit", "predict"}:

            def fail(*args, **kwargs):
                raise PreprocessingError("Synthetic candidate failure")

            setattr(estimator, fault, fail)
        return estimator

    def dump_with_fault(bundle, stream):
        if fault == "serialization" and bundle["family"] == "dummy_regressor":
            raise PreprocessingError("Synthetic serialization budget rejection")
        dump(bundle, stream)

    with (
        patch.object(CandidatePreprocessor, "_fit_validated", check_train_only),
        patch.object(ControlledAutoMLTrainer, "_build_estimator", staticmethod(build_with_fault)),
        patch.object(pickle, "dump", dump_with_fault),
    ):
        candidate_worker(folder, inputs, request)


def hold_worker(folder, inputs, request):
    if request.get("ready", False):
        (folder / "ready").touch()
    sleep(30)


def malformed_worker(folder, inputs, request):
    (folder / "ready").touch()
    (folder / "completion.json").write_bytes(b"not JSON")


def crash_worker(folder, inputs, request):
    raise SystemExit(9)


def memory_worker(folder, inputs, request):
    (folder / "ready").touch()
    touched = bytearray(24 * 1024**2)
    touched[::4096] = b"x" * (len(touched) // 4096)
    sleep(30)


def rejected_protocol_worker(folder, inputs, request, *, fault):
    from taqamind.core.automl._candidate_worker import MAX_MESSAGE_BYTES

    (folder / "ready").touch()
    path = folder / "completion.json"
    if fault == "oversized":
        path.write_bytes(b"x" * (MAX_MESSAGE_BYTES + 1))
        return
    payload = {
        "version": 1,
        "run": request["run"],
        "candidate_id": request["candidate_id"],
        "status": "failed",
        "family": "dummy_regressor",
        "bundle_version": 1,
        "profile": "dummy",
        "preprocessing_version": 2,
        "phases": {},
        "native_pools": [],
        "reason": "CANDIDATE_TRAINING_FAILED",
        "error_type": "ValueError",
    }
    if fault == "wrong_identity":
        payload["candidate_id"] = "bafac775-76fe-4402-b4b3-164b0dd3ec34"
    elif fault == "duplicate":
        (folder / "completion.tmp").write_bytes(b"duplicate")
    elif fault == "no_completion":
        return
    path.write_text(json.dumps(payload), encoding="utf-8")

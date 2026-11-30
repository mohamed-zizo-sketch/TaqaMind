"""Importable spawn entry point. All files belong to the current run staging area."""

import json
import os
from hashlib import sha256
from pathlib import Path
from time import monotonic

PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 64 * 1024


def write_completion(folder: Path, payload: dict) -> None:
    body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    if len(body) > MAX_MESSAGE_BYTES:
        raise ValueError("Candidate worker completion exceeds protocol limit")
    pending = folder / "completion.tmp"
    with pending.open("xb") as sink:
        sink.write(body)
    pending.rename(folder / "completion.json")


def candidate_worker(folder: Path, input_folder: Path, request: dict) -> None:
    # A Windows spawn main module may already have initialized native runtimes.
    # threadpool_limits below also caps supported runtimes loaded before this entry.
    for name in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "BLIS_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[name] = "1"

    from threadpoolctl import threadpool_info, threadpool_limits

    from taqamind.core.automl._candidate_transport import read_partition
    from taqamind.core.automl.candidate_preprocessing import preprocessing_identity
    from taqamind.core.automl.trainer import ControlledAutoMLTrainer, _BoundedBundleBuffer
    from taqamind.core.contracts.dataset import DatasetContract
    from taqamind.core.interfaces.execution_policy import resolve_candidate
    from taqamind.core.interfaces.training import (
        CandidateConfiguration,
        ModelFamily,
        RegressionMetric,
    )

    candidate = CandidateConfiguration.model_validate_json(request["candidate"])
    contract = DatasetContract.model_validate_json(request["contract"])
    effective = resolve_candidate(candidate)
    limit = request["limit"]
    phases = {}
    payload = {
        "version": PROTOCOL_VERSION,
        "run": request["run"],
        "candidate_id": str(candidate.candidate_id),
        "bundle_version": 1,
        "family": candidate.family.value,
        "profile": preprocessing_identity()["profiles"][candidate.family.value],
        "preprocessing_version": preprocessing_identity()["version"],
        "phases": phases,
    }

    xgb_regressor = None
    if candidate.family == ModelFamily.XGBOOST:
        try:
            from xgboost import XGBRegressor
        except ImportError:
            (folder / "ready").touch(exist_ok=False)
            write_completion(
                folder,
                {
                    **payload,
                    "status": "infrastructure_error",
                    "native_pools": [],
                    "error_type": "ImportError",
                },
            )
            return
        xgb_regressor = XGBRegressor

    with threadpool_limits(limits=1):
        payload["native_pools"] = [
            [record["prefix"], record["num_threads"]]
            for record in threadpool_info()
            if record["num_threads"] is not None
        ]
        (folder / "ready").touch(exist_ok=False)
        then = monotonic()
        train, y_train = read_partition(
            input_folder / "train.jsonl",
            request["train"],
            contract,
            byte_limit=limit,
            partition="train",
            expected_rows=request["train_rows"],
        )
        validation, y_val = read_partition(
            input_folder / "validation.jsonl",
            request["validation"],
            contract,
            byte_limit=limit,
            partition="validation",
            expected_rows=request["validation_rows"],
        )
        phases["transport_read"] = monotonic() - then
        with _BoundedBundleBuffer(limit) as bundle:
            try:
                metrics = ControlledAutoMLTrainer._fit_candidate(
                    candidate=effective,
                    contract=contract,
                    random_seed=request["seed"],
                    metrics=tuple(RegressionMetric(value) for value in request["metrics"]),
                    train_inputs=train,
                    val_inputs=validation,
                    y_train=y_train,
                    y_val=y_val,
                    stream=bundle,
                    xgb_regressor=xgb_regressor,
                    phases=phases,
                )
            except ImportError:
                payload.update(status="infrastructure_error", error_type="ImportError")
            except (ValueError, ArithmeticError) as exc:
                payload.update(
                    status="failed",
                    reason="CANDIDATE_TRAINING_FAILED",
                    error_type=(
                        "PreprocessingAllocation"
                        if "allocation estimate " in str(exc)
                        else type(exc).__name__
                    ),
                )
            else:
                then = monotonic()
                with bundle.getbuffer() as data, (folder / "bundle").open("xb") as sink:
                    sink.write(data)
                    payload.update(
                        status="succeeded",
                        size=len(data),
                        digest=sha256(data).hexdigest(),
                        validation_rows=len(y_val),
                        metrics=[item.model_dump(mode="json") for item in metrics],
                    )
                phases["bundle_stage"] = monotonic() - then
        write_completion(folder, payload)

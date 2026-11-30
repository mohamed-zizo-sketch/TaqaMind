"""Windows synthetic protected-evaluation benchmark and fault probes."""

import argparse
import csv
import pickle
import tempfile
import tracemalloc
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event, Thread
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import psutil
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits

from scripts.benchmark_wp05_preprocessing import make_input
from taqamind.core.automl.candidate_preprocessing import (
    PREPROCESSING_VERSION,
    CandidatePreprocessor,
    _validate_predictors,
    predictor_schema,
)
from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator
from taqamind.core.interfaces.candidates import CandidateModelReference
from taqamind.core.interfaces.storage import ArtifactIntegrityError
from taqamind.core.interfaces.training import ModelFamily, RegressionMetric
from taqamind.core.registry.artifact_storage import LocalModelArtifactStorage
from tests.core.test_wp05_review_remediation import _bundle
from tests.core.wp07_fixtures import prepared_evaluation

_METRICS = (RegressionMetric.MAE, RegressionMetric.WAPE, RegressionMetric.R2)
_LIMIT = 64 * 1024**2


@contextmanager
def sampled_rss(evidence):
    process = psutil.Process()
    peak = process.memory_info().rss
    evidence["start_rss_bytes"] = peak
    stop = Event()

    def sample():
        nonlocal peak
        while not stop.wait(0.005):
            peak = max(peak, process.memory_info().rss)

    thread = Thread(target=sample)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        evidence["peak_rss_bytes"] = max(peak, process.memory_info().rss)


def instrument(stack, evidence, owner, name, stage):
    original = getattr(owner, name)

    def timed(*args, **kwargs):
        start = perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            evidence[f"{stage}_s"] = evidence.get(f"{stage}_s", 0) + perf_counter() - start
            evidence[f"{stage}_calls"] = evidence.get(f"{stage}_calls", 0) + 1

    stack.enter_context(patch.object(owner, name, timed))


def scale_fixture(folder, rows, profile):
    contract, frame, target, _ = make_input(rows + 1000, profile)
    storage = LocalModelArtifactStorage(folder)
    factory, execution = uuid4(), uuid4()
    references = []
    for family, estimator in (
        (ModelFamily.DUMMY_REGRESSOR, DummyRegressor(strategy="median")),
        (ModelFamily.RIDGE, Ridge(solver="lsqr", random_state=7)),
        (ModelFamily.RIDGE, Ridge(alpha=2.0, solver="lsqr", random_state=7)),
    ):
        train = frame.iloc[:1000]
        processor = CandidatePreprocessor.fit(
            train,
            family=family,
            contract=contract,
            allocation_limit_bytes=_LIMIT,
        )
        estimator.fit(processor.transform(train), target[:1000])
        payload = pickle.dumps(_bundle(processor, estimator, contract))
        ref = CandidateModelReference(
            artifact_id=uuid4(),
            factory_id=factory,
            execution_id=execution,
            candidate_id=uuid4(),
            size_bytes=len(payload),
            content_sha256=sha256(payload).hexdigest(),
        )
        storage.put(factory_id=factory, reference=ref, stream=BytesIO(payload))
        references.append((family, ref))
    evaluator = ProtectedFinalEvaluator(
        contract=contract,
        evaluation_registry=None,
        test_data_provider=None,
        model_storage=storage,
    )
    return evaluator, frame.iloc[1000:], target[1000:], references, predictor_schema(contract)


def verified_scoring(folder, rows, profile, repetitions):
    evaluator, frame, y, references, schema = scale_fixture(folder, rows, profile)
    ids = tuple(uuid4() for _ in range(rows))
    output = []
    for count in (2, 3):
        for repeat in range(1, repetitions + 2):
            artifacts = references[:count]
            row = {
                "boundary": "verified_scoring_only",
                "rows": rows,
                "profile": profile,
                "model_count": count,
                "repeat": repeat,
                "artifact_bytes": sum(ref.size_bytes for _, ref in artifacts),
            }

            def score(artifacts=artifacts, row=row):
                models = [
                    evaluator._load_fitted(
                        ref, family, rows=rows, preprocessing_version=PREPROCESSING_VERSION
                    )
                    for family, ref in artifacts
                ]
                start = perf_counter()
                validated = _validate_predictors(frame, schema)
                row["snapshot_s"] = perf_counter() - start
                for model, (_, ref) in zip(models, artifacts, strict=True):
                    assert (
                        evaluator._score_fitted(model, ref, validated, y, ids, _METRICS).record_ids
                        == ids
                    )

            if repeat > repetitions:
                tracemalloc.start()
                try:
                    score()
                    traced = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                for measurement in output:
                    if measurement["model_count"] == count:
                        measurement["traced_separate_peak_bytes"] = traced
                break
            with ExitStack() as stack:
                instrument(stack, row, evaluator, "_load_fitted", "verified_open_and_metadata")
                instrument(stack, row, CandidatePreprocessor, "_transform_validated", "transform")
                instrument(stack, row, evaluator, "_score_fitted", "scoring")
                with sampled_rss(row):
                    start = perf_counter()
                    score()
                    row["elapsed_s"] = perf_counter() - start
            output.append(row)
    return output


def authorized(folder, repeat):
    flow = prepared_evaluation(folder)
    row = {
        "boundary": "authorized_end_to_end",
        "rows": len(flow.manifest.test.record_ids),
        "profile": "fixture",
        "model_count": 2,
        "repeat": repeat,
        "artifact_bytes": sum(
            item.model_reference.size_bytes for item in flow.selection.training_run.results
        ),
    }
    with ExitStack() as stack:
        instrument(stack, row, flow.evaluator, "_load_fitted", "verified_open_and_metadata")
        instrument(stack, row, CandidatePreprocessor, "_transform_validated", "transform")
        instrument(stack, row, flow.provider, "prepare", "projection")
        instrument(stack, row, flow.registry, "_resolve_authority", "authority")
        instrument(stack, row, flow.registry, "mark_test_exposed", "exposure")
        instrument(stack, row, flow.registry, "_publish_operation", "publication")
        with sampled_rss(row):
            start = perf_counter()
            result = flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
            row["elapsed_s"] = perf_counter() - start
        start = perf_counter()
        assert (
            flow.registry.get_authoritative_evaluation(
                factory_id=flow.factory,
                evaluation_id=result.evaluation_id,
            )
            == result
        )
        row["lookup_s"] = perf_counter() - start
    return row


def faults(folder):
    flow = prepared_evaluation(folder)
    rows = []
    for phase, owner, name, error in (
        (
            "artifact_preflight",
            flow.models,
            "open_verified",
            ArtifactIntegrityError("Synthetic fault"),
        ),
        ("exposed_scoring", flow.evaluator, "_score_fitted", RuntimeError("Synthetic fault")),
    ):
        row = {"scenario": phase}
        with ExitStack() as stack:
            instrument(stack, row, flow.provider, "prepare", "projection")
            instrument(stack, row, flow.registry, "mark_test_exposed", "exposure")
            stack.enter_context(patch.object(owner, name, side_effect=error))
            start = perf_counter()
            try:
                flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
            except type(error) as caught:
                row["result"] = type(caught).__name__
            else:
                raise AssertionError("Injected failure did not terminate evaluation")
            row["elapsed_s"] = perf_counter() - start
        row["protected_records_logged"] = len(
            flow.usage.get_history(
                scope=flow.members.scope,
                record_ids=flow.manifest.test.record_ids,
            )
        )
        row["retained_projections"] = len(flow.provider._projections)
        rows.append(row)
    assert rows[0]["protected_records_logged"] == 0
    assert rows[1]["protected_records_logged"] == len(flow.manifest.test.record_ids)
    return rows


def save(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--faults", required=True, type=Path)
    parser.add_argument("--repeats", default=3, type=int)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    with tempfile.TemporaryDirectory(prefix="wp07-b-") as temporary, threadpool_limits(limits=1):
        folder = Path(temporary)
        output = [authorized(folder / f"auth-{r}", r) for r in range(1, args.repeats + 1)]
        save(args.faults, faults(folder / "faults"))
        for rows in (1000, 10000, 100000):
            for profile in ("numeric", "low", "high"):
                output.extend(
                    verified_scoring(folder / f"{rows}-{profile}", rows, profile, args.repeats)
                )
                save(args.output, output)


if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    main()

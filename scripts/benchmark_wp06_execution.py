"""Measure production WP06 spawn on synthetic WP05 profile/row tiers."""

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

_LIMIT = 224 * 1024**2


def probe_worker(folder, inputs, request):
    from time import sleep

    (folder / "ready").touch()
    if request["mode"] == "memory":
        allocation = bytearray(24 * 1024**2)
        allocation[::4096] = b"x" * (len(allocation) // 4096)
    sleep(30)


def batch(workspace, rows, profile, repeat):
    import psutil

    from scripts.benchmark_wp05_preprocessing import make_input
    from taqamind.core.automl._candidate_execution import execute_trial
    from taqamind.core.automl._candidate_transport import stage_partition
    from taqamind.core.automl.candidate_preprocessing import _validate_predictors, predictor_schema
    from taqamind.core.interfaces.execution_policy import resolve_candidate
    from taqamind.core.interfaces.training import (
        CandidateConfiguration,
        CandidateRole,
        ModelFamily,
        ModelParameter,
    )
    from taqamind.core.registry.artifact_storage import LocalModelArtifactStorage

    start = monotonic()
    parent = psutil.Process()
    rss_before = parent.memory_info().rss
    contract, frame, targets, _ = make_input(rows, profile)
    split = int(rows * 0.8)
    schema = predictor_schema(contract)
    request = {
        "run": str(uuid4()),
        "train_rows": split,
        "validation_rows": rows - split,
        "seed": 42,
        "limit": _LIMIT,
        "contract": contract.model_dump_json(),
        "metrics": ["mae"],
    }
    points = (("train", 0, split), ("validation", split, rows))
    snapshots = tuple(
        (label, _validate_predictors(frame.iloc[a:b], schema), targets[a:b])
        for label, a, b in points
    )
    snapshot_seconds = monotonic() - start
    deadline = monotonic() + 120
    now = monotonic()
    for label, snapshot, target in snapshots:
        request[label] = stage_partition(
            workspace / f"{label}.jsonl",
            snapshot,
            target,
            byte_limit=_LIMIT,
            deadline=deadline,
            partition=label,
        )
    stage_seconds = monotonic() - now
    del snapshots, frame, targets
    storage = LocalModelArtifactStorage(workspace / "published")
    context = SimpleNamespace(factory_id=uuid4(), execution_id=uuid4())
    outcomes = []
    for position, family in enumerate(
        (
            ModelFamily.DUMMY_REGRESSOR,
            ModelFamily.RIDGE,
            ModelFamily.RANDOM_FOREST,
        )
    ):
        params = ()
        if family == ModelFamily.RANDOM_FOREST:
            params = (
                ModelParameter(name="n_estimators", value=3),
                ModelParameter(name="max_depth", value=5),
            )
        role = CandidateRole.CHALLENGER if position else CandidateRole.BASELINE
        candidate = CandidateConfiguration(family=family, role=role, parameters=params)
        result = execute_trial(
            resolve_candidate(candidate),
            position,
            workspace=workspace,
            request=request,
            context=context,
            execution_deadline=deadline - 0.25,
            run_deadline=deadline,
            xgboost=False,
            model_storage=storage,
        )
        outcomes.append((family, result))
    prep = {
        "rows": rows,
        "profile": profile,
        "repeat": repeat,
        "snapshot_seconds": snapshot_seconds,
        "stage_seconds": stage_seconds,
        "staged_bytes": request["train"][0] + request["validation"][0],
        "batch_seconds": monotonic() - start,
        "parent_initial_rss": rss_before,
    }
    return [row(prep, family, result) for family, result in outcomes]


def row(prep, family, result):
    evidence = result.execution
    record = {
        **prep,
        "family": family.value,
        "status": result.status.value,
        "reason": evidence.reason,
        "elapsed_seconds": evidence.elapsed_seconds,
        "peak_worker_rss": evidence.peak_worker_rss,
        "parent_rss_before": evidence.parent_rss_before,
        "parent_rss_after": evidence.parent_rss_after,
        "native_pools": repr(evidence.native_pools),
        "exit_code": evidence.worker_exit_code,
        "terminated": evidence.termination_requested,
        "published_bytes": result.model_reference.size_bytes if result.model_reference else None,
    }
    for phase in (
        "worker_ready",
        "transport_read",
        "preprocess",
        "fit",
        "validation",
        "serialize",
        "bundle_stage",
        "worker_reap",
        "completion_read",
        "bundle_verify",
        "publication",
        "scratch_cleanup",
    ):
        record[f"{phase}_seconds"] = evidence.phases.get(phase)
    return record


def main():
    from taqamind.core.automl._candidate_supervisor import supervise

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    with args.output.open("w", newline="", encoding="utf-8") as sink:
        writer = None
        for rows in (1000, 10000, 100000):
            for profile in ("numeric", "low", "high"):
                for repeat in range(1, args.repeats + 1):
                    with TemporaryDirectory(prefix="wp06-benchmark-") as temporary:
                        measurements = batch(Path(temporary), rows, profile, repeat)
                    if writer is None:
                        writer = csv.DictWriter(sink, fieldnames=list(measurements[0]))
                        writer.writeheader()
                    writer.writerows(measurements)
                    sink.flush()
    with args.output.with_suffix(".faults.csv").open("w", newline="", encoding="utf-8") as sink:
        writer = csv.writer(sink)
        writer.writerow(
            ["mode", "elapsed", "sampled_peak_rss", "exit_code", "terminated", "reason"]
        )
        for mode, budget, limit in (("timeout", 0.7, _LIMIT), ("memory", 8, 32 * 1024**2)):
            for _ in range(args.repeats):
                with TemporaryDirectory(prefix="wp06-fault-") as temporary:
                    folder = Path(temporary)
                    start = monotonic()
                    observation = supervise(
                        folder,
                        folder,
                        {"limit": limit, "mode": mode},
                        start + budget,
                        worker=probe_worker,
                    )
                    writer.writerow(
                        (
                            mode,
                            monotonic() - start,
                            observation.peak_rss,
                            observation.exit_code,
                            observation.terminated,
                            observation.reason,
                        )
                    )


if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    main()

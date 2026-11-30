"""Reproduce WP05 synthetic preprocessing comparisons with bounded allocations."""

import argparse
import csv
import pickle
import sys
import tracemalloc
from statistics import median
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.sparse import isspmatrix_csr
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits

from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor, PreprocessingError
from taqamind.core.automl.trainer import MeasuredHistoricalRateEstimator, TabularPreprocessor
from taqamind.core.contracts.enums import DataType, MissingValuePolicy
from taqamind.core.interfaces.training import ModelFamily
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter
from tests.core.test_automl_and_evaluation import _build_contract

try:
    from psutil import Process
except ImportError:
    Process = None


MASS = "planned_mass_kg"
LINE = "line_code"
FAMILIES = ("legacy", "dummy", "rate", "ridge", "forest")
FAMILY = {
    "dummy": ModelFamily.DUMMY_REGRESSOR,
    "rate": ModelFamily.HISTORICAL_RATE,
    "ridge": ModelFamily.RIDGE,
    "forest": ModelFamily.RANDOM_FOREST,
}
BUDGET = 64 * 1024**2


def make_input(rows, case):
    contract = _build_contract()
    physical = np.linspace(10, 100, rows)
    values = physical.copy()
    levels = {"numeric": 0, "low": 16, "high": 1000, "missing-heavy": 16}[case]
    labels = (
        np.sin(physical)
        if not levels
        else np.array([f"c{i % levels}" for i in range(rows)], object)
    )
    updates = {}
    if case == "numeric":
        updates[LINE] = {"data_type": DataType.FLOAT}
    if case == "missing-heavy":
        values[::3] = np.nan
        labels[::4] = None
        updates = {
            MASS: {"nullable": True, "missing_policy": MissingValuePolicy.IMPUTE},
            LINE: {"nullable": True, "missing_policy": MissingValuePolicy.IMPUTE},
        }
    contract = contract.model_copy(
        update={
            "features": tuple(
                feature.model_copy(update=updates[feature.name])
                if feature.name in updates
                else feature
                for feature in contract.features
            )
        }
    )
    return contract, pd.DataFrame({MASS: values, LINE: labels}), 0.2 * physical, levels


def run_profile(name, contract, frame, targets, levels, repeats):
    rows = len(frame)
    proposed_width = 2 if not levels else levels + 2
    legacy_estimate = 2 * rows * proposed_width * 8 + 96 * rows
    if name == "legacy" and legacy_estimate > BUDGET:
        return {"status": "legacy-allocation-skipped", "estimated_bytes": legacy_estimate}
    fit_times, transform_times = [], []
    calls = 0
    original = ContractTypeConverter.convert

    def count_convert(self, series, **kwargs):
        nonlocal calls
        calls += 1
        return original(self, series, **kwargs)

    def fit_profile():
        if name == "legacy":
            return TabularPreprocessor(contract=contract).fit(frame)
        return CandidatePreprocessor.fit(
            frame, family=FAMILY[name], contract=contract, allocation_limit_bytes=BUDGET
        )

    try:
        for _ in range(repeats + 1):
            traced = len(fit_times) == repeats
            if traced:
                tracemalloc.start()
            if traced:
                with patch.object(ContractTypeConverter, "convert", count_convert):
                    fitted = fit_profile()
                    fit_conversion_calls = calls
                    matrix = fitted.transform(frame)
                    transform_conversion_calls = calls - fit_conversion_calls
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
            else:
                t0 = perf_counter()
                fitted = fit_profile()
                t1 = perf_counter()
                matrix = fitted.transform(frame)
                t2 = perf_counter()
                fit_times.append(t1 - t0)
                transform_times.append(t2 - t1)
                del fitted, matrix
    except PreprocessingError as exc:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
        return {"status": str(exc)}

    factories = {
        "legacy": DummyRegressor,
        "dummy": DummyRegressor,
        "rate": MeasuredHistoricalRateEstimator,
        "ridge": lambda: Ridge(solver="lsqr"),
        "forest": lambda: RandomForestRegressor(n_estimators=2, max_depth=5, random_state=7),
    }
    estimator = factories[name]()
    t0 = perf_counter()
    estimator.fit(matrix, targets)
    estimator_fit_seconds = perf_counter() - t0
    artifact_bytes = len(pickle.dumps({"preprocessor": fitted, "estimator": estimator}))
    sparse = isspmatrix_csr(matrix)
    output_bytes = (
        matrix.data.nbytes + matrix.indices.nbytes + matrix.indptr.nbytes
        if sparse
        else matrix.nbytes
    )
    return {
        "status": "ok",
        "columns": matrix.shape[1],
        "matrix": "csr" if sparse else "dense",
        "output_bytes": output_bytes,
        "estimated_bytes": legacy_estimate if name == "legacy" else fitted.estimate_bytes(rows),
        "peak_traced_bytes": peak,
        "fit_conversion_calls": fit_conversion_calls,
        "transform_conversion_calls": transform_conversion_calls,
        "fit_seconds_median": round(median(fit_times), 6),
        "transform_seconds_median": round(median(transform_times), 6),
        "estimator_fit_seconds": round(estimator_fit_seconds, 6),
        "serialized_pair_bytes": artifact_bytes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error("--repeats must be at least 2")
    process = Process() if Process is not None else None
    writer = csv.DictWriter(
        sys.stdout,
        fieldnames=[
            "rows",
            "case",
            "profile",
            "status",
            "columns",
            "matrix",
            "output_bytes",
            "estimated_bytes",
            "peak_traced_bytes",
            "fit_conversion_calls",
            "transform_conversion_calls",
            "fit_seconds_median",
            "transform_seconds_median",
            "estimator_fit_seconds",
            "serialized_pair_bytes",
            "process_peak_working_set_bytes",
        ],
        lineterminator="\n",
    )
    writer.writeheader()
    with threadpool_limits(1):
        for rows in (1000, 10000, 100000):
            for case in ("numeric", "low", "high", "missing-heavy"):
                inputs = make_input(rows, case)
                for profile in FAMILIES:
                    result = run_profile(profile, *inputs, repeats=args.repeats)
                    if process is not None:
                        result["process_peak_working_set_bytes"] = getattr(
                            process.memory_info(), "peak_wset", ""
                        )
                    writer.writerow({"rows": rows, "case": case, "profile": profile} | result)
                    sys.stdout.flush()


if __name__ == "__main__":
    main()

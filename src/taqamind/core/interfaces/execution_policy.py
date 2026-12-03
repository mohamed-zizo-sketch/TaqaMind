"""Versioned rules for newly executed controlled training plans."""

from dataclasses import dataclass
from importlib.util import find_spec
from math import isfinite

from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    ModelFamily,
    TrainingConfiguration,
)

POLICY_VERSION = 1
CLEANUP_RESERVE_SECONDS = 0.25
SAMPLE_SECONDS = 0.025


# Engineering ceilings, independent of the run's time and memory controls.
_DEFAULTS = {
    ModelFamily.DUMMY_REGRESSOR: {"strategy": "median"},
    ModelFamily.HISTORICAL_RATE: {},
    ModelFamily.RIDGE: {"alpha": 1.0},
    ModelFamily.ELASTIC_NET: {"alpha": 0.1, "l1_ratio": 0.5, "max_iter": 2000},
    ModelFamily.RANDOM_FOREST: {"n_estimators": 50, "max_depth": 8, "min_samples_leaf": 1},
    ModelFamily.HIST_GRADIENT_BOOSTING: {"max_iter": 80, "learning_rate": 0.1, "max_depth": 6},
    ModelFamily.XGBOOST: {"n_estimators": 50, "learning_rate": 0.1, "max_depth": 4},
    ModelFamily.HURDLE_REGRESSION: {"max_iter": 200},
}
_ITERATIONS = {
    ModelFamily.ELASTIC_NET: 20000,
    ModelFamily.HIST_GRADIENT_BOOSTING: 1000,
    ModelFamily.HURDLE_REGRESSION: 2000,
}


@dataclass(frozen=True, slots=True)
class EffectiveCandidate:
    requested: CandidateConfiguration
    parameters: tuple[tuple[str, str | int | float], ...]


def resolve_candidate(candidate: CandidateConfiguration) -> EffectiveCandidate:
    defaults = _DEFAULTS[candidate.family]
    supplied = candidate.parameter_map
    # An explicit subsample participates in effective identity. The existing
    # implicit XGBoost estimator default leaves historical plans unchanged.
    if candidate.family == ModelFamily.XGBOOST and "subsample" in supplied:
        defaults = {**defaults, "subsample": 1.0}
    unknown = supplied.keys() - defaults.keys()
    if unknown:
        raise ValueError(f"{candidate.family}: unknown parameter {min(unknown)}")
    resolved = []
    for name, default in sorted(defaults.items()):
        value = supplied.get(name, default)
        if type(default) is int:
            ceiling = {"max_depth": 16, "n_estimators": 1000, "min_samples_leaf": 100}.get(name)
            if ceiling is None:
                ceiling = _ITERATIONS[candidate.family]
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError(f"{candidate.family}.{name} requires an integer in [1, {ceiling}]")
        elif type(default) is float:
            if type(value) not in (int, float):
                raise ValueError(f"{candidate.family}.{name} requires a finite positive real")
            try:
                value = float(value)
            except OverflowError as exc:
                raise ValueError(
                    f"{candidate.family}.{name} is outside the finite real range"
                ) from exc
            if (
                not isfinite(value)
                or value <= 0
                or (name in {"l1_ratio", "subsample"} and value > 1)
            ):
                raise ValueError(f"{candidate.family}.{name} is outside its permitted range")
        elif type(value) is not str or value not in ("mean", "median"):
            raise ValueError("dummy_regressor.strategy requires mean or median")
        resolved.append((name, value))
    return EffectiveCandidate(candidate, tuple(resolved))


def execution_plan(configuration: TrainingConfiguration) -> tuple[EffectiveCandidate, ...]:
    budget = configuration.budget
    if budget.max_parallel_jobs != 1:
        raise ValueError("WP06 requires max_parallel_jobs=1")
    if budget.memory_mode != "sampled_rss":
        raise ValueError("Verified hard memory enforcement is unavailable")
    resolved = [resolve_candidate(candidate) for candidate in configuration.candidates]
    identities = {
        (item.requested.family, item.requested.role, item.parameters) for item in resolved
    }
    if len(identities) != len(resolved):
        raise ValueError("Duplicate effective candidate configuration")
    priorities = {ModelFamily.DUMMY_REGRESSOR: 0, ModelFamily.HISTORICAL_RATE: 1}
    return tuple(sorted(resolved, key=lambda item: priorities.get(item.requested.family, 2)))


def xgboost_available() -> bool:
    """Resolve package presence without importing the native runtime in the coordinator."""
    return find_spec("xgboost") is not None


def policy_identity(*, xgboost: bool) -> dict:
    return {
        "version": POLICY_VERSION,
        "execution": "fresh_spawn",
        "memory": "sampled_tree_rss",
        "sample_seconds": SAMPLE_SECONDS,
        "cleanup_reserve_seconds": CLEANUP_RESERVE_SECONDS,
        "native_threads": 1,
        "xgboost": xgboost,
    }

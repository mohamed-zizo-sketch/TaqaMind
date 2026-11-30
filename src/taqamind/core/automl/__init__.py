"""Core AutoML data access, registries, and controlled training."""

from importlib import import_module

_MODULES = {
    "ControlledAutoMLTrainer": "trainer",
    "HistoricalRateEstimator": "trainer",
    "HurdleRegressorEstimator": "trainer",
    "LocalDevelopmentDataProvider": "data_access",
    "LocalProtectedTestDataProvider": "data_access",
    "LocalEvaluationRegistry": "training_registry",
    "LocalTrainingRegistry": "training_registry",
    "TabularPreprocessor": "trainer",
}

__all__ = list(_MODULES)


def __getattr__(name):
    if name not in _MODULES:
        raise AttributeError(name)
    value = getattr(import_module(f"{__name__}.{_MODULES[name]}"), name)
    globals()[name] = value
    return value

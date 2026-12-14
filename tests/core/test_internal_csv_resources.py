"""Regression tests for bounded internal CSV reads."""

from uuid import uuid4

import pytest

from taqamind.core.feature_engineering.feature_engineer import DeterministicFeatureEngineer
from taqamind.core.ingestion.artifact_csv import csv_configuration_sha256, read_verified_csv
from taqamind.core.ingestion.resource_policy import (
    DEFAULT_INTERNAL_CSV_POLICY,
    CsvResourcePolicy,
    resolve_internal_csv_policy,
)
from taqamind.core.ingestion.safe_csv import SafeCsvError, SafeCsvReader
from taqamind.core.interfaces.storage import ArtifactScopeError, ArtifactSizeLimitError
from taqamind.core.mapping.column_mapper import DeterministicColumnMapper
from taqamind.core.preprocessing.data_cleaner import ContractDataCleaner
from taqamind.core.profiling import PandasDataProfiler
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.core.validation.semantic_validator import ContractSemanticValidator
from tests.core._csv_fixtures import make_contract_and_context, make_raw


def test_internal_defaults_and_legacy_limit():
    assert DEFAULT_INTERNAL_CSV_POLICY == CsvResourcePolicy(
        max_bytes=104_857_600, max_rows=250_000, max_columns=1000, max_cells=10_000_000
    )
    assert resolve_internal_csv_policy(max_rows=3).max_rows == 3
    with pytest.raises(ValueError):
        resolve_internal_csv_policy(CsvResourcePolicy(), max_rows=3)


@pytest.mark.parametrize(
    "component",
    [
        PandasDataProfiler,
        DeterministicColumnMapper,
        ContractSemanticValidator,
        ContractDataCleaner,
        DeterministicFeatureEngineer,
    ],
)
def test_consumers_accept_policy(tmp_path, component):
    policy = CsvResourcePolicy(max_bytes=64)
    service = component(LocalDatasetArtifactStorage(tmp_path), resource_policy=policy)
    assert service._resource_policy == policy


def test_precheck_rejects_before_open(tmp_path, monkeypatch):
    storage = LocalDatasetArtifactStorage(tmp_path)
    _, context = make_contract_and_context()
    raw = make_raw(storage, context, b"id,value\n001,NA\n")
    policy = CsvResourcePolicy(max_bytes=1)

    def forbidden(*args, **kwargs):
        pytest.fail("Oversized artifact opened")

    monkeypatch.setattr(storage, "open_verified", forbidden)
    with pytest.raises(SafeCsvError) as error:
        read_verified_csv(
            storage=storage,
            factory_id=context.factory_id,
            reference=raw.reference,
            reader=SafeCsvReader(resource_policy=policy),
            policy=policy,
        )
    assert error.value.code == "CSV_BYTE_LIMIT_EXCEEDED"
    with pytest.raises(ArtifactScopeError):
        read_verified_csv(
            storage=storage,
            factory_id=uuid4(),
            reference=raw.reference,
            reader=SafeCsvReader(resource_policy=policy),
            policy=policy,
        )


def test_verified_read_preserves_tokens(tmp_path):
    storage = LocalDatasetArtifactStorage(tmp_path)
    _, context = make_contract_and_context()
    payload = b"id,value\n001,NA\n"
    raw = make_raw(storage, context, payload)
    policy = CsvResourcePolicy(max_bytes=len(payload))
    frame = read_verified_csv(
        storage=storage,
        factory_id=context.factory_id,
        reference=raw.reference,
        reader=SafeCsvReader(resource_policy=policy),
        policy=policy,
    )
    assert frame.iloc[0].tolist() == ["001", "NA"]


def test_storage_limit_is_structured(tmp_path):
    storage = LocalDatasetArtifactStorage(tmp_path)
    _, context = make_contract_and_context()
    raw = make_raw(storage, context, b"id,value\n001,NA\n")
    restricted = LocalDatasetArtifactStorage(tmp_path, max_size_bytes=1)
    policy = DEFAULT_INTERNAL_CSV_POLICY
    with pytest.raises(SafeCsvError) as error:
        read_verified_csv(
            storage=restricted,
            factory_id=context.factory_id,
            reference=raw.reference,
            reader=SafeCsvReader(resource_policy=policy),
            policy=policy,
        )
    assert error.value.code == "ARTIFACT_SIZE_LIMIT_EXCEEDED"
    assert isinstance(error.value.__cause__, ArtifactSizeLimitError)


def test_configuration_fingerprint():
    policy = DEFAULT_INTERNAL_CSV_POLICY
    assert csv_configuration_sha256(policy) == csv_configuration_sha256(policy)
    assert csv_configuration_sha256(policy) != csv_configuration_sha256(CsvResourcePolicy())
    assert csv_configuration_sha256(policy, extra={"mapping": 1}) != csv_configuration_sha256(
        policy, extra={"mapping": 2}
    )

"""Compatibility factory for the trusted Core Food measurement profile."""

from taqamind.core.ingestion.resource_policy import CsvResourcePolicy
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.mapping import DeterministicColumnMapper


def UnitAwareColumnMapperAdapter(
    storage: DatasetArtifactStorage,
    *,
    resource_policy: CsvResourcePolicy | None = None,
    implementation_version: str = "0.4.0",
) -> DeterministicColumnMapper:
    """Return the trusted Shared Core mapper with Food measurement rules."""
    return DeterministicColumnMapper(
        storage,
        resource_policy=resource_policy,
        food_measurements=True,
        implementation_version=implementation_version,
    )

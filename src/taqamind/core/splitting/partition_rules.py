"""Boundary checks shared by leakage assessment and data access."""

from uuid import UUID

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.interfaces.splitting import SplitManifest, SplitStrategy
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter


def grouping_keys(df: pd.DataFrame, contract: DatasetContract) -> list[tuple[object, ...]]:
    """Resolve group identifiers using the dataset contract's declared types."""
    converter = ContractTypeConverter()
    columns = []
    for name in contract.grouping_columns:
        if name not in df.columns:
            raise ValueError(f"Grouping column '{name}' is missing from the dataset.")
        converted = converter.convert(df[name], data_type=contract.get_feature(name).data_type)
        if converted.values.isna().any():
            raise ValueError(f"Grouping column '{name}' contains missing values or invalid data.")
        columns.append([v.strip() if isinstance(v, str) else v for v in converted.values])
    return list(zip(*columns, strict=True))


def group_boundary_failure(
    df: pd.DataFrame,
    contract: DatasetContract,
    manifest: SplitManifest,
    row_by_record: dict[UUID, int],
) -> str | None:
    """Return None on success, an empty string when inapplicable, or the failure reason."""
    if not contract.grouping_columns:
        if manifest.configuration.strategy in {SplitStrategy.GROUP, SplitStrategy.GROUP_TEMPORAL}:
            return "Group split requires grouping columns."
        return ""
    try:
        keys = grouping_keys(df, contract)
    except ValueError as exc:
        return str(exc)
    seen: set[tuple[object, ...]] = set()
    for partition in (manifest.train, manifest.validation, manifest.test):
        partition_keys = {keys[row_by_record[r]] for r in partition.record_ids}
        if seen & partition_keys:
            return "Grouping column keys overlap across partitions."
        seen.update(partition_keys)
    return None


def temporal_boundary_failure(
    df: pd.DataFrame,
    time_column: str | None,
    manifest: SplitManifest,
    row_by_record: dict[UUID, int],
) -> str | None:
    """Return None on success, an empty string when inapplicable, or the failure reason."""
    if manifest.configuration.strategy not in {
        SplitStrategy.TEMPORAL,
        SplitStrategy.GROUP_TEMPORAL,
    }:
        return ""
    if time_column is None or time_column not in df.columns:
        return "Temporal split requires a time column in the dataset."
    timestamps = pd.to_datetime(df[time_column], format="mixed", utc=True, errors="coerce")
    if timestamps.isna().any():
        return "Time column contains missing or unparseable timestamps."
    train, validation, test = (
        timestamps.iloc[[row_by_record[r] for r in partition.record_ids]]
        for partition in (manifest.train, manifest.validation, manifest.test)
    )
    if train.max() >= validation.min() or validation.max() >= test.min():
        return "Temporal partitions overlap or share a boundary timestamp."
    return None

"""Core P1.7 restricted development and protected test data providers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.ingestion.artifact_csv import read_verified_csv
from taqamind.core.ingestion.resource_policy import (
    CsvResourcePolicy,
    resolve_internal_csv_policy,
)
from taqamind.core.ingestion.safe_csv import SafeCsvReader
from taqamind.core.interfaces.artifacts import (
    ArtifactFormat,
    ArtifactReference,
    calculate_bytes_sha256,
)
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.data_access import (
    DataAccessDeniedError,
    DevelopmentDataAccess,
    DevelopmentDataProvider,
    PartitionDataReference,
    ProtectedTestDataAccess,
    ProtectedTestDataProvider,
)
from taqamind.core.interfaces.dataset_registry import (
    DatasetMembershipManifest,
    DatasetRegistry,
    RecordLineageRegistry,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import FrozenModelSelection
from taqamind.core.interfaces.leakage import LeakageValidationResult, TrainingAuthorization
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.splitting import SplitManifest, SplitPartition, SplitRole
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.interfaces.training import DevelopmentSplit
from taqamind.core.interfaces.training_registry import (
    EvaluationRegistry,
    EvaluationReservation,
    GuardedRecordUsageRegistry,
    RecordUsage,
    RecordUsageRole,
    ValidatedSplitRegistry,
)
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter
from taqamind.core.registry._json_store import safe_resolve
from taqamind.core.splitting.partition_rules import (
    group_boundary_failure,
    grouping_keys,
    temporal_boundary_failure,
)


def _read_partition_bytes(
    path: Path, reference: PartitionDataReference, policy: CsvResourcePolicy
) -> BytesIO:
    """Verify a bounded snapshot before handing bytes to a consumer."""
    if reference.size_bytes > policy.max_bytes:
        raise DataAccessDeniedError("Partition byte limit exceeded.")
    buffer = BytesIO()
    remaining = reference.size_bytes
    with path.open("rb") as source:
        while chunk := source.read(min(1024 * 1024, remaining + 1)):
            if len(chunk) > remaining:
                raise DataAccessDeniedError("Partition size does not match reference.")
            buffer.write(chunk)
            remaining -= len(chunk)
    if remaining or calculate_bytes_sha256(buffer.getvalue()) != reference.content_sha256:
        raise DataAccessDeniedError("Partition integrity check failed.")
    buffer.seek(0)
    return buffer


def _require_current_split_rules(
    *,
    validation: LeakageValidationResult,
    manifest: SplitManifest,
    membership: DatasetMembershipManifest,
    storage: DatasetArtifactStorage,
    dataset_registry: DatasetRegistry,
    reader: SafeCsvReader,
    policy: CsvResourcePolicy,
) -> None:
    if validation.manifest != manifest or not validation.eligible_for_training:
        raise DataAccessDeniedError("No eligible leakage validation for the registered split.")
    factory_id = manifest.context.factory_id
    artifact = dataset_registry.get(
        factory_id=factory_id, dataset_revision_id=manifest.dataset_revision_id
    )
    if artifact != validation.readiness.result.input_artifact:
        raise DataAccessDeniedError("Registered dataset differs from the leakage validation.")
    row_by_record = {item.record_id: item.row_position for item in membership.memberships}
    try:
        membership.validate_artifact(artifact)
        manifest.validate_record_coverage(tuple(row_by_record))
    except ValueError as exc:
        raise DataAccessDeniedError(str(exc)) from exc
    if membership.has_repeated_record_ids:
        raise DataAccessDeniedError("Registered membership contains repeated record identities.")
    df = read_verified_csv(
        storage=storage,
        factory_id=factory_id,
        reference=artifact.reference,
        reader=reader,
        policy=policy,
    )
    if len(df) != membership.row_count:
        raise DataAccessDeniedError("Dataset rows do not match registered membership.")
    contract = validation.readiness.contract
    failure = group_boundary_failure(df, contract, manifest, row_by_record)
    if not failure:
        failure = temporal_boundary_failure(df, contract.time_column, manifest, row_by_record)
    if failure:
        raise DataAccessDeniedError(failure)


class LocalDevelopmentDataProvider(DevelopmentDataProvider):
    """Materializes only approved train/validation partitions from trusted registries."""

    def __init__(
        self,
        *,
        partition_root: Path,
        storage: DatasetArtifactStorage,
        dataset_registry: DatasetRegistry,
        lineage_registry: RecordLineageRegistry,
        split_registry: ValidatedSplitRegistry,
        usage_registry: GuardedRecordUsageRegistry,
        csv_reader: SafeCsvReader | None = None,
        resource_policy: CsvResourcePolicy | None = None,
        identity_namespace: str = "production_record",
    ) -> None:
        self._partition_root = Path(partition_root)
        self._partition_root.mkdir(parents=True, exist_ok=True)
        self._storage = storage
        self._dataset_registry = dataset_registry
        self._lineage_registry = lineage_registry
        self._split_registry = split_registry
        self._usage_registry = usage_registry
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._csv_reader = (csv_reader or SafeCsvReader()).bounded_by(self._resource_policy)
        self._identity_namespace = identity_namespace

    def _scope_for(self, context: PipelineContext) -> RecordScope:
        return RecordScope(
            factory_id=context.factory_id,
            domain=context.domain,
            process=context.process,
            dataset_id=context.dataset_id,
            identity_namespace=self._identity_namespace,
        )

    def _partition_path(self, *, factory_id: UUID, partition_artifact_id: UUID) -> Path:
        return safe_resolve(self._partition_root, f"{factory_id}/{partition_artifact_id}.csv")

    def _load_source_dataframe(
        self,
        *,
        context: PipelineContext,
        dataset_revision_id: UUID,
        contract: DatasetContract,
    ) -> tuple[pd.DataFrame, DatasetMembershipManifest]:
        dataset_artifact = self._dataset_registry.get(
            factory_id=context.factory_id,
            dataset_revision_id=dataset_revision_id,
        )
        df = read_verified_csv(
            storage=self._storage,
            factory_id=context.factory_id,
            reference=dataset_artifact.reference,
            reader=self._csv_reader,
            policy=self._resource_policy,
        )
        membership = self._lineage_registry.get_membership(
            scope=self._scope_for(context),
            dataset_revision_id=dataset_revision_id,
        )
        if len(df) != membership.row_count or membership.has_repeated_record_ids:
            raise DataAccessDeniedError("Dataset rows do not match unique registered membership.")
        return df, membership

    def _materialize_partition(
        self,
        *,
        df: pd.DataFrame,
        membership: DatasetMembershipManifest,
        partition: SplitPartition,
        split_id: UUID,
        dataset_revision_id: UUID,
        factory_id: UUID,
        contract: DatasetContract,
    ) -> PartitionDataReference:
        record_to_index = {item.record_id: item.row_position for item in membership.memberships}
        indices: list[int] = []
        for rec_id in partition.record_ids:
            if rec_id not in record_to_index:
                raise DataAccessDeniedError(f"Record '{rec_id}' missing from membership.")
            indices.append(record_to_index[rec_id])

        allowed = set(contract.predictor_names) | {contract.target.feature.name}
        selected_cols = tuple(col for col in df.columns if col in allowed)
        sub_df = df.iloc[indices][list(selected_cols)].copy()
        payload = sub_df.to_csv(index=False).encode("utf-8")
        if len(payload) > self._resource_policy.max_bytes:
            raise DataAccessDeniedError("Partition byte limit exceeded.")
        sha256 = calculate_bytes_sha256(payload)
        partition_artifact_id = uuid4()
        path = self._partition_path(
            factory_id=factory_id,
            partition_artifact_id=partition_artifact_id,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

        return PartitionDataReference(
            partition_artifact_id=partition_artifact_id,
            factory_id=factory_id,
            dataset_revision_id=dataset_revision_id,
            split_id=split_id,
            role=partition.role,
            record_ids=partition.record_ids,
            columns=selected_cols,
            content_sha256=sha256,
            size_bytes=len(payload),
        )

    def prepare(
        self,
        *,
        authorization: TrainingAuthorization,
        contract: DatasetContract,
    ) -> DevelopmentDataAccess:
        context = authorization.development_split.context
        factory_id = context.factory_id
        self._split_registry.verify_training_authorization(
            factory_id=factory_id,
            authorization=authorization,
        )
        manifest = self._split_registry.get_split(
            factory_id=factory_id,
            split_id=authorization.development_split.split_id,
        )
        df, membership = self._load_source_dataframe(
            context=context,
            dataset_revision_id=manifest.dataset_revision_id,
            contract=contract,
        )
        train_ref = self._materialize_partition(
            df=df,
            membership=membership,
            partition=manifest.train,
            split_id=manifest.split_id,
            dataset_revision_id=manifest.dataset_revision_id,
            factory_id=factory_id,
            contract=contract,
        )
        val_ref = self._materialize_partition(
            df=df,
            membership=membership,
            partition=manifest.validation,
            split_id=manifest.split_id,
            dataset_revision_id=manifest.dataset_revision_id,
            factory_id=factory_id,
            contract=contract,
        )
        access = DevelopmentDataAccess(
            authorization=authorization,
            train=train_ref,
            validation=val_ref,
        )
        access.validate_contract(contract)
        return access

    def _record_and_open(
        self,
        *,
        authorization: TrainingAuthorization,
        partition: PartitionDataReference,
        role: RecordUsageRole,
    ) -> BytesIO:
        context = authorization.development_split.context
        self._split_registry.verify_training_authorization(
            factory_id=context.factory_id, authorization=authorization
        )
        manifest = self._split_registry.get_split(
            factory_id=context.factory_id, split_id=authorization.development_split.split_id
        )
        expected_role = SplitRole.TRAIN if role == RecordUsageRole.TRAIN else SplitRole.VALIDATION
        partition.validate_partition(
            context=context,
            split_id=manifest.split_id,
            dataset_revision_id=manifest.dataset_revision_id,
            partition=manifest.get_partition(expected_role),
        )
        membership = self._lineage_registry.get_membership(
            scope=self._scope_for(context),
            dataset_revision_id=partition.dataset_revision_id,
        )
        validation = self._split_registry.get_leakage_validation(
            factory_id=context.factory_id, validation_id=authorization.leakage_validation_id
        )
        _require_current_split_rules(
            validation=validation,
            manifest=manifest,
            membership=membership,
            storage=self._storage,
            dataset_registry=self._dataset_registry,
            reader=self._csv_reader,
            policy=self._resource_policy,
        )
        versions = {item.record_id: item.record_version_id for item in membership.memberships}
        scope = self._scope_for(context)
        usages = tuple(
            RecordUsage(
                scope=scope,
                record_id=rec_id,
                record_version_id=versions[rec_id],
                execution_id=context.execution_id,
                split_id=partition.split_id,
                role=role,
            )
            for rec_id in partition.record_ids
        )
        self._usage_registry.record_usage_if_test_unexposed(
            scope=scope, manifest=manifest, usages=usages
        )

        path = self._partition_path(
            factory_id=partition.factory_id,
            partition_artifact_id=partition.partition_artifact_id,
        )
        return _read_partition_bytes(path, partition, self._resource_policy)

    @contextmanager
    def open_train(self, *, access: DevelopmentDataAccess) -> Iterator[BinaryIO]:
        stream = self._record_and_open(
            authorization=access.authorization,
            partition=access.train,
            role=RecordUsageRole.TRAIN,
        )
        try:
            yield stream
        finally:
            stream.close()

    @contextmanager
    def open_validation(self, *, access: DevelopmentDataAccess) -> Iterator[BinaryIO]:
        stream = self._record_and_open(
            authorization=access.authorization,
            partition=access.validation,
            role=RecordUsageRole.VALIDATION,
        )
        try:
            yield stream
        finally:
            stream.close()


class _ProjectionWriter(BytesIO):
    def __init__(self, limit: int) -> None:
        super().__init__()
        self._limit = limit

    def write(self, text: str | bytes) -> int:
        data = text.encode("utf-8") if isinstance(text, str) else text
        if self.tell() + len(data) > self._limit:
            raise DataAccessDeniedError("Protected projection exceeds its byte limit.")
        super().write(data)
        return len(text)


class LocalProtectedTestDataProvider(ProtectedTestDataProvider):
    """Provides protected test partition only for registered reservations."""

    def __init__(
        self,
        *,
        partition_root: Path,
        storage: DatasetArtifactStorage,
        dataset_registry: DatasetRegistry,
        lineage_registry: RecordLineageRegistry,
        split_registry: ValidatedSplitRegistry,
        evaluation_registry: EvaluationRegistry,
        csv_reader: SafeCsvReader | None = None,
        resource_policy: CsvResourcePolicy | None = None,
        identity_namespace: str = "production_record",
    ) -> None:
        self._projections = {}

        self._storage = storage
        self._dataset_registry = dataset_registry
        self._lineage_registry = lineage_registry
        self._split_registry = split_registry
        self._evaluation_registry = evaluation_registry
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._csv_reader = (csv_reader or SafeCsvReader()).bounded_by(self._resource_policy)
        self._identity_namespace = identity_namespace

    def prepare(
        self,
        *,
        reservation: EvaluationReservation,
        selection: FrozenModelSelection,
        contract: DatasetContract,
    ) -> ProtectedTestDataAccess:
        if reservation.scope.identity_namespace != self._identity_namespace:
            raise DataAccessDeniedError("Protected reservation namespace mismatch.")
        membership, dataset_artifact = self._evaluation_registry.authorize_materialization(
            reservation,
            selection,
            contract,
        )
        factory_id = reservation.scope.factory_id
        if (
            len(reservation.test_record_ids) > self._resource_policy.max_rows
            or dataset_artifact.reference.size_bytes > self._resource_policy.max_bytes
        ):
            raise DataAccessDeniedError("Protected projection exceeds its CSV resource policy.")
        df = read_verified_csv(
            storage=self._storage,
            factory_id=factory_id,
            reference=dataset_artifact.reference,
            reader=self._csv_reader,
            policy=self._resource_policy,
        )

        if len(df) != membership.row_count or membership.has_repeated_record_ids:
            raise DataAccessDeniedError("Dataset rows do not match unique registered membership.")
        record_to_index = {item.record_id: item.row_position for item in membership.memberships}
        if any(record_id not in record_to_index for record_id in reservation.test_record_ids):
            raise DataAccessDeniedError("Reservation includes a record missing from membership.")
        indices = [record_to_index[r] for r in reservation.test_record_ids]
        allowed = set(contract.predictor_names) | {contract.target.feature.name}
        selected_cols = tuple(col for col in df.columns if col in allowed)
        source_rows = df.iloc[indices]
        sub_df = source_rows.loc[:, list(selected_cols)]
        if len(sub_df) * len(selected_cols) > self._resource_policy.max_cells:
            raise DataAccessDeniedError("Protected projection exceeds its cell limit.")
        with _ProjectionWriter(self._resource_policy.max_bytes) as stream:
            sub_df.to_csv(stream, index=False)
            payload = stream.getvalue()
        groups = None
        if contract.grouping_columns:
            try:
                groups = len(set(grouping_keys(source_rows, contract)))
            except ValueError:
                groups = None
        start, end = None, None
        if contract.time_column:
            times = pd.to_datetime(
                source_rows[contract.time_column], format="mixed", utc=True, errors="coerce"
            )
            if times.notna().all() and len(times) > 1:
                start = times.min().normalize().to_pydatetime()
                end = times.max().normalize().to_pydatetime()
        digest = calculate_bytes_sha256(payload)
        test_ref = PartitionDataReference(
            partition_artifact_id=uuid4(),
            factory_id=factory_id,
            dataset_revision_id=dataset_artifact.metadata.revision_id,
            split_id=reservation.split_id,
            role=SplitRole.TEST,
            record_ids=reservation.test_record_ids,
            columns=selected_cols,
            content_sha256=digest,
            size_bytes=len(payload),
        )
        access = ProtectedTestDataAccess(
            reservation=reservation,
            selection=selection,
            test=test_ref,
        )
        access.validate_contract(contract)
        self._evaluation_registry.bind_projection(reservation, test_ref)
        self._projections[reservation.reservation_id] = (access, payload, (groups, start, end))
        return access

    @contextmanager
    def open_test(self, *, access: ProtectedTestDataAccess) -> Iterator[BinaryIO]:
        self._evaluation_registry.authorize_open(access)
        stored, payload, _ = self._projections[access.reservation.reservation_id]
        if stored != access or calculate_bytes_sha256(payload) != access.test.content_sha256:
            raise DataAccessDeniedError("Protected projection integrity mismatch.")
        factory_id = access.test.factory_id
        run = access.selection.training_run
        manifest = self._split_registry.get_split(
            factory_id=factory_id, split_id=access.reservation.split_id
        )
        if run.development_split != DevelopmentSplit.from_manifest(manifest):
            raise DataAccessDeniedError("Training split differs from the registered split.")
        if set(access.reservation.test_record_ids) != set(manifest.test.record_ids):
            raise DataAccessDeniedError("Reservation test records do not match split manifest.")
        access.test.validate_partition(
            context=manifest.context,
            split_id=manifest.split_id,
            dataset_revision_id=manifest.dataset_revision_id,
            partition=manifest.test,
        )
        if run.provenance is None:
            validation = self._split_registry.find_leakage_validation_for_split(
                factory_id=factory_id, split_id=manifest.split_id
            )
        else:
            try:
                validation = self._split_registry.get_leakage_validation(
                    factory_id=factory_id, validation_id=run.provenance.leakage_validation_id
                )
            except RegistryNotFoundError as exc:
                raise DataAccessDeniedError(
                    "No registered leakage validation for the run."
                ) from exc
        if validation is None:
            raise DataAccessDeniedError("No registered leakage validation for the split.")
        membership = self._lineage_registry.get_membership(
            scope=access.reservation.scope, dataset_revision_id=manifest.dataset_revision_id
        )
        _require_current_split_rules(
            validation=validation,
            manifest=manifest,
            membership=membership,
            storage=self._storage,
            dataset_registry=self._dataset_registry,
            reader=self._csv_reader,
            policy=self._resource_policy,
        )
        self._evaluation_registry.mark_test_exposed(
            factory_id=factory_id,
            reservation_id=access.reservation.reservation_id,
            projection=access.test,
        )
        with BytesIO(payload) as stream:
            yield stream

    def coverage_metadata(self, access):
        stored, _, coverage = self._projections[access.reservation.reservation_id]
        if stored != access:
            raise DataAccessDeniedError("Protected projection ownership mismatch.")
        return coverage

    def discard(self, access):
        stored = self._projections.get(access.reservation.reservation_id)
        if stored is not None and stored[0] == access:
            del self._projections[access.reservation.reservation_id]


def read_partition_dataframe(
    stream: BinaryIO,
    csv_reader: SafeCsvReader | None = None,
    *,
    resource_policy: CsvResourcePolicy | None = None,
) -> pd.DataFrame:
    """Read a materialized partition CSV stream using SafeCsvReader."""
    policy = resolve_internal_csv_policy(resource_policy)
    reader = (csv_reader or SafeCsvReader()).bounded_by(policy)
    return reader.read_stream(stream)


def convert_dataframe_by_contract(
    df: pd.DataFrame,
    *,
    contract: DatasetContract,
    converter: ContractTypeConverter | None = None,
) -> pd.DataFrame:
    """Convert string-typed CSV columns according to their contract DataType."""
    conv = converter or ContractTypeConverter()
    col_map = contract.column_map
    out = df.copy()
    for col in out.columns:
        if col in col_map:
            result = conv.convert(out[col], data_type=col_map[col].data_type)
            if not result.is_valid:
                raise DataAccessDeniedError(
                    f"Invalid typed values in column '{col}': "
                    f"{len(result.invalid_positions)} invalid row(s); "
                    f"sample positions={result.invalid_positions[:20]}."
                )
            out[col] = result.values
    return out


__all__ = [
    "ArtifactFormat",
    "ArtifactReference",
    "LocalDevelopmentDataProvider",
    "LocalProtectedTestDataProvider",
    "convert_dataframe_by_contract",
    "read_partition_dataframe",
]

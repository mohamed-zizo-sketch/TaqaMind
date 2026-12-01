"""Unit-aware ColumnMapper adapter backed by Shared Core verified bounded CSV ingestion."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from io import BytesIO

import numpy as np
import pandas as pd

from taqamind.core.contracts import (
    DatasetContract,
    DatasetPurpose,
    DataType,
    FeatureRole,
    IssueImpact,
    PipelineStage,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)
from taqamind.core.ingestion.artifact_csv import csv_configuration_sha256, read_verified_csv
from taqamind.core.ingestion.resource_policy import (
    CsvResourcePolicy,
    resolve_internal_csv_policy,
)
from taqamind.core.ingestion.safe_csv import SafeCsvError, SafeCsvReader
from taqamind.core.interfaces import (
    ApprovedMapping,
    ArtifactFormat,
    ArtifactReference,
    ArtifactSizeLimitError,
    ColumnMapper,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetState,
    ExecutionError,
    ExecutionStatus,
    MappingProposal,
    PipelineContext,
    StageResult,
    StageTiming,
    calculate_bytes_sha256,
    validate_approved_mapping,
)
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.mapping.unit_conversion import InvalidConversionValueError
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.domains.textile.common.units import (
    UnsupportedUnitConversionError,
    get_unit_conversion_factor,
)

# Signed 64-bit integer bounds matching Core ContractTypeConverter.
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_MAX_DECIMAL_EXPONENT = 100
_NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")

# Exact rational representations of verified Textile conversion factors for integer columns.
_EXACT_TEXTILE_FACTORS: dict[tuple[str, str], Fraction] = {
    ("yd", "m"): Fraction(9144, 10000),
    ("m", "yd"): Fraction(10000, 9144),
    ("g", "kg"): Fraction(1, 1000),
    ("kg", "g"): Fraction(1000, 1),
    ("in", "cm"): Fraction(254, 100),
    ("cm", "in"): Fraction(100, 254),
    ("CPI", "CPC"): Fraction(100, 254),
    ("CPC", "CPI"): Fraction(254, 100),
    ("WPI", "WPC"): Fraction(100, 254),
    ("WPC", "WPI"): Fraction(254, 100),
}


class UnitAwareColumnMapperAdapter(ColumnMapper):
    """Wrap Core DeterministicColumnMapper with verified Textile unit conversions.

    Uses Shared Core `read_verified_csv`, `SafeCsvReader`, `CsvResourcePolicy`, and
    `ContractTypeConverter` so that all CSV parsing is bounded, SHA-256 verified,
    lexically lossless for identifiers/categoricals, and strictly validated for
    numeric unit conversions.
    """

    def __init__(
        self,
        storage: LocalDatasetArtifactStorage,
        *,
        inner_mapper: ColumnMapper | None = None,
        implementation_version: str = "0.2.1",
        resource_policy: CsvResourcePolicy | None = None,
    ) -> None:
        self._storage = storage
        self._resource_policy = resolve_internal_csv_policy(resource_policy)
        self._reader = SafeCsvReader(resource_policy=self._resource_policy)
        self._converter = ContractTypeConverter()
        self._inner = inner_mapper or DeterministicColumnMapper(
            storage,
            resource_policy=self._resource_policy,
        )
        self._implementation_version = implementation_version

    def propose_mapping(
        self,
        *,
        context: PipelineContext,
        artifact: DatasetArtifact,
        contract: DatasetContract,
    ) -> MappingProposal:
        return self._inner.propose_mapping(context=context, artifact=artifact, contract=contract)

    def apply_mapping(
        self,
        *,
        context: PipelineContext,
        artifact: DatasetArtifact,
        contract: DatasetContract,
        mapping: ApprovedMapping,
    ) -> StageResult:
        entries = mapping.proposal.entries
        needs_conversion = any(
            entry.source_unit != entry.canonical_unit
            for entry in entries
            if entry.canonical_unit is not None or entry.source_unit is not None
        )
        if not needs_conversion:
            return self._inner.apply_mapping(
                context=context,
                artifact=artifact,
                contract=contract,
                mapping=mapping,
            )

        started_at = datetime.now(UTC)
        validate_approved_mapping(
            context=context,
            artifact=artifact,
            contract=contract,
            mapping=mapping,
        )

        if not entries:
            return self._failed(
                context,
                artifact,
                started_at,
                "MAPPING_EMPTY_OUTPUT",
                "Approved mapping produced no mapped canonical columns.",
            )

        conversions: dict[str, tuple[str, str, float]] = {}
        col_map = contract.column_map
        for entry in entries:
            feature = col_map[entry.canonical_column]
            if entry.canonical_unit is None:
                if entry.source_unit is not None:
                    return self._failed(
                        context,
                        artifact,
                        started_at,
                        "UNIT_CONVERSION_UNSUPPORTED",
                        f"Column '{entry.canonical_column}' has no canonical unit and "
                        f"cannot be converted from '{entry.source_unit}'.",
                    )
                continue
            if entry.source_unit is None:
                return self._failed(
                    context,
                    artifact,
                    started_at,
                    "UNIT_SOURCE_UNKNOWN",
                    f"Missing source_unit for '{entry.canonical_column}'.",
                )
            if entry.source_unit == entry.canonical_unit:
                continue
            if feature.data_type not in {DataType.INTEGER, DataType.FLOAT} or feature.role in {
                FeatureRole.IDENTIFIER,
                FeatureRole.TIMESTAMP,
            }:
                return self._failed(
                    context,
                    artifact,
                    started_at,
                    "UNIT_CONVERSION_UNSUPPORTED",
                    f"Unit conversion requires a numeric measurement feature: '{feature.name}'.",
                )
            try:
                factor = get_unit_conversion_factor(entry.source_unit, entry.canonical_unit)
            except UnsupportedUnitConversionError as exc:
                return self._failed(
                    context,
                    artifact,
                    started_at,
                    "UNIT_CONVERSION_UNSUPPORTED",
                    str(exc),
                )
            conversions[entry.canonical_column] = (entry.source_unit, entry.canonical_unit, factor)

        try:
            df = read_verified_csv(
                storage=self._storage,
                factory_id=context.factory_id,
                reference=artifact.reference,
                reader=self._reader,
                policy=self._resource_policy,
            )
            expected_columns = tuple(col.name for col in artifact.metadata.columns)
            if tuple(df.columns) != expected_columns or len(df) != artifact.metadata.row_count:
                raise SafeCsvError(
                    "MAPPING_SCHEMA_MISMATCH",
                    "CSV columns or row count differ from the input artifact metadata.",
                )
        except SafeCsvError as exc:
            return self._failed(context, artifact, started_at, exc.code, str(exc))

        rename_map = {entry.source_column: entry.canonical_column for entry in entries}
        canonical_order = [
            f.name for f in contract.all_columns if f.name in set(rename_map.values())
        ]
        mapped_df = df[list(rename_map.keys())].rename(columns=rename_map)[canonical_order].copy()

        conversion_issues: list[ValidationIssue] = []
        for col_name, (source_unit, canonical_unit, factor) in conversions.items():
            feature = col_map[col_name]
            mapped_df[col_name] = self._convert_numeric_series(
                mapped_df[col_name],
                col_name=col_name,
                data_type=feature.data_type,
                source_unit=source_unit,
                canonical_unit=canonical_unit,
                factor=factor,
            )
            conversion_issues.append(
                ValidationIssue(
                    code="UNIT_CONVERSION_APPLIED",
                    stage=PipelineStage.COLUMN_MAPPING,
                    severity=ValidationSeverity.INFO,
                    impact=IssueImpact.NONE,
                    message=(
                        f"Converted '{col_name}' from '{source_unit}' to '{canonical_unit}' "
                        f"using verified Textile unit factor {factor}."
                    ),
                    columns=(col_name,),
                )
            )

        mapped_bytes = mapped_df.to_csv(index=False, lineterminator="\r\n").encode("utf-8")
        mapped_ref = ArtifactReference(
            factory_id=context.factory_id,
            format=ArtifactFormat.CSV,
            content_sha256=calculate_bytes_sha256(mapped_bytes),
            size_bytes=len(mapped_bytes),
        )
        try:
            self._storage.put(
                factory_id=context.factory_id,
                reference=mapped_ref,
                stream=BytesIO(mapped_bytes),
            )
        except ArtifactSizeLimitError:
            return self._failed(
                context,
                artifact,
                started_at,
                "ARTIFACT_SIZE_LIMIT_EXCEEDED",
                "Mapped artifact exceeds the configured storage size limit.",
            )

        config_sha256 = csv_configuration_sha256(
            self._resource_policy,
            extra={
                "implementation_version": self._implementation_version,
                "mapping": mapping.model_dump(mode="json"),
                "unit_conversions": {
                    col: {
                        "source_unit": su,
                        "canonical_unit": cu,
                        "data_type": col_map[col].data_type.value,
                        "factor": fac,
                        "exact_factor": str(
                            _EXACT_TEXTILE_FACTORS.get((su, cu), Fraction(str(fac)))
                        ),
                    }
                    for col, (su, cu, fac) in sorted(conversions.items())
                },
            },
        )

        columns = tuple(
            DatasetColumnSchema(name=str(col), physical_dtype=str(mapped_df[col].dtype))
            for col in mapped_df.columns
        )
        mapped_metadata = artifact.metadata.derive(
            context=context,
            state=DatasetState.MAPPED,
            row_count=len(mapped_df),
            columns=columns,
            operation="apply_mapping_with_unit_conversion",
            implementation_version=self._implementation_version,
            configuration_sha256=config_sha256,
            description=(
                "Applied approved canonical column mapping with verified Textile SI "
                "unit conversions and lexical value preservation."
            ),
        )
        issues: list[ValidationIssue] = list(conversion_issues)
        if mapping.proposal.unmapped_columns and context.purpose != DatasetPurpose.RESEARCH:
            issues.append(
                ValidationIssue(
                    code="UNMAPPED_SOURCE_COLUMNS_DROPPED",
                    stage=PipelineStage.COLUMN_MAPPING,
                    severity=ValidationSeverity.INFO,
                    impact=IssueImpact.NONE,
                    message="Unmapped source columns were excluded from the mapped revision.",
                    columns=mapping.proposal.unmapped_columns,
                )
            )

        report = ValidationReport(
            dataset_id=context.dataset_id,
            contract_version=context.contract_version,
            dataset_revision_id=artifact.metadata.revision_id,
            domain=context.domain,
            process=context.process,
            purpose=context.purpose,
            completed_stages=(PipelineStage.COLUMN_MAPPING,),
            issues=tuple(issues),
        )
        return StageResult(
            context=context,
            stage=PipelineStage.COLUMN_MAPPING,
            status=ExecutionStatus.SUCCEEDED,
            input_artifact=artifact,
            output_artifact=DatasetArtifact(metadata=mapped_metadata, reference=mapped_ref),
            report=report,
            timing=StageTiming(started_at=started_at, finished_at=datetime.now(UTC)),
        )

    def _convert_numeric_series(
        self,
        series: pd.Series,
        *,
        col_name: str,
        data_type: DataType,
        source_unit: str,
        canonical_unit: str,
        factor: float,
    ) -> pd.Series:
        """Strictly parse and scale a numeric column using Core-aligned policies."""
        if data_type == DataType.INTEGER:
            return self._convert_integer_series(
                series,
                col_name=col_name,
                source_unit=source_unit,
                canonical_unit=canonical_unit,
                factor=factor,
            )

        conversion = self._converter.convert(series, data_type=data_type)
        if not conversion.is_valid:
            sample = conversion.invalid_positions[:5]
            raise InvalidConversionValueError(
                f"Column '{col_name}' contains non-numeric values during unit conversion "
                f"at row(s) {sample}."
            )

        na_mask = conversion.values.isna().to_numpy()
        source_vals = conversion.values.to_numpy(dtype=float, na_value=np.nan)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            scaled_vals = source_vals * factor

        if bool((~np.isfinite(scaled_vals) & ~na_mask).any()):
            raise InvalidConversionValueError(
                f"Column '{col_name}' produced non-finite values (overflow) during unit conversion."
            )
        if bool(((scaled_vals == 0.0) & (source_vals != 0.0) & ~na_mask).any()):
            raise InvalidConversionValueError(
                f"Column '{col_name}' underflowed to zero during unit conversion."
            )

        result_series = pd.Series(
            scaled_vals,
            dtype="Float64",
            index=series.index,
            name=series.name,
        )
        return result_series.mask(na_mask, pd.NA)

    @staticmethod
    def _convert_integer_series(
        series: pd.Series,
        *,
        col_name: str,
        source_unit: str,
        canonical_unit: str,
        factor: float,
    ) -> pd.Series:
        """Parse exact source decimals, apply exact rational scaling, then enforce Int64."""
        exact_factor = _EXACT_TEXTILE_FACTORS.get(
            (source_unit, canonical_unit), Fraction(str(factor))
        )
        output: list[object] = []
        for position, value in enumerate(series):
            if isinstance(value, (list, tuple, dict, set, np.ndarray, pd.Series, pd.DataFrame)):
                raise InvalidConversionValueError(
                    f"Column '{col_name}' contains non-numeric values during unit conversion "
                    f"at row {position}."
                )
            na_flag = pd.isna(value)
            if isinstance(na_flag, (bool, np.bool_)) and na_flag:
                output.append(pd.NA)
                continue
            if isinstance(value, (bool, np.bool_)):
                raise InvalidConversionValueError(
                    f"Column '{col_name}' contains boolean non-numeric values during unit "
                    f"conversion at row {position}."
                )
            if isinstance(value, (float, np.floating)):
                fval = float(value)
                if not math.isfinite(fval):
                    raise InvalidConversionValueError(
                        f"Column '{col_name}' contains non-finite values during unit conversion "
                        f"at row {position}."
                    )
                precision = np.finfo(type(value)).nmant + 1
                if abs(fval) >= 2**precision:
                    raise InvalidConversionValueError(
                        f"Column '{col_name}' integer source float precision cannot be verified "
                        f"at row {position}."
                    )
            token = str(value).strip()
            if not _NUMBER_RE.fullmatch(token):
                raise InvalidConversionValueError(
                    f"Column '{col_name}' contains non-numeric values during unit conversion "
                    f"at row {position}."
                )
            try:
                number = Decimal(token)
            except (InvalidOperation, ValueError) as exc:
                raise InvalidConversionValueError(
                    f"Column '{col_name}' contains non-numeric values during unit conversion "
                    f"at row {position}."
                ) from exc
            if not number.is_finite():
                raise InvalidConversionValueError(
                    f"Column '{col_name}' contains non-finite values during unit conversion "
                    f"at row {position}."
                )
            exp = number.as_tuple().exponent
            if not isinstance(exp, int) or abs(exp) > _MAX_DECIMAL_EXPONENT:
                raise InvalidConversionValueError(
                    f"Column '{col_name}' exceeds supported decimal exponent range at row "
                    f"{position}."
                )
            scaled = Fraction(number) * exact_factor
            if scaled.denominator != 1:
                raise InvalidConversionValueError(
                    f"Column '{col_name}' produced fractional values during integer unit "
                    f"conversion at row {position}."
                )
            scaled_int = scaled.numerator
            if not (_INT64_MIN <= scaled_int <= _INT64_MAX):
                raise InvalidConversionValueError(
                    f"Column '{col_name}' exceeded signed Int64 range during integer unit "
                    f"conversion at row {position}."
                )
            output.append(scaled_int)
        return pd.Series(output, dtype="Int64", index=series.index, name=series.name)

    @staticmethod
    def _failed(
        context: PipelineContext,
        artifact: DatasetArtifact,
        started_at: datetime,
        code: str,
        message: str,
    ) -> StageResult:
        return StageResult(
            context=context,
            stage=PipelineStage.COLUMN_MAPPING,
            status=ExecutionStatus.FAILED,
            input_artifact=artifact,
            report=None,
            timing=StageTiming(started_at=started_at, finished_at=datetime.now(UTC)),
            error=ExecutionError(code=code, message=message, retryable=False),
        )

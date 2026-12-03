"""Canonical versioned identity descriptors and trusted admission for Shared Core preparation."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import asdict
from types import MappingProxyType
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, PlainValidator

from taqamind.core.interfaces.artifacts import calculate_bytes_sha256

PREPARATION_SCHEMA_VERSION = 1

# Threat model:
# Preparation identity protects against accidental or misconfigured stage composition,
# unapproved subclass behavior overrides, self-declared descriptor impersonation, nested
# collaborator substitution, arbitrary Python callbacks, and post-capture configuration drift
# within the in-process Core orchestrator. Arbitrary untrusted in-process Python execution is
# out of scope as an OS sandbox boundary; non-Core implementations must be explicitly reviewed,
# allowlisted, or expressed through Core's deterministic declarative configuration.


def _freeze_canonical_value(value: Any, *, path: str = "policy") -> Any:
    """Validate and recursively freeze descriptor payloads using MappingProxyType and tuples."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float in preparation descriptor at '{path}'.")
        return value
    if isinstance(value, (list, tuple)):
        return tuple(
            _freeze_canonical_value(item, path=f"{path}[{idx}]") for idx, item in enumerate(value)
        )
    if isinstance(value, (dict, MappingProxyType, Mapping)):
        normalized: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str) or not k:
                raise ValueError(f"Descriptor keys must be non-empty strings at '{path}'.")
            normalized[k] = _freeze_canonical_value(v, path=f"{path}.{k}")
        return MappingProxyType(normalized)
    raise ValueError(
        f"Unsupported non-canonical type '{type(value).__name__}' in preparation descriptor "
        f"at '{path}'."
    )


def _validate_policy_mapping(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, (dict, MappingProxyType, Mapping)):
        raise ValueError("Preparation stage policy must be a mapping.")
    frozen = _freeze_canonical_value(value, path="policy")
    assert isinstance(frozen, MappingProxyType)
    return frozen


def _thaw_canonical_value(value: Any) -> Any:
    if isinstance(value, MappingProxyType):
        return {k: _thaw_canonical_value(v) for k, v in value.items()}
    if isinstance(value, dict):
        return {k: _thaw_canonical_value(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw_canonical_value(item) for item in value]
    return value


FrozenPolicyMapping = Annotated[
    Mapping[str, Any],
    PlainValidator(_validate_policy_mapping),
    PlainSerializer(_thaw_canonical_value, return_type=dict, when_used="json"),
]


class PreparationStageDescriptor(BaseModel):
    """Deeply immutable canonical description of one trusted preparation stage."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        arbitrary_types_allowed=True,
    )

    component: str = Field(min_length=1)
    implementation_version: str = Field(min_length=1)
    policy: FrozenPolicyMapping = Field(default_factory=lambda: MappingProxyType({}))


class PreparationSemanticDescriptor(BaseModel):
    """Versioned deeply immutable canonical identity of end-to-end preparation semantics."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        arbitrary_types_allowed=True,
    )

    schema_version: Literal[1] = PREPARATION_SCHEMA_VERSION
    ingestion: PreparationStageDescriptor
    mapper: PreparationStageDescriptor
    validator: PreparationStageDescriptor
    cleaner: PreparationStageDescriptor
    feature_engineer: PreparationStageDescriptor

    @property
    def canonical_json(self) -> str:
        """Return canonical sorted JSON representation."""
        return json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    @property
    def canonical_json_bytes(self) -> bytes:
        """Return immutable UTF-8 canonical JSON bytes."""
        return self.canonical_json.encode("utf-8")

    @property
    def canonical_sha256(self) -> str:
        """Compute deterministic SHA-256 identity of the preparation pipeline."""
        return calculate_bytes_sha256(self.canonical_json_bytes)

    @classmethod
    def from_canonical_bytes(cls, raw: bytes) -> PreparationSemanticDescriptor:
        """Reconstruct and verify canonical descriptor from immutable UTF-8 JSON bytes."""
        return cls.model_validate_json(raw.decode("utf-8"))


def _require_no_instance_overrides(
    obj: Any,
    *,
    methods: tuple[str, ...],
    stage_name: str,
    role: str,
) -> None:
    inst_dict = getattr(obj, "__dict__", None)
    if not isinstance(inst_dict, dict):
        return
    for name in methods:
        if name in inst_dict:
            raise ValueError(
                f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' {role} "
                f"'{type(obj).__name__}' contains shadowed instance attribute '{name}'."
            )


def _resolve_trusted_stage_descriptor(
    component: Any,
    *,
    base_type: type[Any] | None = None,
    trusted_types: tuple[type[Any], ...] | None = None,
    stage_methods: tuple[str, ...],
    stage_name: str,
) -> PreparationStageDescriptor:
    """Enforce closed trusted-type admission; never grant trust from self-declaration alone."""
    allowed = trusted_types if trusted_types is not None else ((base_type,) if base_type else ())
    if not allowed or type(component) not in allowed:
        raise ValueError(
            f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' component "
            f"'{type(component).__name__}' is not in the reviewed trusted stage allowlist."
        )
    _require_no_instance_overrides(
        component,
        methods=(*stage_methods, "preparation_descriptor"),
        stage_name=stage_name,
        role="component",
    )
    descriptor_fn = getattr(component, "preparation_descriptor", None)
    if not callable(descriptor_fn):
        raise ValueError(
            f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' component "
            f"'{type(component).__name__}' does not expose canonical preparation_descriptor()."
        )
    raw = descriptor_fn()
    if isinstance(raw, PreparationStageDescriptor):
        return raw
    if not isinstance(raw, (dict, MappingProxyType, Mapping)):
        raise ValueError(
            f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' preparation_descriptor() "
            "must return a mapping or PreparationStageDescriptor."
        )
    return PreparationStageDescriptor.model_validate(dict(raw))


def _verify_core_collaborators(services: Any) -> None:
    """Verify exact Core collaborator types and live-vs-cached configuration consistency."""
    from taqamind.core.feature_engineering.feature_engineer import (
        DerivedFeatureSpec,
        DeterministicFeatureEngineer,
    )
    from taqamind.core.feature_engineering.row_local import (
        BinaryExpr,
        ColumnRef,
        ConstantValue,
        DatetimePartExpr,
        SqrtExpr,
        UnitScaleExpr,
        WhereExpr,
    )
    from taqamind.core.ingestion.artifact_csv import csv_configuration_sha256
    from taqamind.core.ingestion.csv_ingestion import CsvDataIngestion
    from taqamind.core.ingestion.resource_policy import CsvResourcePolicy
    from taqamind.core.ingestion.safe_csv import SafeCsvReader
    from taqamind.core.mapping.column_mapper import DeterministicColumnMapper
    from taqamind.core.mapping.unit_conversion import UnitConverter
    from taqamind.core.preprocessing.data_cleaner import ContractDataCleaner
    from taqamind.core.preprocessing.type_conversion import ContractTypeConverter
    from taqamind.core.validation.semantic_validator import (
        ContractSemanticValidator,
        DeclarativeSemanticRule,
    )

    allowed_expr_types = (
        ColumnRef,
        ConstantValue,
        BinaryExpr,
        UnitScaleExpr,
        WhereExpr,
        DatetimePartExpr,
        SqrtExpr,
    )

    def _walk_expr(node: Any) -> None:
        if type(node) not in allowed_expr_types:
            raise ValueError(
                f"UNTRUSTED_PREPARATION_COMPONENT: Unsupported AST node '{type(node).__name__}'."
            )
        if isinstance(node, BinaryExpr):
            _walk_expr(node.left)
            _walk_expr(node.right)
        elif isinstance(node, (UnitScaleExpr, SqrtExpr)):
            _walk_expr(node.operand)
        elif isinstance(node, WhereExpr):
            _walk_expr(node.condition)
            _walk_expr(node.when_true)
            _walk_expr(node.when_false)

    def _check_policy_and_reader(stage: Any, stage_name: str) -> None:
        if type(stage._resource_policy) is not CsvResourcePolicy:
            raise ValueError(
                f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' resource_policy has "
                f"untrusted type '{type(stage._resource_policy).__name__}'."
            )
        if type(stage._reader) is not SafeCsvReader:
            raise ValueError(
                f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' reader has "
                f"untrusted type '{type(stage._reader).__name__}'."
            )
        _require_no_instance_overrides(
            stage._reader,
            methods=("read", "bounded_by"),
            stage_name=stage_name,
            role="reader",
        )
        if (
            stage._reader._max_rows != stage._resource_policy.max_rows
            or stage._reader._max_bytes != stage._resource_policy.max_bytes
            or stage._reader._max_columns != stage._resource_policy.max_columns
            or stage._reader._max_cells != stage._resource_policy.max_cells
        ):
            raise ValueError(
                f"PREPARATION_CONFIGURATION_DRIFT: '{stage_name}' reader policy drifted "
                "from stage policy."
            )

    def _check_type_converter(stage: Any, stage_name: str) -> None:
        if type(stage._converter) is not ContractTypeConverter:
            raise ValueError(
                f"UNTRUSTED_PREPARATION_COMPONENT: '{stage_name}' converter has "
                f"untrusted type '{type(stage._converter).__name__}'."
            )
        _require_no_instance_overrides(
            stage._converter,
            methods=("convert",),
            stage_name=stage_name,
            role="converter",
        )

    # Ingestion checks
    ing = services.ingestion
    if type(ing) is CsvDataIngestion:
        _check_policy_and_reader(ing, "ingestion")
        expected_ing_sha = calculate_bytes_sha256(
            json.dumps(
                {
                    "delimiter": ing._reader._delimiter,
                    "resource_policy": asdict(ing._resource_policy),
                    "reader_version": ing._reader.VERSION,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        if ing._configuration_sha256 != expected_ing_sha:
            raise ValueError(
                "PREPARATION_CONFIGURATION_DRIFT: 'ingestion' runtime configuration drifted."
            )

    # Mapper checks
    mapper = services.mapper
    if type(mapper) is DeterministicColumnMapper:
        _check_policy_and_reader(mapper, "mapper")
        if type(mapper._unit_converter) is not UnitConverter:
            raise ValueError(
                "UNTRUSTED_PREPARATION_COMPONENT: 'mapper' unit converter is not trusted "
                "UnitConverter."
            )
        _require_no_instance_overrides(
            mapper._unit_converter,
            methods=(
                "VERSION",
                "_definitions",
                "normalize_unit",
                "_normalize_effective_unit",
                "resolve",
                "convert_series",
                "convert_integer_series",
                "rules_sha256",
                "effective_rules_sha256",
            ),
            stage_name="mapper",
            role="unit_converter",
        )
        if (
            type(mapper._unit_converter._textile_measurements) is not bool
            or type(mapper._unit_converter._iron_measurements) is not bool
            or type(mapper._unit_converter._food_measurements) is not bool
        ):
            raise ValueError(
                "UNTRUSTED_PREPARATION_COMPONENT: 'mapper' unit converter measurement flags "
                "must be exact booleans."
            )

    # Validator checks
    val = services.validator
    if type(val) is ContractSemanticValidator:
        _check_policy_and_reader(val, "validator")
        _check_type_converter(val, "validator")
        for rule in val._rules:
            if type(rule) is not DeclarativeSemanticRule:
                raise ValueError(
                    "UNTRUSTED_PREPARATION_COMPONENT: DeclarativeSemanticRule subclass is "
                    "not permitted."
                )
            _walk_expr(rule.condition)

    # Cleaner checks
    cleaner = services.cleaner
    if type(cleaner) is ContractDataCleaner:
        _check_policy_and_reader(cleaner, "cleaner")
        _check_type_converter(cleaner, "cleaner")
        expected_cleaner_sha = csv_configuration_sha256(
            cleaner._resource_policy, delimiter=cleaner._reader._delimiter
        )
        if cleaner._configuration_sha256 != expected_cleaner_sha:
            raise ValueError(
                "PREPARATION_CONFIGURATION_DRIFT: 'cleaner' runtime configuration drifted."
            )

    # Feature engineer checks
    eng = services.feature_engineer
    if type(eng) is DeterministicFeatureEngineer:
        _check_policy_and_reader(eng, "feature_engineer")
        _check_type_converter(eng, "feature_engineer")
        if type(eng._allow_missing_optional_dependencies) is not bool:
            raise ValueError(
                "UNTRUSTED_PREPARATION_COMPONENT: 'feature_engineer' optional dependency flag "
                "must be an exact bool."
            )
        if list(eng._specs.keys()) != [s.feature_name for s in eng._ordered_specs]:
            raise ValueError(
                "PREPARATION_CONFIGURATION_DRIFT: 'feature_engineer' spec mapping drifted."
            )
        spec_fp = {}
        for spec in eng._ordered_specs:
            if type(spec) is not DerivedFeatureSpec:
                raise ValueError(
                    "UNTRUSTED_PREPARATION_COMPONENT: DerivedFeatureSpec subclass is not permitted."
                )
            if (
                not spec.is_restricted_row_local
                or spec.transform is None
                or spec.compute is not None
            ):
                raise ValueError(
                    f"UNTRUSTED_PREPARATION_COMPONENT: Derived feature '{spec.feature_name}' "
                    "uses an arbitrary callable and cannot participate in canonical identity."
                )
            _walk_expr(spec.transform)
            if eng._specs.get(spec.feature_name) != spec:
                raise ValueError(
                    "PREPARATION_CONFIGURATION_DRIFT: 'feature_engineer' spec instance drifted."
                )
            spec_fp[spec.feature_name] = spec.transform.model_dump(mode="json")
        expected_eng_extra: dict[str, Any] = {
            "allow_unverified_callbacks": eng._allow_unverified_callbacks,
            "derived_specs": spec_fp,
        }
        if eng._allow_missing_optional_dependencies:
            expected_eng_extra["allow_missing_optional_dependencies"] = True
        expected_eng_sha = csv_configuration_sha256(
            eng._resource_policy,
            delimiter=eng._reader._delimiter,
            extra=expected_eng_extra,
        )
        if eng._configuration_sha256 != expected_eng_sha:
            raise ValueError(
                "PREPARATION_CONFIGURATION_DRIFT: 'feature_engineer' runtime configuration drifted."
            )


def build_preparation_descriptor(services: Any) -> PreparationSemanticDescriptor:
    """Build and verify canonical preparation semantics from explicitly trusted Core stages."""
    from taqamind.core.feature_engineering.feature_engineer import DeterministicFeatureEngineer
    from taqamind.core.ingestion.csv_ingestion import CsvDataIngestion
    from taqamind.core.mapping.column_mapper import DeterministicColumnMapper
    from taqamind.core.preprocessing.data_cleaner import ContractDataCleaner
    from taqamind.core.validation.semantic_validator import ContractSemanticValidator

    _verify_core_collaborators(services)
    ingestion = _resolve_trusted_stage_descriptor(
        services.ingestion,
        trusted_types=(CsvDataIngestion,),
        stage_methods=("ingest",),
        stage_name="ingestion",
    )
    mapper = _resolve_trusted_stage_descriptor(
        services.mapper,
        trusted_types=(DeterministicColumnMapper,),
        stage_methods=("propose_mapping", "apply_mapping"),
        stage_name="mapper",
    )
    validator = _resolve_trusted_stage_descriptor(
        services.validator,
        trusted_types=(ContractSemanticValidator,),
        stage_methods=("validate",),
        stage_name="validator",
    )
    cleaner = _resolve_trusted_stage_descriptor(
        services.cleaner,
        trusted_types=(ContractDataCleaner,),
        stage_methods=("clean",),
        stage_name="cleaner",
    )
    feature_engineer = _resolve_trusted_stage_descriptor(
        services.feature_engineer,
        trusted_types=(DeterministicFeatureEngineer,),
        stage_methods=("engineer",),
        stage_name="feature_engineer",
    )
    _verify_core_collaborators(services)
    return PreparationSemanticDescriptor(
        ingestion=ingestion,
        mapper=mapper,
        validator=validator,
        cleaner=cleaner,
        feature_engineer=feature_engineer,
    )


__all__ = [
    "PREPARATION_SCHEMA_VERSION",
    "PreparationSemanticDescriptor",
    "PreparationStageDescriptor",
    "build_preparation_descriptor",
]

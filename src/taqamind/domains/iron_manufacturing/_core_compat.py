"""Explicit, narrowly scoped Shared Core baseline compatibility helpers.

This module mediates strictly verified runtime capability contracts between the
approved Iron sector parent (`origin/develop` @ 5455cc8) and the published Shared
Core compatibility target (`feature/core/wp05-model-specific-preprocessing` @ 27cce63).

Important distinction:
    Runtime capability detection verifies loaded Python Core interfaces and
    anti-downgrade invariants. It is NOT a substitute for out-of-band Git commit
    verification (`git rev-parse HEAD` / repository provenance checks).

Security and anti-downgrade invariants:
- Never use broad `try/except ImportError` fallbacks that can silently downgrade
  security, leakage, or validation behavior.
- Evaluate the full Shared Core capability contract atomically: any partial,
  inconsistent, or malformed current Core environment raises `CoreCapabilityError`
  instead of silently falling back to historical `develop` paths.
- Never fall back to historical membership registration merely because a REM-02
  API is missing or malformed.
- Never toggle `allow_unverified_callbacks=True` or fall back to legacy Python
  callbacks in a broken current environment.
- Never catch internal Core canonical fingerprint computation errors as
  compatibility signals.
- Validate SHA-256 hexadecimal syntax (`^[a-f0-9]{64}$`) using Core's own
  `SHA256Digest` validator.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, BinaryIO
from uuid import UUID

import pandas as pd
from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetContract
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.ingestion.safe_csv import SafeCsvError, SafeCsvReader
from taqamind.core.interfaces import training_registry as training_registry_iface
from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.dataset import DatasetArtifact
from taqamind.core.interfaces.dataset_registry import RecordLineageRegistry
from taqamind.core.interfaces.ml import ModelTrainer
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.lineage import LocalRecordLineageRegistry
from taqamind.domains.iron_manufacturing.common.hashing import calculate_contract_sha256
from taqamind.domains.iron_manufacturing.config import MAX_UPLOAD_SIZE_BYTES

_SHA256_VALIDATOR: TypeAdapter[str] = TypeAdapter(SHA256Digest)
_VERIFIED_READ_CHUNK_SIZE = 64 * 1024  # 64 KiB bounded chunks (IR-C06)


class CoreCapabilityError(RuntimeError):
    """Raised when Shared Core runtime capabilities are partial, inconsistent, or malformed."""


class CoreBaselineProfile(StrEnum):
    """Verified Shared Core runtime capability profiles supported by this sector."""

    HISTORICAL_DEVELOP = "historical_develop"
    CURRENT_WP05_PLUS = "current_wp05_plus"


@dataclass(frozen=True, slots=True)
class CoreCapabilityContract:
    """Verified runtime capability surface for the loaded Shared Core modules."""

    profile: CoreBaselineProfile
    requires_declarative_transforms: bool
    has_canonical_contract_fingerprint: bool
    has_authoritative_trainer_impl_sha256: bool
    has_rem02_prediction_observations: bool
    has_verified_csv_policy: bool


def validate_sha256_digest(digest: object, *, label: str) -> str:
    """Validate lowercase 64-char SHA-256 hexadecimal syntax via Core's SHA256Digest."""
    if not isinstance(digest, str):
        raise ValueError(f"{label} must be a 64-character lowercase SHA-256 hex string.")
    try:
        return _SHA256_VALIDATOR.validate_python(digest)
    except PydanticValidationError as exc:
        raise ValueError(
            f"{label} must be a valid 64-character lowercase SHA-256 hex string."
        ) from exc


def trainer_has_authoritative_implementation_sha256(trainer: ModelTrainer | type[Any]) -> bool:
    """Return True when the Core trainer type or instance declares `implementation_sha256`."""
    target_type = trainer if isinstance(trainer, type) else type(trainer)
    cls_attr = getattr(target_type, "implementation_sha256", None)
    if isinstance(cls_attr, property) or callable(getattr(cls_attr, "__get__", None)):
        return True
    if not isinstance(trainer, type):
        return "implementation_sha256" in getattr(trainer, "__dict__", {})
    return False


def _inspect_rem02_capability(lineage_registry: RecordLineageRegistry | type[Any]) -> bool:
    """Inspect REM-02 capability strictly; reject partial or malformed APIs."""
    register_fn = getattr(lineage_registry, "register_prediction_observations", None)
    get_fn = getattr(lineage_registry, "get_prediction_observations", None)

    if register_fn is None and get_fn is None:
        return False

    if register_fn is None or get_fn is None:
        raise CoreCapabilityError(
            "Partial REM-02 lineage API detected: both `register_prediction_observations` "
            "and `get_prediction_observations` are required together."
        )

    if not callable(register_fn) or not callable(get_fn):
        raise CoreCapabilityError(
            "Malformed REM-02 lineage API: prediction observation methods must be callable."
        )

    reg_params = inspect.signature(register_fn).parameters
    get_params = inspect.signature(get_fn).parameters
    if "verified_registration" not in reg_params or "dataset_revision_id" not in get_params:
        raise CoreCapabilityError(
            "Malformed REM-02 lineage API signature: missing required `verified_registration` "
            "or `dataset_revision_id` parameter."
        )
    return True


def _inspect_verified_csv_capability() -> bool:
    """Inspect Core verified CSV policy capability strictly without partial fallbacks."""
    has_artifact_csv = importlib.util.find_spec("taqamind.core.ingestion.artifact_csv") is not None
    has_resource_policy = (
        importlib.util.find_spec("taqamind.core.ingestion.resource_policy") is not None
    )

    if not has_artifact_csv and not has_resource_policy:
        return False

    if has_artifact_csv != has_resource_policy:
        raise CoreCapabilityError(
            "Partial verified CSV policy capability detected: both "
            "`taqamind.core.ingestion.artifact_csv` and `resource_policy` are required together."
        )

    artifact_csv = importlib.import_module("taqamind.core.ingestion.artifact_csv")
    resource_policy_mod = importlib.import_module("taqamind.core.ingestion.resource_policy")
    read_fn = getattr(artifact_csv, "read_verified_csv", None)
    policy_fn = getattr(resource_policy_mod, "resolve_internal_csv_policy", None)
    if not callable(read_fn) or not callable(policy_fn):
        raise CoreCapabilityError(
            "Malformed verified CSV policy modules: missing callable `read_verified_csv` "
            "or `resolve_internal_csv_policy`."
        )
    return True


def _inspect_contract_fingerprint_capability() -> bool:
    """Inspect Core canonical contract fingerprint helper without partial fallbacks."""
    core_fn = getattr(training_registry_iface, "calculate_contract_fingerprint", None)
    if core_fn is None:
        return False
    if not callable(core_fn) or len(inspect.signature(core_fn).parameters) < 1:
        raise CoreCapabilityError(
            "Malformed Core `calculate_contract_fingerprint` attribute on training_registry."
        )
    return True


def resolve_core_capability_contract(
    *,
    lineage_registry: RecordLineageRegistry | None = None,
    trainer: ModelTrainer | None = None,
) -> CoreCapabilityContract:
    """Resolve and validate the active Shared Core capability profile atomically.

    Any mix of historical (`develop` @ 5455cc8) and current (`WP05+` @ 27cce63)
    capabilities indicates a broken or partially degraded Core environment and
    raises `CoreCapabilityError` rather than silently downgrading.
    """
    fe_params = inspect.signature(DeterministicFeatureEngineer.__init__).parameters
    requires_declarative = "allow_unverified_callbacks" in fe_params
    has_contract_fp = _inspect_contract_fingerprint_capability()
    core_trainer_has_impl = trainer_has_authoritative_implementation_sha256(ControlledAutoMLTrainer)
    has_rem02 = _inspect_rem02_capability(
        lineage_registry if lineage_registry is not None else LocalRecordLineageRegistry
    )
    has_verified_csv = _inspect_verified_csv_capability()

    capability_flags = (
        requires_declarative,
        has_contract_fp,
        core_trainer_has_impl,
        has_rem02,
        has_verified_csv,
    )

    if all(capability_flags):
        if trainer is not None and not trainer_has_authoritative_implementation_sha256(trainer):
            raise CoreCapabilityError(
                "Current WP05+ Core environment requires trainer to declare an authoritative "
                "`implementation_sha256`; legacy fallback hashing is prohibited."
            )
        return CoreCapabilityContract(
            profile=CoreBaselineProfile.CURRENT_WP05_PLUS,
            requires_declarative_transforms=True,
            has_canonical_contract_fingerprint=True,
            has_authoritative_trainer_impl_sha256=True,
            has_rem02_prediction_observations=True,
            has_verified_csv_policy=True,
        )

    if not any(capability_flags):
        return CoreCapabilityContract(
            profile=CoreBaselineProfile.HISTORICAL_DEVELOP,
            requires_declarative_transforms=False,
            has_canonical_contract_fingerprint=False,
            has_authoritative_trainer_impl_sha256=False,
            has_rem02_prediction_observations=False,
            has_verified_csv_policy=False,
        )

    raise CoreCapabilityError(
        "Inconsistent or partial Shared Core capability set detected; refusing silent downgrade "
        "(requires_declarative="
        f"{requires_declarative}, has_contract_fp={has_contract_fp}, "
        f"core_trainer_impl={core_trainer_has_impl}, has_rem02={has_rem02}, "
        f"has_verified_csv={has_verified_csv})."
    )


def core_requires_declarative_transforms() -> bool:
    """Return True iff the verified capability profile enforces WP05+ declarative transforms."""
    return resolve_core_capability_contract().profile == CoreBaselineProfile.CURRENT_WP05_PLUS


def calculate_authoritative_contract_sha256(contract: DatasetContract) -> str:
    """Return Core's authoritative contract fingerprint on WP05+, else historical hash.

    Never catches internal `calculate_contract_fingerprint` errors as compatibility
    signals and always validates SHA-256 hexadecimal syntax.
    """
    profile = resolve_core_capability_contract()
    if profile.has_canonical_contract_fingerprint:
        digest = training_registry_iface.calculate_contract_fingerprint(contract)  # type: ignore[attr-defined]
        return validate_sha256_digest(
            digest,
            label="Core calculate_contract_fingerprint",
        )
    return validate_sha256_digest(
        calculate_contract_sha256(contract),
        label="Domain calculate_contract_sha256",
    )


def resolve_trainer_implementation_sha256(
    trainer: ModelTrainer,
    *,
    legacy_fallback_fn: Callable[[], str],
) -> str:
    """Resolve implementation_sha256 from Core trainer on WP05+, or explicit develop helper.

    Never falls back to legacy hashing when Core requires WP05+ authoritative identity
    or when the trainer itself claims an authoritative `implementation_sha256`.
    """
    profile = resolve_core_capability_contract(trainer=trainer)
    if profile.profile == CoreBaselineProfile.CURRENT_WP05_PLUS:
        digest = trainer.implementation_sha256  # type: ignore[attr-defined]
        return validate_sha256_digest(
            digest,
            label="Authoritative Core trainer.implementation_sha256",
        )
    if trainer_has_authoritative_implementation_sha256(trainer):
        digest = trainer.implementation_sha256  # type: ignore[attr-defined]
        validate_sha256_digest(
            digest,
            label="Trainer implementation_sha256",
        )
        raise CoreCapabilityError(
            "Trainer declares `implementation_sha256` under historical_develop Core profile."
        )
    return validate_sha256_digest(
        legacy_fallback_fn(),
        label="Legacy trainer implementation_sha256",
    )


def core_uses_rem02_prediction_observations(lineage_registry: RecordLineageRegistry) -> bool:
    """Return True iff the verified Core profile + registry supports REM-02 observations."""
    profile = resolve_core_capability_contract(lineage_registry=lineage_registry)
    return profile.has_rem02_prediction_observations


def core_supports_verified_csv_policy() -> bool:
    """Return True iff the verified Core profile supports read_verified_csv + CsvResourcePolicy."""
    return resolve_core_capability_contract().has_verified_csv_policy


def _read_stream_bounded_chunks(
    stream: BinaryIO,
    *,
    max_bytes: int,
    chunk_size: int = _VERIFIED_READ_CHUNK_SIZE,
) -> bytes:
    """Read verified stream in bounded chunks to avoid large CPython pre-allocations (IR-C06)."""
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")
    if type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer.")

    buffer = bytearray()
    while True:
        remaining = max_bytes - len(buffer)
        read_size = min(chunk_size, remaining + 1)
        chunk = stream.read(read_size)
        if not chunk:
            break
        if len(chunk) > remaining:
            raise SafeCsvError(
                "CSV_BYTE_LIMIT_EXCEEDED",
                f"Artifact stream exceeded byte limit ({max_bytes} bytes).",
            )
        buffer.extend(chunk)
    return bytes(buffer)


def read_verified_artifact_dataframe(
    storage: DatasetArtifactStorage,
    factory_id: UUID,
    artifact: DatasetArtifact,
    *,
    max_bytes: int = MAX_UPLOAD_SIZE_BYTES,
) -> pd.DataFrame:
    """Read a verified CSV artifact via Core SafeCsvReader with pre-open byte bounds.

    - On WP05+: uses Core `resolve_internal_csv_policy` + `read_verified_csv` + `SafeCsvReader`
      directly (zero silent downgrade).
    - On `develop` (5455cc8): verifies `artifact.reference.size_bytes <= max_bytes` before
      opening, reads stream in bounded 64 KiB chunks (`_read_stream_bounded_chunks`), and
      parses losslessly with Core `SafeCsvReader(max_bytes=max_bytes)`.
    """
    if artifact.reference.size_bytes > max_bytes:
        raise SafeCsvError(
            "CSV_BYTE_LIMIT_EXCEEDED",
            f"Artifact size ({artifact.reference.size_bytes} bytes) exceeds limit "
            f"({max_bytes} bytes).",
        )

    profile = resolve_core_capability_contract()
    if profile.has_verified_csv_policy:
        artifact_csv = importlib.import_module("taqamind.core.ingestion.artifact_csv")
        resource_policy_mod = importlib.import_module("taqamind.core.ingestion.resource_policy")
        policy = resource_policy_mod.resolve_internal_csv_policy(None)
        reader = SafeCsvReader(max_bytes=max_bytes).bounded_by(policy)
        effective_policy = (
            policy
            if max_bytes >= policy.max_bytes
            else resource_policy_mod.resolve_internal_csv_policy(
                resource_policy_mod.CsvResourcePolicy(
                    max_bytes=max_bytes,
                    max_rows=policy.max_rows,
                    max_columns=policy.max_columns,
                    max_cells=policy.max_cells,
                )
            )
        )
        return artifact_csv.read_verified_csv(
            storage=storage,
            factory_id=factory_id,
            reference=artifact.reference,
            reader=reader,
            policy=effective_policy,
        )

    with storage.open_verified(factory_id=factory_id, reference=artifact.reference) as stream:
        raw_bytes = _read_stream_bounded_chunks(stream, max_bytes=max_bytes)
    reader = SafeCsvReader(max_bytes=max_bytes)
    return reader.read(raw_bytes)


__all__ = [
    "CoreBaselineProfile",
    "CoreCapabilityContract",
    "CoreCapabilityError",
    "calculate_authoritative_contract_sha256",
    "core_requires_declarative_transforms",
    "core_supports_verified_csv_policy",
    "core_uses_rem02_prediction_observations",
    "read_verified_artifact_dataframe",
    "resolve_core_capability_contract",
    "resolve_trainer_implementation_sha256",
    "trainer_has_authoritative_implementation_sha256",
    "validate_sha256_digest",
]

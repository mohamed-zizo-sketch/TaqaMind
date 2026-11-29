"""Dependency-neutral canonical fingerprint serialization (v1, legacy v2, authoritative v3)."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import date
from enum import StrEnum

from taqamind.core.contracts.enums import DataType
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256

FINGERPRINT_VERSION_V1 = "1.0.0"
FINGERPRINT_VERSION_V2 = "2.0.0"
FINGERPRINT_VERSION_V3 = "3.0.0"

SUPPORTED_FINGERPRINT_VERSIONS = frozenset(
    {
        FINGERPRINT_VERSION_V1,
        FINGERPRINT_VERSION_V2,
        FINGERPRINT_VERSION_V3,
    }
)

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_FEATURE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CANONICAL_INT_RE = re.compile(r"^(?:0|-?[1-9][0-9]*)$")
_CANONICAL_DATE_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_CANONICAL_DATETIME_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{6}|[0-9]{9}))?Z$"
)
_VALID_DATA_TYPE_VALUES = frozenset(dt.value for dt in DataType)

FingerprintScalar = str | int | float | bool | None


class FingerprintFormat(StrEnum):
    """Explicit serialization format used to compute a stored fingerprint digest."""

    LEGACY_V1 = "legacy_v1"
    LEGACY_V2_TYPED_DICT = "legacy_v2_typed_dict"
    LEGACY_V2_TOKEN_PAIR = "legacy_v2_token_pair"
    CANONICAL_V3 = "canonical_v3"
    UNKNOWN = "unknown"


class CanonicalTypeTag(StrEnum):
    """Explicit canonical value type tags in v3 fingerprint payloads."""

    NULL = "null"
    STR = "str"
    CAT = "cat"
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    DATE = "date"
    DATETIME = "datetime"


_VALID_TYPE_TAGS = frozenset(tag.value for tag in CanonicalTypeTag)
_DATA_TYPE_TO_V3_TAG: dict[str, str] = {
    DataType.STRING.value: CanonicalTypeTag.STR.value,
    DataType.CATEGORY.value: CanonicalTypeTag.CAT.value,
    DataType.INTEGER.value: CanonicalTypeTag.INT.value,
    DataType.FLOAT.value: CanonicalTypeTag.FLOAT.value,
    DataType.BOOLEAN.value: CanonicalTypeTag.BOOL.value,
    DataType.DATE.value: CanonicalTypeTag.DATE.value,
    DataType.DATETIME.value: CanonicalTypeTag.DATETIME.value,
}


def _validate_feature_name(name: str, *, context_label: str = "field") -> None:
    if (
        not isinstance(name, str)
        or not (1 <= len(name) <= 128)
        or not _FEATURE_NAME_RE.fullmatch(name)
    ):
        raise ValueError(f"Invalid {context_label} name '{name}' for fingerprint serialization.")


def _validate_namespace(namespace: str) -> None:
    if not isinstance(namespace, str) or not namespace.strip():
        raise ValueError("Fingerprint namespace cannot be empty.")


def _validate_canonical_text_str(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{label} value must be a non-empty trimmed str.")
    return value


def _validate_canonical_int_str(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not _CANONICAL_INT_RE.fullmatch(value):
        raise ValueError(f"{label} value must be a canonical signed Int64 decimal str.")
    parsed = int(value)
    if not _INT64_MIN <= parsed <= _INT64_MAX:
        raise ValueError(f"{label} value is outside signed 64-bit integer range.")
    return value


def _validate_canonical_float_hex(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{label} value must be a canonical binary64 hex str.")
    try:
        parsed = float.fromhex(value)
    except ValueError as exc:
        raise ValueError(f"{label} value '{value}' is not a valid binary64 hex str.") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{label} value must be finite.")
    if parsed == 0.0 and math.copysign(1.0, parsed) < 0.0:
        raise ValueError(f"{label} value cannot use negative-zero encoding '{value}'.")
    if parsed.hex() != value:
        raise ValueError(f"{label} value '{value}' is not in canonical Python binary64 hex format.")
    return value


def _validate_canonical_date_str(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} value must be a canonical YYYY-MM-DD str.")
    match = _CANONICAL_DATE_RE.fullmatch(value)
    if match is None:
        raise ValueError(f"{label} value '{value}' must match canonical YYYY-MM-DD format.")
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    try:
        parsed = date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"{label} value '{value}' is not a valid calendar date.") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{label} value '{value}' is not in canonical YYYY-MM-DD format.")
    return value


def _validate_canonical_datetime_str(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} value must be a canonical UTC ISO datetime str.")
    match = _CANONICAL_DATETIME_RE.fullmatch(value)
    if match is None:
        raise ValueError(
            f"{label} value '{value}' must match canonical UTC ISO format "
            "'YYYY-MM-DDTHH:MM:SS[.ffffff|.fffffffff]Z'."
        )
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    hour, minute, second = int(match.group(4)), int(match.group(5)), int(match.group(6))
    frac = match.group(7)
    try:
        date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"{label} value '{value}' contains an invalid calendar date.") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise ValueError(f"{label} value '{value}' contains invalid time components.")
    if frac is not None:
        if len(frac) == 6 and frac == "000000":
            raise ValueError(
                f"{label} value '{value}' must omit all-zero microsecond fractional digits."
            )
        if len(frac) == 9 and frac[6:] == "000":
            raise ValueError(f"{label} value '{value}' must omit trailing-zero nanosecond digits.")
    return value


def encode_canonical_v3_value(
    value: FingerprintScalar,
    *,
    data_type: DataType | None = None,
) -> dict[str, object]:
    """Encode one validated scalar into an authoritative v3 typed JSON object.

    API boundary policy:
    - Float ``-0.0`` is normalized to ``+0.0`` (``"0x0.0p+0"``) to reflect IEEE-754 equality.
    - All other noncanonical inputs (blank/untrimmed text, out-of-range integers, bool-as-number,
      non-finite floats, invalid calendar dates, noncanonical or non-UTC datetimes) are rejected.
    """
    if value is None:
        return {"t": CanonicalTypeTag.NULL.value, "v": None}

    if data_type is not None:
        if data_type == DataType.STRING:
            validated = _validate_canonical_text_str(value, label="STRING fingerprint field")
            return {"t": CanonicalTypeTag.STR.value, "v": validated}
        if data_type == DataType.CATEGORY:
            validated = _validate_canonical_text_str(value, label="CATEGORY fingerprint field")
            return {"t": CanonicalTypeTag.CAT.value, "v": validated}
        if data_type == DataType.INTEGER:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("INTEGER fingerprint field requires a non-bool int value.")
            if not _INT64_MIN <= value <= _INT64_MAX:
                raise ValueError("INTEGER fingerprint value is outside signed 64-bit range.")
            return {"t": CanonicalTypeTag.INT.value, "v": str(value)}
        if data_type == DataType.FLOAT:
            if isinstance(value, bool) or not isinstance(value, float):
                raise ValueError("FLOAT fingerprint field requires a finite float value.")
            if not math.isfinite(value):
                raise ValueError("FLOAT fingerprint value must be finite.")
            normalized = 0.0 if value == 0.0 else value
            return {"t": CanonicalTypeTag.FLOAT.value, "v": normalized.hex()}
        if data_type == DataType.BOOLEAN:
            if not isinstance(value, bool):
                raise ValueError("BOOLEAN fingerprint field requires a bool value.")
            return {"t": CanonicalTypeTag.BOOL.value, "v": value}
        if data_type == DataType.DATE:
            validated = _validate_canonical_date_str(value, label="DATE fingerprint field")
            return {"t": CanonicalTypeTag.DATE.value, "v": validated}
        if data_type == DataType.DATETIME:
            validated = _validate_canonical_datetime_str(value, label="DATETIME fingerprint field")
            return {"t": CanonicalTypeTag.DATETIME.value, "v": validated}
        raise ValueError(f"Unsupported fingerprint DataType '{data_type.value}'.")

    # When data_type is omitted, never infer DATE/DATETIME/CATEGORY from bare strings.
    if isinstance(value, bool):
        return {"t": CanonicalTypeTag.BOOL.value, "v": value}
    if isinstance(value, int):
        if not _INT64_MIN <= value <= _INT64_MAX:
            raise ValueError("Integer fingerprint value is outside signed 64-bit range.")
        return {"t": CanonicalTypeTag.INT.value, "v": str(value)}
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Float fingerprint value must be finite.")
        normalized = 0.0 if value == 0.0 else value
        return {"t": CanonicalTypeTag.FLOAT.value, "v": normalized.hex()}
    if isinstance(value, str):
        validated = _validate_canonical_text_str(value, label="String fingerprint field")
        return {"t": CanonicalTypeTag.STR.value, "v": validated}
    raise ValueError(f"Unsupported fingerprint value type '{type(value).__name__}'.")


def _validate_v3_encoded_entry(name: str, encoded: Mapping[str, object]) -> dict[str, object]:
    """Strictly validate one pre-encoded v3 ``{"t": ..., "v": ...}`` entry without normalizing."""
    if not isinstance(encoded, Mapping) or set(encoded.keys()) != {"t", "v"}:
        raise ValueError(f"Encoded v3 field '{name}' must be a mapping with keys 't' and 'v'.")
    tag = encoded["t"]
    val = encoded["v"]
    if not isinstance(tag, str) or tag not in _VALID_TYPE_TAGS:
        raise ValueError(f"Unsupported v3 type tag '{tag}' for field '{name}'.")

    label = f"Encoded v3 field '{name}' (tag '{tag}')"
    if tag == CanonicalTypeTag.NULL.value:
        if val is not None:
            raise ValueError(f"Null v3 field '{name}' must have value None.")
    elif tag == CanonicalTypeTag.BOOL.value:
        if not isinstance(val, bool):
            raise ValueError(f"Bool v3 field '{name}' must have a bool value.")
    elif tag in {CanonicalTypeTag.STR.value, CanonicalTypeTag.CAT.value}:
        _validate_canonical_text_str(val, label=label)
    elif tag == CanonicalTypeTag.INT.value:
        _validate_canonical_int_str(val, label=label)
    elif tag == CanonicalTypeTag.FLOAT.value:
        _validate_canonical_float_hex(val, label=label)
    elif tag == CanonicalTypeTag.DATE.value:
        _validate_canonical_date_str(val, label=label)
    elif tag == CanonicalTypeTag.DATETIME.value:
        _validate_canonical_datetime_str(val, label=label)
    return {"t": tag, "v": val}


def _normalize_schema_provenance(
    schema_provenance: Sequence[Sequence[str]],
) -> list[list[str]]:
    if not schema_provenance:
        raise ValueError("schema_provenance cannot be empty when explicitly provided.")
    normalized: list[list[str]] = []
    seen_cols: set[str] = set()
    for item in schema_provenance:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(
                "Each schema_provenance entry must be a (column_name, data_type) pair."
            )
        col_name, dtype_name = item[0], item[1]
        _validate_feature_name(col_name, context_label="schema_provenance column")
        if col_name in seen_cols:
            raise ValueError(f"Duplicate column '{col_name}' in schema_provenance.")
        if not isinstance(dtype_name, str) or dtype_name not in _VALID_DATA_TYPE_VALUES:
            raise ValueError(
                f"Invalid DataType '{dtype_name}' in schema_provenance for column '{col_name}'."
            )
        seen_cols.add(col_name)
        normalized.append([col_name, dtype_name])
    normalized.sort(key=lambda pair: pair[0])
    return normalized


def _validate_schema_provenance_consistency(
    normalized_schema: Sequence[Sequence[str]],
    encoded_fields: Mapping[str, Mapping[str, object]],
) -> None:
    """Verify exact 1-to-1 field coverage and DataType-to-tag compatibility."""
    schema_map = {pair[0]: pair[1] for pair in normalized_schema}
    schema_cols = set(schema_map)
    field_cols = set(encoded_fields)

    extra_in_schema = sorted(schema_cols - field_cols)
    if extra_in_schema:
        raise ValueError(
            "SCHEMA_PROVENANCE_MISMATCH: schema_provenance references nonexistent "
            f"field(s): {extra_in_schema}."
        )

    missing_in_schema = sorted(field_cols - schema_cols)
    if missing_in_schema:
        raise ValueError(
            "SCHEMA_PROVENANCE_MISMATCH: schema_provenance is missing payload "
            f"field(s): {missing_in_schema}."
        )

    for col_name, dtype_name in normalized_schema:
        actual_tag = encoded_fields[col_name]["t"]
        if actual_tag == CanonicalTypeTag.NULL.value:
            continue
        expected_tag = _DATA_TYPE_TO_V3_TAG[dtype_name]
        if actual_tag != expected_tag:
            raise ValueError(
                f"SCHEMA_PROVENANCE_MISMATCH: Field '{col_name}' declares DataType "
                f"'{dtype_name}' (expected tag '{expected_tag}'), got tag '{actual_tag}'."
            )


def serialize_canonical_v3_payload(
    *,
    namespace: str,
    fields: Mapping[str, Mapping[str, object]] | Sequence[tuple[str, Mapping[str, object]]],
    schema_provenance: Sequence[Sequence[str]] | None = None,
    version: str = FINGERPRINT_VERSION_V3,
) -> bytes:
    """Serialize authoritative v3 canonical UTF-8 JSON bytes deterministically.

    Rejects all noncanonical pre-encoded entries and enforces exact schema-to-field
    consistency when ``schema_provenance`` is provided.
    """
    if version != FINGERPRINT_VERSION_V3:
        raise ValueError(
            f"UNSUPPORTED_FINGERPRINT_VERSION: '{version}'. "
            f"Canonical v3 serializer requires '{FINGERPRINT_VERSION_V3}'."
        )
    _validate_namespace(namespace)

    if isinstance(fields, Mapping):
        raw_items = list(fields.items())
    else:
        raw_items = list(fields)

    if not raw_items:
        raise ValueError("Fingerprint requires at least one field.")

    encoded_fields: dict[str, dict[str, object]] = {}
    for name, encoded in raw_items:
        _validate_feature_name(name)
        if name in encoded_fields:
            raise ValueError("Fingerprint field names must be unique.")
        encoded_fields[name] = _validate_v3_encoded_entry(name, encoded)

    payload: dict[str, object] = {
        "fields": {name: encoded_fields[name] for name in sorted(encoded_fields)},
        "namespace": namespace,
        "version": FINGERPRINT_VERSION_V3,
    }
    if schema_provenance is not None:
        normalized_schema = _normalize_schema_provenance(schema_provenance)
        _validate_schema_provenance_consistency(normalized_schema, encoded_fields)
        payload["schema"] = normalized_schema

    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def hash_canonical_v3_row(
    *,
    namespace: str,
    fields: Mapping[str, Mapping[str, object]] | Sequence[tuple[str, Mapping[str, object]]],
    schema_provenance: Sequence[Sequence[str]] | None = None,
    version: str = FINGERPRINT_VERSION_V3,
) -> str:
    """Compute the single authoritative SHA-256 v3 fingerprint."""
    canonical_bytes = serialize_canonical_v3_payload(
        namespace=namespace,
        fields=fields,
        schema_provenance=schema_provenance,
        version=version,
    )
    return calculate_bytes_sha256(canonical_bytes)


def encode_legacy_v2_typed_dict_value(value: FingerprintScalar) -> dict[str, object]:
    """Historical v2 typed-dict encoder preserved strictly for legacy compatibility."""
    if value is None:
        return {"t": "null", "v": None}
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        return {"t": "int", "v": str(value)}
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Float fingerprint value must be finite.")
        normalized = 0.0 if value == 0.0 else value
        return {"t": "float", "v": normalized.hex()}
    return {"t": "str", "v": value}


def hash_legacy_v1_payload(
    *,
    namespace: str,
    fields: Sequence[tuple[str, FingerprintScalar]],
) -> str:
    """Historical v1 (1.0.0) JSON serializer preserved unchanged for backward compatibility."""
    _validate_namespace(namespace)
    if not fields:
        raise ValueError("Fingerprint requires at least one field.")
    names = [name for name, _ in fields]
    if len(names) != len(set(names)):
        raise ValueError("Fingerprint field names must be unique.")
    payload = {
        "namespace": namespace,
        "version": FINGERPRINT_VERSION_V1,
        "fields": {name: value for name, value in fields},
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return calculate_bytes_sha256(canonical)


def hash_legacy_v2_typed_dict_payload(
    *,
    namespace: str,
    fields: Sequence[tuple[str, FingerprintScalar]],
) -> str:
    """Historical v2 typed-dict (2.0.0) serializer preserved unchanged for legacy verification."""
    _validate_namespace(namespace)
    if not fields:
        raise ValueError("Fingerprint requires at least one field.")
    names = [name for name, _ in fields]
    if len(names) != len(set(names)):
        raise ValueError("Fingerprint field names must be unique.")
    payload = {
        "namespace": namespace,
        "version": FINGERPRINT_VERSION_V2,
        "fields": {name: encode_legacy_v2_typed_dict_value(value) for name, value in fields},
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return calculate_bytes_sha256(canonical)


def hash_legacy_v2_token_pair_payload(
    *,
    namespace: str,
    field_pairs: Sequence[tuple[str, str]],
    schema_provenance: Sequence[Sequence[str]] | None = None,
    version: str = FINGERPRINT_VERSION_V2,
) -> str:
    """Historical v2 token-pair (2.0.0) serializer preserved unchanged for legacy verification."""
    if version != FINGERPRINT_VERSION_V2:
        raise ValueError(
            f"UNSUPPORTED_FINGERPRINT_VERSION: '{version}'. "
            f"Historical v2 token-pair serializer requires '{FINGERPRINT_VERSION_V2}'."
        )
    _validate_namespace(namespace)
    payload: dict[str, object] = {
        "fields": list(field_pairs),
        "namespace": namespace,
        "version": FINGERPRINT_VERSION_V2,
    }
    if schema_provenance is not None:
        payload["schema"] = [list(pair) for pair in schema_provenance]
    encoded = json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return calculate_bytes_sha256(encoded)


__all__ = [
    "CanonicalTypeTag",
    "FINGERPRINT_VERSION_V1",
    "FINGERPRINT_VERSION_V2",
    "FINGERPRINT_VERSION_V3",
    "FingerprintFormat",
    "FingerprintScalar",
    "SUPPORTED_FINGERPRINT_VERSIONS",
    "encode_canonical_v3_value",
    "encode_legacy_v2_typed_dict_value",
    "hash_canonical_v3_row",
    "hash_legacy_v1_payload",
    "hash_legacy_v2_token_pair_payload",
    "hash_legacy_v2_typed_dict_payload",
    "serialize_canonical_v3_payload",
]

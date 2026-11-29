"""Shared contract-driven column canonicalization and canonical duplicate key detection."""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from taqamind.core.contracts.dataset import DatasetContract
from taqamind.core.contracts.enums import DataType
from taqamind.core.contracts.feature import FeatureContract
from taqamind.core.interfaces.fingerprint import CanonicalTypeTag
from taqamind.core.preprocessing.missing_values import normalize_text_missing
from taqamind.core.preprocessing.type_conversion import ContractTypeConverter


class CanonicalizationError(ValueError):
    """Structured error raised when a column fails contract canonicalization."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        column: str,
        invalid_positions: tuple[int, ...] = (),
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.column = column
        self.invalid_positions = invalid_positions


@dataclass(frozen=True, slots=True)
class CanonicalizedColumn:
    """Validated canonical values, authoritative v3 entries, and legacy encodings for a column."""

    name: str
    data_type: DataType
    values: list[str | int | float | bool | None]
    v3_encoded: list[dict[str, object]]
    v2_tokens: list[str]
    legacy_values: list[str | int | float | bool | None]


def canonicalize_column(
    series: pd.Series,
    feature: FeatureContract,
    *,
    converter: ContractTypeConverter | None = None,
) -> CanonicalizedColumn:
    """Validate and canonicalize a column using WP01 ContractTypeConverter."""
    conv = converter or ContractTypeConverter()
    normalized = normalize_text_missing(series, data_type=feature.data_type)
    result = conv.convert(normalized, data_type=feature.data_type)
    if not result.is_valid:
        raise CanonicalizationError(
            "INVALID_FINGERPRINT_INPUT",
            f"Column '{feature.name}' contains invalid values for '{feature.data_type.value}'.",
            column=feature.name,
            invalid_positions=result.invalid_positions,
        )

    raw_list = result.values.tolist()
    values: list[str | int | float | bool | None] = []
    v3_encoded: list[dict[str, object]] = []
    v2_tokens: list[str] = []
    legacy_values: list[str | int | float | bool | None] = []

    dt = feature.data_type
    allowed_set = (
        set(feature.constraints.allowed_values)
        if dt == DataType.CATEGORY and feature.constraints.allowed_values is not None
        else None
    )
    bad_allowed: list[int] = []

    if dt == DataType.STRING:
        tag = CanonicalTypeTag.STR.value
        for val in raw_list:
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                s = str(val).strip()
                values.append(s)
                v3_encoded.append({"t": tag, "v": s})
                v2_tokens.append(f"str:{s}")
                legacy_values.append(s)
    elif dt == DataType.CATEGORY:
        tag = CanonicalTypeTag.CAT.value
        for idx, val in enumerate(raw_list):
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                s = str(val).strip()
                if allowed_set is not None and s not in allowed_set:
                    bad_allowed.append(idx)
                values.append(s)
                v3_encoded.append({"t": tag, "v": s})
                v2_tokens.append(f"cat:{s}")
                legacy_values.append(s)
        if bad_allowed:
            raise CanonicalizationError(
                "INVALID_FINGERPRINT_INPUT",
                f"Column '{feature.name}' contains values outside allowed categories.",
                column=feature.name,
                invalid_positions=tuple(bad_allowed),
            )
    elif dt == DataType.INTEGER:
        tag = CanonicalTypeTag.INT.value
        for val in raw_list:
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                iv = int(val)
                ivs = str(iv)
                values.append(iv)
                v3_encoded.append({"t": tag, "v": ivs})
                v2_tokens.append(f"int:{ivs}")
                legacy_values.append(iv)
    elif dt == DataType.FLOAT:
        tag = CanonicalTypeTag.FLOAT.value
        for idx, val in enumerate(raw_list):
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                fv = float(val)
                if not math.isfinite(fv):
                    raise CanonicalizationError(
                        "INVALID_FINGERPRINT_INPUT",
                        f"Column '{feature.name}' contains non-finite float values.",
                        column=feature.name,
                        invalid_positions=(idx,),
                    )
                if fv == 0.0:
                    fv = 0.0
                fhex = fv.hex()
                values.append(fv)
                v3_encoded.append({"t": tag, "v": fhex})
                v2_tokens.append(f"float:{fhex}")
                legacy_values.append(round(fv, 9))
    elif dt == DataType.BOOLEAN:
        tag = CanonicalTypeTag.BOOL.value
        for val in raw_list:
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                bv = bool(val)
                values.append(bv)
                v3_encoded.append({"t": tag, "v": bv})
                v2_tokens.append("bool:true" if bv else "bool:false")
                legacy_values.append(bv)
    elif dt == DataType.DATE:
        tag = CanonicalTypeTag.DATE.value
        for val in raw_list:
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                dv = str(val)
                values.append(dv)
                v3_encoded.append({"t": tag, "v": dv})
                v2_tokens.append(f"date:{dv}")
                legacy_values.append(dv)
    elif dt == DataType.DATETIME:
        tag = CanonicalTypeTag.DATETIME.value
        for val in raw_list:
            if pd.isna(val):
                values.append(None)
                v3_encoded.append({"t": CanonicalTypeTag.NULL.value, "v": None})
                v2_tokens.append("null")
                legacy_values.append(None)
            else:
                dtv = str(val)
                values.append(dtv)
                v3_encoded.append({"t": tag, "v": dtv})
                v2_tokens.append(f"datetime:{dtv}")
                legacy_values.append(dtv)
    else:
        raise CanonicalizationError(
            "INVALID_FINGERPRINT_INPUT",
            f"Unsupported data type '{dt.value}' for canonicalization.",
            column=feature.name,
        )

    return CanonicalizedColumn(
        name=feature.name,
        data_type=dt,
        values=values,
        v3_encoded=v3_encoded,
        v2_tokens=v2_tokens,
        legacy_values=legacy_values,
    )


def _canonicalize_key_column_permissive(
    series: pd.Series,
    feature: FeatureContract,
    *,
    converter: ContractTypeConverter,
) -> tuple[list[tuple[str, object] | None], set[int]]:
    """Canonicalize one business key column without letting invalid rows suppress valid rows."""
    normalized = normalize_text_missing(series, data_type=feature.data_type)
    result = converter.convert(normalized, data_type=feature.data_type)
    invalid_positions = set(result.invalid_positions)
    raw_list = result.values.tolist()
    dt = feature.data_type
    allowed_set = (
        set(feature.constraints.allowed_values)
        if dt == DataType.CATEGORY and feature.constraints.allowed_values is not None
        else None
    )

    tokens: list[tuple[str, object] | None] = []
    for idx, val in enumerate(raw_list):
        if idx in invalid_positions or pd.isna(val):
            tokens.append(None)
            continue
        if dt == DataType.STRING:
            tokens.append((CanonicalTypeTag.STR.value, str(val).strip()))
        elif dt == DataType.CATEGORY:
            s = str(val).strip()
            if allowed_set is not None and s not in allowed_set:
                invalid_positions.add(idx)
                tokens.append(None)
            else:
                tokens.append((CanonicalTypeTag.CAT.value, s))
        elif dt == DataType.INTEGER:
            tokens.append((CanonicalTypeTag.INT.value, str(int(val))))
        elif dt == DataType.FLOAT:
            fv = float(val)
            if not math.isfinite(fv):
                invalid_positions.add(idx)
                tokens.append(None)
            else:
                if fv == 0.0:
                    fv = 0.0
                tokens.append((CanonicalTypeTag.FLOAT.value, fv.hex()))
        elif dt == DataType.BOOLEAN:
            tokens.append((CanonicalTypeTag.BOOL.value, bool(val)))
        elif dt == DataType.DATE:
            tokens.append((CanonicalTypeTag.DATE.value, str(val)))
        elif dt == DataType.DATETIME:
            tokens.append((CanonicalTypeTag.DATETIME.value, str(val)))
        else:
            invalid_positions.add(idx)
            tokens.append(None)
    return tokens, invalid_positions


def find_duplicate_canonical_business_keys(
    df: pd.DataFrame,
    contract: DatasetContract,
    *,
    converter: ContractTypeConverter | None = None,
) -> tuple[int, ...]:
    """Return zero-based physical row positions of duplicate valid canonical business keys.

    Malformed or missing key rows are excluded from duplicate matching (so column validation
    reports them separately) without suppressing valid duplicate business keys elsewhere in
    the same DataFrame.
    """
    if df.empty or not contract.business_keys:
        return ()
    if not all(key in df.columns for key in contract.business_keys):
        return ()

    col_map = contract.column_map
    conv = converter or ContractTypeConverter()
    per_col_tokens: list[list[tuple[str, object] | None]] = []
    invalid_rows: set[int] = set()

    for key in contract.business_keys:
        tokens, col_invalid = _canonicalize_key_column_permissive(
            df[key], col_map[key], converter=conv
        )
        per_col_tokens.append(tokens)
        invalid_rows.update(col_invalid)

    seen: set[tuple[tuple[str, object], ...]] = set()
    dup_positions: list[int] = []
    for idx in range(len(df)):
        if idx in invalid_rows:
            continue
        row_tokens = tuple(col_tokens[idx] for col_tokens in per_col_tokens)
        if any(token is None for token in row_tokens):
            continue
        comparable_key = tuple(token for token in row_tokens if token is not None)
        if comparable_key in seen:
            dup_positions.append(idx)
        else:
            seen.add(comparable_key)
    return tuple(dup_positions)


__all__ = [
    "CanonicalizationError",
    "CanonicalizedColumn",
    "canonicalize_column",
    "find_duplicate_canonical_business_keys",
]

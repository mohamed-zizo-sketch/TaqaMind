"""Context-independent canonical serialization and deep-immutability helpers.

Adopted into production namespace src/taqamind/optimization/canonical.py
(OR-WP02-B). Preserves exact Decimal values independently of ambient decimal
context precision, rounding mode, and exponent boundaries via Decimal.as_tuple().
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any

RESERVED_TAG_KEY = "$taqamind_canonical_tag"
MAX_CANONICAL_DECIMAL_DIGITS = 100
MAX_CANONICAL_DECIMAL_ABS_EXP = 1000
MAX_CANONICAL_DECIMAL_EXPANDED_LEN = 128


class CanonicalSerializationError(ValueError):
    """Raised when a value cannot be deterministically canonicalized or decoded."""


def format_exact_decimal_canonical(val: Decimal) -> str:
    """Format a finite Decimal into a context-independent canonical string."""
    if not isinstance(val, Decimal):
        raise CanonicalSerializationError(f"Expected Decimal, got {type(val).__name__}")
    if not val.is_finite():
        raise CanonicalSerializationError(f"Non-finite Decimal rejected: {val}")

    sign, digits, exp = val.as_tuple()
    if not isinstance(exp, int):
        raise CanonicalSerializationError(f"Non-integer Decimal exponent rejected: {exp}")
    if len(digits) > MAX_CANONICAL_DECIMAL_DIGITS:
        raise CanonicalSerializationError(
            f"Decimal exceeds max canonical digits ({MAX_CANONICAL_DECIMAL_DIGITS})"
        )
    if abs(exp) > MAX_CANONICAL_DECIMAL_ABS_EXP:
        raise CanonicalSerializationError(
            f"Decimal exponent {exp} exceeds bound (+/-{MAX_CANONICAL_DECIMAL_ABS_EXP})"
        )

    start = 0
    while start < len(digits) and digits[start] == 0:
        start += 1
    if start == len(digits):
        return "0"

    end = len(digits)
    while end > start and digits[end - 1] == 0:
        end -= 1
        exp += 1

    sig = "".join(str(d) for d in digits[start:end])
    prefix = "-" if sign else ""

    if exp >= 0:
        if len(sig) + exp > MAX_CANONICAL_DECIMAL_EXPANDED_LEN:
            raise CanonicalSerializationError(
                f"Decimal expansion length exceeds bound ({MAX_CANONICAL_DECIMAL_EXPANDED_LEN})"
            )
        return f"{prefix}{sig}{'0' * exp}"

    neg_exp = -exp
    if neg_exp < len(sig):
        split = len(sig) - neg_exp
        result = f"{prefix}{sig[:split]}.{sig[split:]}"
    else:
        lead_zeros = neg_exp - len(sig)
        if 2 + lead_zeros + len(sig) > MAX_CANONICAL_DECIMAL_EXPANDED_LEN:
            raise CanonicalSerializationError(
                f"Decimal expansion length exceeds bound ({MAX_CANONICAL_DECIMAL_EXPANDED_LEN})"
            )
        result = f"{prefix}0.{'0' * lead_zeros}{sig}"
    return result


def parse_exact_decimal_canonical(raw: Any) -> Decimal:
    """Decode and validate a canonical Decimal string strictly."""
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        raise CanonicalSerializationError(f"Invalid canonical decimal string: {raw!r}")
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise CanonicalSerializationError(f"Malformed decimal literal: {raw!r}") from exc
    if not dec.is_finite():
        raise CanonicalSerializationError(f"Non-finite decimal literal rejected: {raw!r}")
    format_exact_decimal_canonical(dec)
    return dec


def freeze_value(val: Any) -> Any:
    """Return a deeply immutable defensive snapshot of supported values."""
    if val is None or isinstance(val, (bool, int, float, str, Decimal)):
        return val
    if isinstance(val, (list, tuple)):
        return tuple(freeze_value(x) for x in val)
    if isinstance(val, (set, frozenset)):
        return frozenset(freeze_value(x) for x in val)
    if isinstance(val, Mapping):
        return MappingProxyType({freeze_value(k): freeze_value(v) for k, v in val.items()})
    raise CanonicalSerializationError(
        f"Unsupported type for defensive freeze: {type(val).__name__}"
    )


def canonicalize(val: Any) -> Any:
    """Convert a supported Python value into deterministic tagged JSON structure."""
    if val is None or isinstance(val, (bool, int, str)):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise CanonicalSerializationError(f"Non-finite float rejected: {val}")
        return 0.0 if val == 0.0 else val
    if isinstance(val, Decimal):
        return {RESERVED_TAG_KEY: "decimal", "value": format_exact_decimal_canonical(val)}
    if isinstance(val, (set, frozenset)):
        items = [canonicalize(x) for x in val]
        items.sort(key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":")))
        return {RESERVED_TAG_KEY: "set", "items": items}
    if isinstance(val, tuple):
        return {RESERVED_TAG_KEY: "tuple", "items": [canonicalize(x) for x in val]}
    if isinstance(val, list):
        return [canonicalize(x) for x in val]
    if isinstance(val, Mapping):
        if RESERVED_TAG_KEY in val:
            raise CanonicalSerializationError(
                f"Collision with reserved canonical tag key: {RESERVED_TAG_KEY}"
            )
        keys = list(val.keys())
        if all(isinstance(k, str) for k in keys):
            return {k: canonicalize(val[k]) for k in sorted(keys)}
        if all(isinstance(k, tuple) and all(isinstance(p, str) for p in k) for k in keys):
            entries = [[list(k), canonicalize(v)] for k, v in val.items()]
            entries.sort(key=lambda e: e[0])
            return {RESERVED_TAG_KEY: "tuple_map", "entries": entries}
        raise CanonicalSerializationError("Unsupported mapping key types for canonicalization.")
    raise CanonicalSerializationError(
        f"Unsupported object type for canonical serialization: {type(val).__name__}"
    )


def decanonicalize(val: Any) -> Any:
    """Strict round-trip decoder restoring exact Decimals, sets, tuples, and maps."""
    if val is None or isinstance(val, (bool, int, str)):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise CanonicalSerializationError(f"Non-finite float in decode: {val}")
        return val
    if isinstance(val, Mapping):
        if RESERVED_TAG_KEY in val:
            tag = val[RESERVED_TAG_KEY]
            if not isinstance(tag, str):
                raise CanonicalSerializationError("Canonical tag must be a string.")
            if tag == "decimal":
                if set(val.keys()) != {RESERVED_TAG_KEY, "value"}:
                    raise CanonicalSerializationError("Malformed decimal tag keys.")
                return parse_exact_decimal_canonical(val["value"])
            if tag == "set":
                if set(val.keys()) != {RESERVED_TAG_KEY, "items"} or not isinstance(
                    val["items"], list
                ):
                    raise CanonicalSerializationError("Malformed set tag structure.")
                return frozenset(decanonicalize(x) for x in val["items"])
            if tag == "tuple":
                if set(val.keys()) != {RESERVED_TAG_KEY, "items"} or not isinstance(
                    val["items"], list
                ):
                    raise CanonicalSerializationError("Malformed tuple tag structure.")
                return tuple(decanonicalize(x) for x in val["items"])
            if tag == "tuple_map":
                if set(val.keys()) != {RESERVED_TAG_KEY, "entries"} or not isinstance(
                    val["entries"], list
                ):
                    raise CanonicalSerializationError("Malformed tuple_map tag structure.")
                decoded: dict[tuple[str, ...], Any] = {}
                for entry in val["entries"]:
                    if not isinstance(entry, list) or len(entry) != 2:
                        raise CanonicalSerializationError("Malformed tuple_map entry.")
                    raw_k, raw_v = entry
                    if not isinstance(raw_k, list) or not all(isinstance(p, str) for p in raw_k):
                        raise CanonicalSerializationError("Invalid tuple_map key.")
                    tkey = tuple(raw_k)
                    if tkey in decoded:
                        raise CanonicalSerializationError(f"Duplicate tuple_map key: {tkey}")
                    decoded[tkey] = decanonicalize(raw_v)
                return MappingProxyType(decoded)
            raise CanonicalSerializationError(f"Unsupported canonical tag: {tag}")
        out: dict[str, Any] = {}
        for k, v in val.items():
            if not isinstance(k, str):
                raise CanonicalSerializationError("Canonical JSON mapping keys must be strings.")
            out[k] = decanonicalize(v)
        return MappingProxyType(out)
    if isinstance(val, list):
        return tuple(decanonicalize(x) for x in val)
    raise CanonicalSerializationError(
        f"Unsupported object type in canonical decode: {type(val).__name__}"
    )


def canonical_json_bytes(val: Any) -> bytes:
    """Serialize canonicalized value into deterministic UTF-8 JSON bytes."""
    canon = canonicalize(val)
    return json.dumps(canon, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def canonical_sha256(val: Any) -> str:
    """Compute SHA-256 content identity over deterministic canonical JSON."""
    return hashlib.sha256(canonical_json_bytes(val)).hexdigest()

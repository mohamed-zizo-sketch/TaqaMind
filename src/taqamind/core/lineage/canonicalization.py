"""Contract-driven canonicalization, authoritative v3 hashing, and legacy v2 compatibility."""

from __future__ import annotations

from collections.abc import Sequence

from taqamind.core.interfaces.fingerprint import (
    FINGERPRINT_VERSION_V1,
    FINGERPRINT_VERSION_V2,
    FINGERPRINT_VERSION_V3,
    SUPPORTED_FINGERPRINT_VERSIONS,
    CanonicalTypeTag,
    FingerprintFormat,
    encode_canonical_v3_value,
    hash_canonical_v3_row,
    hash_legacy_v2_token_pair_payload,
    serialize_canonical_v3_payload,
)
from taqamind.core.preprocessing.canonicalization import (
    CanonicalizationError,
    CanonicalizedColumn,
    canonicalize_column,
    find_duplicate_canonical_business_keys,
)


def hash_canonical_v2_row(
    *,
    namespace: str,
    field_pairs: Sequence[tuple[str, str]],
    schema_provenance: Sequence[Sequence[str]] | None = None,
    version: str = FINGERPRINT_VERSION_V2,
) -> str:
    """Compute historical v2 token-pair SHA-256 fingerprint (preserved for legacy compatibility).

    New registrations must use ``hash_canonical_v3_row`` (version ``"3.0.0"``).
    """
    return hash_legacy_v2_token_pair_payload(
        namespace=namespace,
        field_pairs=field_pairs,
        schema_provenance=schema_provenance,
        version=version,
    )


__all__ = [
    "CanonicalTypeTag",
    "CanonicalizationError",
    "CanonicalizedColumn",
    "FINGERPRINT_VERSION_V1",
    "FINGERPRINT_VERSION_V2",
    "FINGERPRINT_VERSION_V3",
    "FingerprintFormat",
    "SUPPORTED_FINGERPRINT_VERSIONS",
    "canonicalize_column",
    "encode_canonical_v3_value",
    "find_duplicate_canonical_business_keys",
    "hash_canonical_v2_row",
    "hash_canonical_v3_row",
    "serialize_canonical_v3_payload",
]

"""Argon2id password hashing and high-entropy token primitives."""

from __future__ import annotations

import hashlib
import secrets
from typing import NoReturn

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.exceptions import (
    DatabaseAuthorizationError,
    DatabaseIntegrityError,
)


class Argon2PasswordHasher:
    """Explicitly parameterized Argon2id password hasher (OWASP/RFC 9106 profile)."""

    def __init__(
        self,
        *,
        time_cost: int = 3,
        memory_cost: int = 65536,
        parallelism: int = 1,
        hash_len: int = 32,
        salt_len: int = 16,
    ) -> None:
        self._hasher = PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
            hash_len=hash_len,
            salt_len=salt_len,
            type=Type.ID,
        )

    def hash_password(self, raw_password: str) -> str:
        """Hash a non-empty password with Argon2id without exposing secrets in errors."""
        if not isinstance(raw_password, str) or not raw_password or len(raw_password) > 1024:
            raise ValueError("Password must be a non-empty string within length limits.")
        digest = self._hasher.hash(raw_password)
        if not digest.startswith("$argon2id$"):
            raise ValueError("Unexpected password hash format.")
        return digest

    def verify_password(self, stored_hash: str, raw_password: str) -> bool:
        """Constant-time Argon2id verification against stored PHC hash."""
        if (
            not isinstance(stored_hash, str)
            or not stored_hash.startswith("$argon2id$")
            or not isinstance(raw_password, str)
            or not raw_password
        ):
            return False
        try:
            return bool(self._hasher.verify(stored_hash, raw_password))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, stored_hash: str) -> bool:
        """Return True if stored parameters differ from active policy."""
        return self._hasher.check_needs_rehash(stored_hash)


class SessionTokenService:
    """High-entropy bearer session and auth token generation and SHA-256 digestion."""

    @staticmethod
    def generate_token(nbytes: int = 32) -> str:
        """Return a CSPRNG URL-safe token (>= 256 bits entropy by default)."""
        if nbytes < 32:
            raise ValueError("Token entropy must be at least 32 bytes.")
        return secrets.token_urlsafe(nbytes)

    @staticmethod
    def hash_token(raw_token: str) -> bytes:
        """Return fixed 32-byte SHA-256 digest; raw token is never persisted."""
        if not isinstance(raw_token, str) or not raw_token.strip():
            raise ValueError("Token cannot be blank.")
        return hashlib.sha256(raw_token.encode("utf-8")).digest()

    @staticmethod
    def hash_optional_metadata(raw_value: str | None) -> bytes | None:
        """Hash optional IP or User-Agent strings into fixed 32-byte digests."""
        if raw_value is None:
            return None
        cleaned = raw_value.strip()
        if not cleaned:
            return None
        return hashlib.sha256(cleaned.encode("utf-8")).digest()


def raise_mapped_db_error(exc: DBAPIError, operation: str) -> NoReturn:
    """Translate PostgreSQL SQLSTATE failures into secret-safe persistence exceptions."""
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if sqlstate == "42501":
        raise DatabaseAuthorizationError(
            f"{operation} denied by database authorization.", sqlstate=sqlstate
        ) from None
    raise DatabaseIntegrityError(
        f"{operation} rejected by database guard.", sqlstate=sqlstate
    ) from None

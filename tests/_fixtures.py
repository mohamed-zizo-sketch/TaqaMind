"""Deterministic test values with no engine or database dependencies."""

from datetime import UTC, datetime
from hashlib import sha256


def sha256_text(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def scenario_window() -> tuple[datetime, datetime, datetime]:
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    as_of = datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
    return start, end, as_of

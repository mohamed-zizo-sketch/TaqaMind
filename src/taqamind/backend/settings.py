"""Validated settings for the HTTP application."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BackendSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cors_origins: tuple[str, ...] = ()
    browser_origin: str | None = None
    upload_limit: int = Field(default=8 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    json_limit: int = Field(default=64 * 1024, ge=1024, le=1024 * 1024)

    @field_validator("browser_origin")
    @classmethod
    def validate_browser_origin(cls, value: str | None) -> str | None:
        if value is not None:
            cls.validate_origins((value,))
        return value

    @field_validator("cors_origins")
    @classmethod
    def validate_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.port == 0
                or origin != f"{parsed.scheme}://{parsed.netloc}"
                or "*" in origin
                or any(char.isspace() for char in origin)
            ):
                raise ValueError("CORS requires an explicit HTTP(S) origin without a path")
        if len(set(origins)) != len(origins):
            raise ValueError("CORS origins must be unique")
        return origins

    @classmethod
    def from_environment(cls) -> BackendSettings:
        value = os.environ.get("TAQAMIND_BACKEND_CORS_ORIGINS", "")
        origins = tuple(part.strip() for part in value.split(",")) if value.strip() else ()
        return cls(
            cors_origins=origins,
            browser_origin=os.environ.get("TAQAMIND_BACKEND_BROWSER_ORIGIN"),
            upload_limit=os.environ.get("TAQAMIND_BACKEND_MAX_UPLOAD_BYTES", 8 * 1024 * 1024),
            json_limit=os.environ.get("TAQAMIND_BACKEND_MAX_JSON_BYTES", 64 * 1024),
        )

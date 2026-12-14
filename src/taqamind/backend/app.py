"""FastAPI application factory and public health endpoints."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.api import router as application_router
from taqamind.backend.observability import (
    RequestMetricsMiddleware,
    RequestObserver,
    RequestSampleBuffer,
)
from taqamind.backend.services import BackendError, BackendService
from taqamind.backend.settings import BackendSettings

LOGGER = logging.getLogger(__name__)
REQUEST_ID = "X-Request-ID"
ReadinessProbe = Callable[[], Awaitable[bool]]
ReadinessProvider = Callable[[], AbstractAsyncContextManager[ReadinessProbe | None]]


class LiveStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["live"] = "live"


class ReadyStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready"] = "ready"


class FieldError(BaseModel):
    location: list[str | int]
    code: str


class ErrorEnvelope(BaseModel):
    code: str
    message: str
    request_id: str
    fields: list[FieldError] | None = None


def error_response(
    request_id: str,
    status_code: int,
    code: str,
    message: str,
    *,
    fields: list[FieldError] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorEnvelope(code=code, message=message, request_id=request_id, fields=fields)
    return JSONResponse(body.model_dump(mode="json"), status_code=status_code, headers=headers)


# These fields have one meaning per request. Never let middleware and route
# handlers independently choose different values from a repeated field.
_SINGLETONS = frozenset(
    {
        b"host",
        b"content-type",
        b"content-length",
        b"transfer-encoding",
        b"x-csrf-token",
        b"idempotency-key",
        b"x-filename",
        b"sec-fetch-site",
    }
)
_SESSION_NAME = COOKIE_NAME.encode("ascii")


def _ambiguous_headers(headers: list[tuple[bytes, bytes]]) -> bool:
    seen = set()
    session_seen = False
    for name, value in headers:
        name = name.lower()
        if name in _SINGLETONS:
            if name in seen:
                return True
            seen.add(name)
        elif name == b"cookie":
            for item in value.split(b";"):
                if item.partition(b"=")[0].strip() == _SESSION_NAME:
                    if session_seen:
                        return True
                    session_seen = True
    return b"content-length" in seen and b"transfer-encoding" in seen


class RequestContextMiddleware:
    """Assign request IDs and keep unexpected exception contents out of responses and logs."""

    def __init__(self, app: ASGIApp, *, settings: BackendSettings, academic_demo: bool) -> None:
        self.app = app
        self.settings = settings
        self.academic_demo = academic_demo

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID] = request_id
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
                if scope.get("scheme") == "https":
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        if _ambiguous_headers(scope["headers"]):
            response = error_response(request_id, 400, "BAD_REQUEST", "Ambiguous request headers.")
            await response(scope, receive, send_with_headers)
            return

        headers = Headers(scope=scope)
        if self.academic_demo:
            client = scope.get("client")
            if (
                client is None
                or client[0] not in {"127.0.0.1", "::1"}
                or headers.get("host") not in {"127.0.0.1:8001", "localhost:8001"}
            ):
                response = error_response(request_id, 403, "FORBIDDEN", "Access denied.")
                await response(scope, receive, send_with_headers)
                return
        media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
        csv_upload = (
            media_type == "text/csv"
            and scope["method"] == "POST"
            and scope["path"].endswith("/datasets")
        )
        limit = self.settings.upload_limit if csv_upload else self.settings.json_limit
        length = headers.get("content-length")
        if length is not None and (
            not length.isascii()
            or not length.isdecimal()
            or len(length) > 16
            or int(length) > limit
        ):
            response = error_response(
                request_id, 413, "REQUEST_TOO_LARGE", "The request exceeds the allowed size."
            )
            await response(scope, receive, send_with_headers)
            return
        size = 0

        async def limited_receive() -> Message:
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    raise HTTPException(413)
            return message

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except Exception as exc:
            LOGGER.error(
                "Request failed request_id=%s exception=%s", request_id, type(exc).__name__
            )
            if started:
                raise RuntimeError(f"Response interrupted, request ID {request_id}") from None
            response = error_response(request_id, 500, "INTERNAL_ERROR", "Internal server error.")
            await response(scope, receive, send_with_headers)


@asynccontextmanager
async def without_readiness() -> AsyncIterator[ReadinessProbe | None]:
    yield None


router = APIRouter(prefix="/api/v1", tags=["health"])


@router.get("/health/live", operation_id="getLiveness", response_model=LiveStatus)
async def get_liveness() -> LiveStatus:
    """Check process liveness without dependency calls."""
    return LiveStatus()


@router.get(
    "/health/ready",
    operation_id="getReadiness",
    response_model=ReadyStatus,
    responses={503: {"model": ErrorEnvelope, "description": "Required dependencies unavailable"}},
)
async def get_readiness(request: Request) -> ReadyStatus | Response:
    """Check the readiness probe supplied by the deployment composition root."""
    probe: ReadinessProbe | None = request.app.state.readiness_probe
    if probe is not None:
        try:
            if await probe():
                return ReadyStatus()
        except Exception as exc:
            LOGGER.warning(
                "Readiness check failed request_id=%s exception=%s",
                request.state.request_id,
                type(exc).__name__,
            )
    return error_response(
        request.state.request_id,
        503,
        "DEPENDENCY_UNAVAILABLE",
        "Required dependencies are unavailable.",
    )


def create_app(
    settings: BackendSettings | None = None,
    *,
    readiness_provider: ReadinessProvider = without_readiness,
    backend_service: BackendService | None = None,
    request_observer: RequestObserver | None = None,
) -> FastAPI:
    resolved = settings if settings is not None else BackendSettings.from_environment()

    service = backend_service if backend_service is not None else BackendService()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with readiness_provider() as probe:
            app.state.readiness_probe = probe
            samples = (
                RequestSampleBuffer(request_observer) if request_observer is not None else None
            )
            if samples is not None:
                samples.start()
                app.state.request_samples = samples
            try:
                yield
            finally:
                app.state.readiness_probe = None
                app.state.request_samples = None
                if samples is not None:
                    samples.close()

    app = FastAPI(
        title="TaqaMind API",
        version="0.1.0-alpha",
        debug=False,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        responses={500: {"model": ErrorEnvelope, "description": "Internal server error"}},
    )
    app.state.readiness_probe = None
    app.state.backend_service = service
    app.state.backend_origin = resolved.browser_origin
    app.state.upload_limit = resolved.upload_limit
    app.include_router(router)
    app.include_router(
        application_router,
        responses={
            status: {"model": ErrorEnvelope}
            for status in (401, 403, 404, 409, 413, 415, 422, 429, 503)
        },
    )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> Response:
        errors = {
            401: ("AUTHENTICATION_REQUIRED", "Authentication is required."),
            403: ("FORBIDDEN", "Access denied."),
            404: ("NOT_FOUND", "The resource was not found."),
            405: ("METHOD_NOT_ALLOWED", "The method is not allowed."),
            409: ("CONFLICT", "The request conflicts with the current resource state."),
            413: ("REQUEST_TOO_LARGE", "The request exceeds the allowed size."),
            415: ("UNSUPPORTED_MEDIA_TYPE", "The media type is unsupported."),
            422: ("VALIDATION_ERROR", "Request validation failed."),
            429: ("RATE_LIMITED", "Too many requests."),
            503: ("DEPENDENCY_UNAVAILABLE", "Required dependencies are unavailable."),
        }
        code, message = errors.get(exc.status_code, ("HTTP_ERROR", "Request failed."))
        return error_response(
            request.state.request_id, exc.status_code, code, message, headers=exc.headers
        )

    @app.exception_handler(BackendError)
    async def handle_authority_error(request: Request, exc: BackendError) -> Response:
        return await handle_http_error(request, HTTPException(exc.status))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
        fields = [
            FieldError(
                location=list(error["loc"][: 1 if error["type"] == "extra_forbidden" else 2]),
                code=error["type"],
            )
            for error in exc.errors()[:20]
        ]
        return error_response(
            request.state.request_id,
            422,
            "VALIDATION_ERROR",
            "Request validation failed.",
            fields=fields,
        )

    if resolved.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved.cors_origins),
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "Idempotency-Key", "X-CSRF-Token", "X-Filename"],
            expose_headers=[REQUEST_ID, "Location", "Retry-After", "ETag"],
            allow_credentials=True,
        )
    app.add_middleware(
        RequestContextMiddleware, settings=resolved, academic_demo=service.academic_demo
    )
    if request_observer is not None:
        app.add_middleware(RequestMetricsMiddleware, state=app.state)
    return app

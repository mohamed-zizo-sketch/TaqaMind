from contextlib import asynccontextmanager
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from taqamind.backend.app import create_app
from taqamind.backend.settings import BackendSettings


def test_live_is_independent_of_readiness():
    samples = []
    app = create_app(BackendSettings(), request_observer=samples.append)
    with TestClient(app) as client:
        live = client.get("/api/v1/health/live", headers={"X-Request-ID": "untrusted"})
        ready = client.get("/api/v1/health/ready")
    assert live.status_code == 200
    assert live.json() == {"status": "live"}
    assert UUID(live.headers["X-Request-ID"]).version == 4
    assert live.headers["Cache-Control"] == "no-store"
    assert ready.status_code == 503
    assert ready.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    assert ready.json()["request_id"] == ready.headers["X-Request-ID"]
    assert [(sample.operation_id, sample.status_code) for sample in samples] == [
        ("getLiveness", 200),
        ("getReadiness", 503),
    ]
    assert all(sample.duration_ns > 0 and sample.response_bytes > 0 for sample in samples)


def test_readiness_probe_uses_lifespan():
    calls = []

    async def probe():
        calls.append("probe")
        return True

    @asynccontextmanager
    async def provider():
        calls.append("start")
        yield probe
        calls.append("close")

    with TestClient(create_app(BackendSettings(), readiness_provider=provider)) as client:
        assert client.get("/api/v1/health/live").status_code == 200
        assert calls == ["start"]
        assert client.get("/api/v1/health/ready").json() == {"status": "ready"}

    assert calls == ["start", "probe", "close"]


def test_error_response_and_logs_hide_internal_details(caplog):
    app = create_app(BackendSettings())

    @app.get("/raise")
    async def broken_route():
        raise RuntimeError("secret diagnostic string")

    with TestClient(app) as client:
        response = client.get("/raise")
        missing = client.get("/missing")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert "secret diagnostic string" not in response.text
    assert "secret diagnostic string" not in caplog.text
    assert missing.status_code == 404
    assert missing.json()["request_id"] == missing.headers["X-Request-ID"]


@pytest.mark.parametrize("origin", ["*", "https://x.test/path", "https://x.test:bad"])
def test_cors_rejects_invalid_origins(origin):
    with pytest.raises(ValueError, match="validation error"):
        BackendSettings(cors_origins=(origin,))


def test_cors_allows_only_configured_origins():
    app = create_app(BackendSettings(cors_origins=("https://frontend.example",)))
    with TestClient(app) as client:
        for origin, accepted in (
            ("https://frontend.example", True),
            ("https://untrusted.example", False),
        ):
            response = client.get("/api/v1/health/live", headers={"Origin": origin})
            assert ("Access-Control-Allow-Origin" in response.headers) is accepted


def test_health_openapi_documents_availability():
    schema = create_app(BackendSettings()).openapi()
    assert schema["openapi"].startswith("3.1.")
    assert schema["paths"]["/api/v1/health/live"]["get"]["operationId"] == "getLiveness"
    assert "503" in schema["paths"]["/api/v1/health/ready"]["get"]["responses"]

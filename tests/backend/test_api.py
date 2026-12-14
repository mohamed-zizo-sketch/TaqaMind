from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.app import create_app
from taqamind.backend.contracts import Session
from taqamind.backend.services import AuthenticatedSession, BackendError, BackendService, Operation
from taqamind.backend.settings import BackendSettings

ORIGIN = "https://taqamind.test"
CSRF = "c" * 40


class AuthorityDouble:
    def __init__(self):
        self.calls = []
        self.active = True

    async def login(self, data):
        return AuthenticatedSession(
            cookie_token="opaque-reference",
            session=Session(
                user_id=uuid4(),
                display_name="Synthetic user",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                csrf_token=CSRF,
            ),
        )

    async def execute(self, call):
        self.calls.append(call)
        if call.access.credential != "opaque-reference" or not self.active:
            raise BackendError(401)
        if call.operation == Operation.LOGOUT and call.access.csrf_token == CSRF:
            self.active = False
            return None
        raise BackendError(404)

    async def upload(self, call, filename, task_id, data):
        raise AssertionError("Unexpected upload")


def test_unbound_production_paths_fail_closed():
    app = create_app(BackendSettings(browser_origin=ORIGIN))
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"identifier": "user", "password": "secret"},
            headers={"Origin": ORIGIN},
        )
        assert response.status_code == 503
        assert COOKIE_NAME not in response.cookies
        assert client.get("/api/v1/organizations").status_code == 503


def test_cookie_and_origin_and_no_application_authorization_lookup():
    authority = AuthorityDouble()
    app = create_app(
        BackendSettings(browser_origin=ORIGIN), backend_service=BackendService(authority)
    )
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/organizations").status_code == 401
        assert authority.calls == []
        response = client.post(
            "/api/v1/auth/login",
            json={"identifier": "synthetic", "password": "synthetic"},
            headers={"Origin": ORIGIN},
        )
        assert response.status_code == 200
        cookie = response.headers["Set-Cookie"]
        assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"))
        assert "opaque-reference" not in response.text

        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"Origin": "https://external.test", "X-CSRF-Token": CSRF},
            ).status_code
            == 403
        )
        assert authority.calls == []

        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"Origin": ORIGIN, "X-CSRF-Token": CSRF},
            ).status_code
            == 204
        )
        assert len(authority.calls) == 1 and authority.calls[0].operation == Operation.LOGOUT


def test_scoped_routes_and_bounded_requests():
    authority = AuthorityDouble()
    app = create_app(BackendSettings(), backend_service=BackendService(authority))
    with TestClient(app, base_url=ORIGIN) as client:
        client.cookies.set(COOKIE_NAME, "opaque-reference")
        assert client.get("/api/v1/organizations?limit=101").status_code == 422
        assert authority.calls == []
        org, fac, dataset = uuid4(), uuid4(), uuid4()
        response = client.get(f"/api/v1/organizations/{org}/factories/{fac}/datasets/{dataset}")
        assert response.status_code == 404
        call = authority.calls.pop()
        assert (call.organization_id, call.factory_id, call.resource_id) == (org, fac, dataset)
        assert client.post("/api/v1/auth/login", content=b"x" * 65537).status_code == 413


def test_public_catalog_describes_scientific_availability():
    with TestClient(create_app(BackendSettings())) as client:
        response = client.get("/api/v1/scientific-tasks")
    assert response.status_code == 200
    tasks = response.json()
    assert {"textile", "food_beverage", "iron_manufacturing"} == {task["sector"] for task in tasks}
    assert {task["production_execution"] for task in tasks} == {"unavailable_pending_authority"}
    assert [task["task_id"] for task in tasks if task["academic_demo_available"]] == [
        "pre_production_waste_kg",
    ]


def test_browser_mutations_reject_duplicate_origin_and_chunked_oversize():
    authority = AuthorityDouble()
    app = create_app(
        BackendSettings(browser_origin=ORIGIN, json_limit=1024),
        backend_service=BackendService(authority),
    )
    with TestClient(app, base_url=ORIGIN) as client:
        duplicate = client.post(
            "/api/v1/auth/login",
            headers=[("Origin", ORIGIN), ("Origin", ORIGIN)],
            json={"identifier": "synthetic", "password": "synthetic"},
        )
        assert duplicate.status_code == 403 and COOKIE_NAME not in duplicate.cookies
        streamed = client.post(
            "/api/v1/auth/login",
            headers={"Origin": ORIGIN, "Content-Type": "application/json"},
            content=iter((b"x" * 700, b"x" * 700)),
        )
        assert streamed.status_code == 413
        assert streamed.json()["code"] == "REQUEST_TOO_LARGE"
        assert streamed.headers["X-Frame-Options"] == "DENY"
        assert streamed.headers["Referrer-Policy"] == "no-referrer"
        assert streamed.headers["Content-Security-Policy"].startswith("default-src")
        assert streamed.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_login_password_slots_apply_backpressure_without_a_database(monkeypatch):
    from threading import Event

    from anyio import CapacityLimiter, create_task_group, run

    from taqamind.backend.contracts import Login
    from taqamind.backend.postgres_authority import PostgresAuthority

    entered, release = Event(), Event()
    # This isolated control test only exercises process-local admission.
    authority = object.__new__(PostgresAuthority)
    data = Login(identifier="synthetic", password="synthetic")

    def hold(_):
        entered.set()
        assert release.wait(5)
        raise BackendError(401)

    monkeypatch.setattr(authority, "_login", hold)

    async def exercise():
        import anyio
        import pytest

        authority._password_slots = CapacityLimiter(1)

        async def first():
            with pytest.raises(BackendError) as rejected:
                await authority.login(data)
            assert rejected.value.status == 401

        async with create_task_group() as tasks:
            tasks.start_soon(first)
            try:
                with anyio.fail_after(4):
                    while not entered.is_set():
                        await anyio.sleep(0.01)
                with pytest.raises(BackendError) as overloaded:
                    await authority.login(data)
                assert overloaded.value.status == 429
            finally:
                release.set()

    run(exercise)

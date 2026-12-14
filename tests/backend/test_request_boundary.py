"""Request-boundary and factory-page regressions."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.app import create_app
from taqamind.backend.settings import BackendSettings


@pytest.mark.parametrize(
    "field",
    [
        "Idempotency-Key",
        "X-CSRF-Token",
        "X-Filename",
        "Content-Type",
        "Content-Length",
        "Sec-Fetch-Site",
    ],
)
def test_repeated_singleton_is_rejected_before_dispatch(field):
    with TestClient(create_app(BackendSettings())) as client:
        r = client.get("/api/v1/health/live", headers=[(field, "1"), (field, "1")])
    assert r.status_code == 400
    assert r.json()["request_id"] == r.headers["X-Request-ID"]
    assert r.headers["Cache-Control"] == "no-store"
    assert "camera=()" in r.headers["Permissions-Policy"]


def test_only_one_session_cookie_across_cookie_fields():
    from taqamind.backend.app import _ambiguous_headers

    first = f"{COOKIE_NAME}=first".encode()
    second = f"{COOKIE_NAME}=second".encode()
    assert _ambiguous_headers([(b"cookie", first), (b"cookie", second)])
    assert _ambiguous_headers([(b"cookie", first + b"; " + second)])
    assert not _ambiguous_headers([(b"cookie", first + b"; language=ar")])
    assert _ambiguous_headers([(b"content-length", b"0"), (b"transfer-encoding", b"chunked")])


def test_factory_page_uses_one_bounded_projection(monkeypatch):
    from types import SimpleNamespace

    from taqamind.backend import postgres_reads

    org, first, last, cursor = uuid4(), uuid4(), uuid4(), uuid4()
    seen = []

    def execute(statement, params):
        seen.append(params)
        return SimpleNamespace(
            all=lambda: [
                SimpleNamespace(
                    factory_id=key,
                    display_name="Test",
                    sector_code="food_beverage",
                    can_prepare=flag,
                )
                for key, flag in [(first, True), (last, None)]
            ]
        )

    monkeypatch.setattr(postgres_reads.bp, "lab", lambda: True)
    page = postgres_reads.list_factories(
        SimpleNamespace(execute=execute), org, SimpleNamespace(cursor=str(cursor), limit=2)
    )
    assert seen == [dict(organization=org, after=cursor, limit=2)]
    assert [item.can_prepare for item in page.items] == [True, False]
    assert page.next_cursor == str(last)

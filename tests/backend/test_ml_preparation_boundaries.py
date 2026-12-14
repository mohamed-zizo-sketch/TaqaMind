"""Control-flow checks for ML preparation. Live role checks run in the PostgreSQL suite."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taqamind.backend import postgres_authority as authority


@pytest.mark.parametrize("kind", ["training", "prediction"])
@pytest.mark.parametrize("case", ["replay", "changed_before_stage", "changed_after_scan", "rejected", "ok"])
def test_ml_preparation_boundaries(monkeypatch, kind, case):
    predicting = kind == "prediction"
    module = authority.postgres_prediction if predicting else authority.postgres_training
    call = SimpleNamespace(job=SimpleNamespace(kind=kind), idempotency_key="request", request_closed=None)
    state = SimpleNamespace(open=False, reads=0, scans=0)
    grant = Mock(return_value="factory")

    @contextmanager
    def scoped(request, credential):
        assert request is call and credential == "session" and not state.open
        state.open = True
        try:
            yield SimpleNamespace(
                require_factory=grant, conn="connection",
                claims=SimpleNamespace(active_organization_id="org", user_id="actor"),
            )
        finally:
            state.open = False

    def resolve(conn, org, factory, user, request):
        assert state.open and (conn, org, factory, user, request) == (
            "connection", "org", "factory", "actor", call
        )
        state.reads += 1
        changed_at = {"changed_before_stage": 2, "changed_after_scan": 3}.get(case)
        return "changed" if changed_at == state.reads else "original"

    def compute(*args):
        assert not state.open
        if predicting:
            return "output", b"prediction", "request"
        return SimpleNamespace(engineered=b"features", split=b"split")

    def scan(handle, content, checkpoint):
        assert not state.open
        checkpoint()
        state.scans += 1
        return case != "rejected"

    service = SimpleNamespace(
        training=SimpleNamespace(compute=compute, custody=SimpleNamespace(ensure_scanned=scan)),
        _scoped=scoped, _token=lambda request: "session", job_references=object(),
    )
    admit = Mock(return_value="admitted")
    stage = Mock(return_value="file" if predicting else ["features", "split"])
    monkeypatch.setattr(module, "resolve_prediction" if predicting else "resolve", resolve)
    monkeypatch.setattr(module, "replay", lambda *_: "existing" if case == "replay" else None)
    monkeypatch.setattr(module, "begin" if predicting else "begin_artifacts", stage)
    monkeypatch.setattr(module, "register_and_admit", admit)
    if predicting:
        monkeypatch.setattr(module, "compute", compute)

    prepare = authority.PostgresAuthority._prepare_ml
    if case in {"ok", "replay"}:
        assert prepare(service, call) == ("existing" if case == "replay" else "admitted")
    else:
        with pytest.raises(authority.BackendError) as error:
            prepare(service, call)
        assert error.value.status == (422 if case == "rejected" else 409)
    assert not state.open
    assert admit.call_count == int(case == "ok")
    assert stage.call_count == int(case not in {"replay", "changed_before_stage"})
    assert state.scans == (0 if not stage.called else 1 if predicting or case == "rejected" else 2)
    assert grant.call_count == state.reads
    for check in grant.call_args_list:
        assert check.args == (call, "ml:execute")

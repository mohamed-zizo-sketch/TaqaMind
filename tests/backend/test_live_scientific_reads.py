"""HTTP projections and explicit review over genuine V2 scientific publication."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.app import create_app
from taqamind.backend.postgres_authority import PostgresAuthority
from taqamind.backend.services import BackendService
from taqamind.backend.settings import BackendSettings
from taqamind.core.persistence import SessionContextBinder
from taqamind.core.persistence.integration_repository import IntegrationRepository
from taqamind.core.persistence.optimization_repository import OptimizationRepository
from tests.core.persistence import test_wp03_scientific_authority_integration as persistence_test
from tests.core.persistence import test_wp04_authority_integration as authority_test

sci_live_env = persistence_test.sci_live_env

pytestmark = pytest.mark.skipif(
    os.environ.get("TAQAMIND_RUN_BE_WP02_DB_TESTS") != "1",
    reason="Requires the local BE-WP02 PostgreSQL verification lab",
)
ORIGIN = "https://be-wp02.test"


class ReadyForHTTPReview(Exception):
    """Switch the final manual action from the DB test harness to HTTP."""


@pytest.mark.usefixtures("sci_live_env")
def test_http_read_and_review_of_authoritative_four_engine_evidence(
    tmp_path, record_property, monkeypatch, request
):
    sci_live_env = request.getfixturevalue("sci_live_env")
    target = {}
    original_seed = authority_test._create_tenant_actor

    def capture_scoped_credentials(env):
        record = original_seed(env)
        target["subjects"] = record
        return record

    def pause_before_database_review(conn, **kwargs):
        target["optimization_id"] = kwargs["opt_result_id"]
        raise ReadyForHTTPReview

    # Execute the frozen baseline's genuine scientific preparation and V2 publication
    # up to the explicit human action. Run that action through HTTP below instead.
    with monkeypatch.context() as m:
        m.setattr(authority_test, "_create_tenant_actor", capture_scoped_credentials)
        m.setattr(
            OptimizationRepository,
            "record_human_operational_approval",
            pause_before_database_review,
        )
        with pytest.raises(ReadyForHTTPReview):
            authority_test.test_wp04_genuine_cei_v2_publication_and_separate_approval(
                sci_live_env,
                tmp_path,
                record_property,
            )

    organization, factory, _, _, actor_token, reviewer_token = target["subjects"]
    api = sci_live_env["api"]
    with api.read_transaction() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=actor_token)
        (workflow,) = IntegrationRepository.list_integrated_workflows(
            conn, organization_id=organization, factory_id=factory
        )
        evidence = IntegrationRepository.get_integrated_decision_evidence(
            conn, organization_id=organization, factory_id=factory, workflow_id=workflow.workflow_id
        )
    assert evidence is not None and workflow.prediction_id is not None
    assert workflow.opt_result_id == target["optimization_id"]
    app = create_app(
        BackendSettings(browser_origin=ORIGIN),
        backend_service=BackendService(
            PostgresAuthority(
                api,
                sci_live_env["auth"],
                request_key=b"be-wp02-synthetic-request-signing-key",
            )
        ),
    )
    base = f"/api/v1/organizations/{organization}/factories/{factory}"
    decision_path = base + f"/integrated-decisions/{workflow.workflow_id}"
    request = {
        "decision": "approved",
        "evidence_sha256": evidence.evidence_sha256,
        "rationale": "Explicit independent reviewer action in the synthetic HTTP verification.",
    }
    with TestClient(app, base_url=ORIGIN) as actor:
        actor.cookies.set(COOKIE_NAME, actor_token)
        first = actor.get(base + f"/predictions/{workflow.prediction_id}?limit=2")
        assert first.status_code == 200, first.text
        p1 = first.json()
        second = actor.get(
            base + f"/predictions/{workflow.prediction_id}",
            params={"limit": 2, "cursor": p1["next_cursor"]},
        )
        assert second.status_code == 200, second.text
        assert len(p1["rows"]) == len(second.json()["rows"]) == 2
        assert p1["qualification"] == "synthetic_only"
        assert all(row["unit"] == "kg" for row in p1["rows"] + second.json()["rows"])
        model = actor.get(base + f"/models/{p1['model_id']}")
        assert model.status_code == 200, model.text
        assert model.json()["qualification"] == "synthetic_only"
        with api.read_transaction() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=actor_token)
            revision = conn.execute(
                text(
                    "SELECT training_dataset_revision_id FROM ml.model_versions "
                    "WHERE model_version_id=:id"
                ),
                {"id": p1["model_id"]},
            ).scalar_one()
        readiness = actor.get(base + f"/revisions/{revision}/readiness")
        assert readiness.status_code == 200, readiness.text
        assert readiness.json()["engine_status"] == "ready"
        finance = actor.get(base + f"/financial-results/{workflow.prediction_id}")
        assert finance.status_code == 200, finance.text
        assert finance.json()["origin"] == "indicative"
        assert isinstance(finance.json()["indicative_amount"]["amount"], str)
        optimization = actor.get(base + f"/optimization-results/{workflow.opt_result_id}")
        assert optimization.status_code == 200, optimization.text
        assert optimization.json()["approval_required"]
        decision = actor.get(decision_path)
        assert decision.status_code == 200, decision.text
        assert (
            decision.json()["approval_required"]
            and decision.json()["evidence_digest"] == evidence.evidence_sha256
        )
        csrf = actor.get("/api/v1/auth/session").json()["csrf_token"]
        denied = actor.post(
            decision_path + "/review",
            json=request,
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "review-v1"},
        )
        assert denied.status_code in {403, 404}

    with TestClient(app, base_url=ORIGIN) as reviewer:
        reviewer.cookies.set(COOKIE_NAME, reviewer_token)
        csrf = reviewer.get("/api/v1/auth/session").json()["csrf_token"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "review-v1"}
        stale = reviewer.post(
            decision_path + "/review",
            json={**request, "evidence_sha256": "0" * 64},
            headers=headers,
        )
        assert stale.status_code == 409
        approved = reviewer.post(decision_path + "/review", json=request, headers=headers)
        assert approved.status_code == 200, approved.text
        assert approved.json()["decision"] == "approved"
        replay = reviewer.post(decision_path + "/review", json=request, headers=headers)
        assert replay.status_code == 200 and replay.json() == approved.json()
        conflict = reviewer.post(
            decision_path + "/review", json={**request, "decision": "rejected"}, headers=headers
        )
        assert conflict.status_code == 409
        assert reviewer.get("/api/v1/auth/session").status_code == 200
    record_property("backend_scientific_reads", 5)
    record_property("prediction_rows_retrieved", 4)
    record_property("human_review_via_http", True)

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from taqamind.backend.app import create_app


def test_unbound_production_records_request_without_sql_calls(request_sql_probe):
    app = create_app()
    engine = create_engine("sqlite://")
    wrapped, records = request_sql_probe(app, engine)
    try:
        with TestClient(wrapped) as client:
            response = client.get("/api/v1/organizations")
        assert response.status_code == 503
        assert records[0].operation_id == "listOrganizations"
        assert records[0].request_id == response.headers["X-Request-ID"]
        assert records[0].observations.cursor_executions == 0
    finally:
        engine.dispose()


def test_driver_events_are_scoped_to_each_request(request_sql_probe):
    # In-memory driver exercise for the harness. The application uses accepted PostgreSQL
    # bindings for production query measurements.
    engine = create_engine("sqlite://")
    app = FastAPI()

    @app.get("/fixture", operation_id="fixture")
    def fixture_route(count: int):
        if count < 0:
            raise HTTPException(403)
        with engine.connect() as connection:
            for _ in range(count):
                connection.execute(text("SELECT 1"))
        return {"ok": True}

    wrapped, records = request_sql_probe(app, engine)
    try:
        with TestClient(wrapped) as client:
            assert client.get("/fixture?count=1").status_code == 200
            assert client.get("/fixture?count=-1").status_code == 403
            assert client.get("/fixture?count=2").status_code == 200
        assert [record.status_code for record in records] == [200, 403, 200]
        assert [record.observations.cursor_executions for record in records] == [1, 0, 2]
        assert [record.observations.transaction_rollbacks for record in records] == [1, 0, 1]
        assert all(record.operation_id == "fixture" for record in records)
    finally:
        engine.dispose()

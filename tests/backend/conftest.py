"""Test-only instrumentation wiring for a future accepted PostgreSQL fixture."""

from contextlib import ExitStack
from dataclasses import dataclass, replace

import pytest

from taqamind.backend.performance import ScopedSQLAlchemyMetrics, SQLAlchemyObservations


@dataclass(frozen=True, slots=True)
class RequestSQLRecord:
    operation_id: str | None
    request_id: str | None
    status_code: int | None
    observations: SQLAlchemyObservations


@pytest.fixture
def request_sql_probe():
    """Wrap HTTP calls around actual SQLAlchemy events before app dependencies execute."""
    with ExitStack() as teardown:

        def attach(app, engine):
            metrics = ScopedSQLAlchemyMetrics(engine)
            teardown.callback(metrics.close)
            records = []

            async def wrapped(scope, receive, send):
                if scope["type"] != "http":
                    await app(scope, receive, send)
                    return

                status = None

                async def record_status(message):
                    nonlocal status
                    if message["type"] == "http.response.start":
                        status = message["status"]
                    await send(message)

                with metrics.capture() as observations:
                    try:
                        await app(scope, receive, record_status)
                    finally:
                        records.append(
                            RequestSQLRecord(
                                operation_id=getattr(scope.get("route"), "operation_id", None),
                                request_id=scope.get("state", {}).get("request_id"),
                                status_code=status,
                                observations=replace(observations),
                            )
                        )

            return wrapped, records

        yield attach


@pytest.fixture(scope="session", autouse=True)
def package_query_observations():
    import os
    from pathlib import Path

    from tests.backend._live_measurements import install_measurements

    if output := os.getenv("TAQAMIND_BE_WP02_A_SQL_OBSERVATIONS"):
        with pytest.MonkeyPatch.context() as context:
            install_measurements(context, Path(output))
            yield
    else:
        yield

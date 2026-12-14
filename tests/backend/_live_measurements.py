"""Opt-in secret-safe measurement of actual Backend requests and PostgreSQL driver calls."""

from __future__ import annotations

import json
import os
from collections import Counter
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock
from time import perf_counter_ns

import psycopg
from sqlalchemy import event

from taqamind.backend.app import RequestContextMiddleware
from taqamind.backend.performance import ScopedSQLAlchemyMetrics, SQLAlchemyObservations
from taqamind.core.persistence import Database

_SCOPE: ContextVar[RequestMeasurements | None] = ContextVar(
    "live_request_measurements", default=None
)


@dataclass
class RequestMeasurements:
    cursor_events: SQLAlchemyObservations = field(default_factory=SQLAlchemyObservations)
    requests_to_driver: Counter = field(default_factory=Counter)
    acquisition_ms: list[float] = field(default_factory=list)
    transactions_ms: list[float] = field(default_factory=list)
    pool_checkouts: list[tuple[int, int]] = field(default_factory=list)


def count_driver(event_name):
    if (scope := _SCOPE.get()) is not None:
        scope.requests_to_driver[event_name] += 1


class MeasuredCursor(psycopg.Cursor):
    def execute(self, query, params=None, **options):
        count_driver("cursor_execute")
        if isinstance(query, str) and query.strip().upper() == "DISCARD ALL":
            count_driver("discard_all")
        return super().execute(query, params, **options)

    def executemany(self, query, params_seq, **options):
        count_driver("cursor_executemany")
        return super().executemany(query, params_seq, **options)


class MeasuredConnection(psycopg.Connection):
    def commit(self):
        count_driver("commit_method")
        return super().commit()

    def rollback(self):
        count_driver("rollback_method")
        return super().rollback()


def install_measurements(monkeypatch, output: Path):
    original_init = Database.__init__
    original_http = RequestContextMiddleware.__call__
    mutex = Lock()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8"):
        pass

    def wrapped_initialize(self, config, *, observer=None):
        def observe(sample):
            if observer is not None:
                observer(sample)
            scope = _SCOPE.get()
            if scope is None:
                return
            if sample.metric == "acquisition":
                scope.acquisition_ms.append(sample.elapsed_ms)
            elif sample.metric == "transaction":
                scope.transactions_ms.append(sample.elapsed_ms)
            elif sample.metric == "pool_busy":
                scope.pool_checkouts.append((sample.checked_out, sample.capacity))

        original_init(self, config, observer=observe)
        engine = self.engine
        metrics = ScopedSQLAlchemyMetrics(engine)

        # Reuse the same aggregate across API, authentication, and scanner engines.
        metrics.scope = _CURSORS

        @event.listens_for(engine, "do_connect")
        def measured_connect(dialect, record, cargs, cparams):
            count_driver("connect")
            return MeasuredConnection.connect(*cargs, **cparams, cursor_factory=MeasuredCursor)

        do_ping = engine.dialect.do_ping

        def measured_ping(conn):
            count_driver("pre_ping")
            return do_ping(conn)

        engine.dialect.do_ping = measured_ping

    async def wrapped_http(self, scope, receive, send):
        if scope["type"] != "http":
            return await original_http(self, scope, receive, send)
        measurements = RequestMeasurements()
        token = _SCOPE.set(measurements)
        cursor_token = _CURSORS.set(measurements.cursor_events)
        status = None
        started = perf_counter_ns()

        async def measured_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await original_http(self, scope, receive, measured_send)
        finally:
            elapsed = perf_counter_ns() - started
            _CURSORS.reset(cursor_token)
            _SCOPE.reset(token)
            route = getattr(scope.get("route"), "operation_id", None)
            if route is not None:
                row = {
                    "operation_id": route,
                    "status": status,
                    "transport": "loopback_http"
                    if scope.get("server", ())[0] == "127.0.0.1"
                    else "in_process",
                    "asgi_duration_ns": elapsed,
                    "sqlalchemy": asdict(measurements.cursor_events),
                    "driver_methods": dict(measurements.requests_to_driver),
                    "acquisition_ms": measurements.acquisition_ms,
                    "transaction_ms": measurements.transactions_ms,
                    "pool_occupancy": measurements.pool_checkouts,
                    "case": os.getenv("PYTEST_CURRENT_TEST", "").split(" (call)")[0],
                }
                with mutex, output.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(row) + "\n")

    monkeypatch.setattr(Database, "__init__", wrapped_initialize)
    monkeypatch.setattr(RequestContextMiddleware, "__call__", wrapped_http)


_CURSORS: ContextVar[SQLAlchemyObservations | None] = ContextVar("cursor_metrics", default=None)

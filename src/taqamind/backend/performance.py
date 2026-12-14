"""Database statement targets and scoped instrumentation for real integration runs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter_ns

from sqlalchemy import event
from sqlalchemy.engine import Engine

BUSINESS_STATEMENT_TARGETS = {
    "getLiveness": 0,
    "getReadiness": 1,
    "listScientificTasks": 0,
    "login": 3,
    "logout": 2,
    "getSession": 1,
    "listOrganizations": 2,
    "listFactories": 2,
    "listDatasets": 2,
    "getDataset": 2,
    "listDatasetRevisions": 2,
    "uploadDataset": 3,
    "getDatasetReadiness": 2,
    "approveDatasetMapping": 3,
    "getModel": 2,
    "activateModel": 3,
    "submitJob": 3,
    "getJob": 2,
    "cancelJob": 2,
    "getPrediction": 2,
    "getFinancialResult": 3,
    "getOptimizationResult": 2,
    "getIntegratedDecision": 3,
    "recordOperationalReview": 3,
}
PATHS = ("success", "rejected", "idempotent_replay", "failure")


@dataclass(slots=True)
class SQLAlchemyObservations:
    cursor_executions: int = 0
    business_cursor_executions: int = 0
    transaction_setup_cursor_executions: int = 0
    savepoint_control_cursor_executions: int = 0
    session_binding_cursor_executions: int = 0
    executemany_calls: int = 0
    database_duration_ns: int = 0
    transaction_begins: int = 0
    transaction_commits: int = 0
    transaction_rollbacks: int = 0
    pool_checkouts: int = 0
    pool_resets: int = 0


class ScopedSQLAlchemyMetrics:
    """Observe driver calls visible to SQLAlchemy without collecting text or parameters.

    Pool reset events and transaction lifecycle events report event counts. A DBAPI or
    wire-level trace is required to identify commands and round trips within those events.
    Bind once per test engine before requests use connections. Capture inside request context.
    """

    def __init__(self, engine: Engine) -> None:
        self.scope: ContextVar[SQLAlchemyObservations | None] = ContextVar(
            "taqamind_query_metrics", default=None
        )
        self._engine = engine
        self._listeners = (
            ("before_cursor_execute", self.before),
            ("after_cursor_execute", self.after),
            ("handle_error", self.on_error),
            ("begin", self.counter("transaction_begins")),
            ("commit", self.counter("transaction_commits")),
            ("rollback", self.counter("transaction_rollbacks")),
            ("checkout", self.counter("pool_checkouts")),
            ("reset", self.counter("pool_resets")),
        )
        for event_name, handler in self._listeners:
            event.listen(self._engine, event_name, handler)

    def close(self) -> None:
        for event_name, handler in self._listeners:
            event.remove(self._engine, event_name, handler)
        self._listeners = ()

    @contextmanager
    def capture(self) -> Iterator[SQLAlchemyObservations]:
        observations = SQLAlchemyObservations()
        token = self.scope.set(observations)
        try:
            yield observations
        finally:
            self.scope.reset(token)

    def counter(self, field: str):
        def increment(*_):
            scope = self.scope.get()
            if scope is not None:
                setattr(scope, field, getattr(scope, field) + 1)

        return increment

    def before(self, conn, cursor, statement, parameters, context, executemany) -> None:
        scope = self.scope.get()
        if scope is not None:
            context._taqamind_measurement = (scope, perf_counter_ns())
            scope.cursor_executions += 1
            normalized = statement.strip().casefold()
            if normalized.startswith("set transaction "):
                scope.transaction_setup_cursor_executions += 1
            elif normalized.startswith(("savepoint ", "release savepoint ", "rollback to ")):
                scope.savepoint_control_cursor_executions += 1
            elif "identity.bind_verified_session_context(" in normalized:
                scope.session_binding_cursor_executions += 1
            else:
                scope.business_cursor_executions += 1
            scope.executemany_calls += int(executemany)

    def after(self, conn, cursor, statement, parameters, context, executemany) -> None:
        self.finish(context)

    def on_error(self, error_context) -> None:
        self.finish(error_context.execution_context)

    @staticmethod
    def finish(context) -> None:
        measurement = getattr(context, "_taqamind_measurement", None)
        if measurement is not None:
            observations, started = measurement
            observations.database_duration_ns += perf_counter_ns() - started
            context._taqamind_measurement = None


def verify_business_statement_budget(
    operation_id: str, measured: int, *, approved_cap: int | None = None
) -> None:
    cap = BUSINESS_STATEMENT_TARGETS[operation_id] if approved_cap is None else approved_cap
    if type(cap) is not int or cap < 0 or type(measured) is not int or measured < 0:
        raise ValueError("Use nonnegative integer counts and targets")
    if measured > cap:
        raise AssertionError(f"{operation_id}: {measured} business statements exceeded cap {cap}")

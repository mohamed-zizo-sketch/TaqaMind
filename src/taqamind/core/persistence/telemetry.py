"""Low-cardinality database observations for an in-process metrics adapter."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter_ns
from typing import Literal

from sqlalchemy import event
from sqlalchemy.engine import Engine

Metric = Literal["statement", "acquisition", "transaction", "rollback", "pool_busy", "retry"]


@dataclass(frozen=True, slots=True)
class DatabaseObservation:
    """One sample. Timings use milliseconds. Pool samples count open checkouts."""

    metric: Metric
    success: bool | None = None
    elapsed_ms: float | None = None
    checked_out: int | None = None
    capacity: int | None = None


Observer = Callable[[DatabaseObservation], None]


def observe(
    sink: Observer | None,
    metric: Metric,
    *,
    success: bool | None = None,
    started_ns: int | None = None,
    checked_out: int | None = None,
    capacity: int | None = None,
) -> None:
    """Deliver a numeric sample without SQL text, values, identities or exceptions."""
    if sink is None:
        return
    elapsed = None if started_ns is None else (perf_counter_ns() - started_ns) / 1_000_000
    try:
        sink(DatabaseObservation(metric, success, elapsed, checked_out, capacity))
    except Exception:
        # Instrumentation cannot determine the outcome of a business transaction.
        pass


def instrument(engine: Engine, sink: Observer, capacity: int) -> None:
    """Measure cursor executions, pool occupancy at checkout, and rollback requests."""

    @event.listens_for(engine, "before_cursor_execute")
    def start(conn, cursor, statement, parameters, context, executemany):
        context._taqamind_start_ns = perf_counter_ns()

    @event.listens_for(engine, "after_cursor_execute")
    def finish(conn, cursor, statement, parameters, context, executemany):
        observe(sink, "statement", success=True, started_ns=context._taqamind_start_ns)

    @event.listens_for(engine, "handle_error")
    def failed(error_context):
        start_ns = getattr(error_context.execution_context, "_taqamind_start_ns", None)
        if start_ns is not None:
            observe(sink, "statement", success=False, started_ns=start_ns)

    @event.listens_for(engine, "checkout")
    def occupancy(dbapi_connection, connection_record, connection_proxy):
        observe(sink, "pool_busy", checked_out=engine.pool.checkedout(), capacity=capacity)

    @event.listens_for(engine, "rollback")
    def rollback(conn):
        observe(sink, "rollback")

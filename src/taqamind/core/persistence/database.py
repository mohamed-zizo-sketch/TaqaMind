"""PostgreSQL engine and transaction management."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from time import perf_counter_ns

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DisconnectionError, SQLAlchemyError

from taqamind.core.persistence.config import DatabaseConfig
from taqamind.core.persistence.exceptions import (
    DatabaseConnectionError,
    DatabaseTransactionError,
)
from taqamind.core.persistence.telemetry import Observer, instrument, observe


@dataclass(frozen=True, slots=True)
class DatabaseHealth:
    """Verified database connection information."""

    database: str
    username: str
    schema_name: str
    server_version: str


class Database:
    """Manage PostgreSQL connections and explicit transaction boundaries."""

    def __init__(self, config: DatabaseConfig, *, observer: Observer | None = None) -> None:
        self._config = config
        self._observer = observer
        self._pid = os.getpid()
        options = [f"-csearch_path={config.schema_name}"]
        for key, value in (
            ("statement_timeout", config.statement_timeout_ms),
            ("lock_timeout", config.lock_timeout_ms),
            ("idle_in_transaction_session_timeout", config.idle_transaction_timeout_ms),
        ):
            if value is not None:
                options.append(f"-c{key}={value}")

        self._engine = create_engine(
            config.to_url(),
            pool_size=config.pool_size,
            max_overflow=config.max_overflow,
            pool_timeout=config.pool_timeout,
            pool_recycle=config.pool_recycle,
            pool_pre_ping=True,
            pool_reset_on_return="rollback",
            isolation_level="READ COMMITTED",
            connect_args={
                "connect_timeout": config.connect_timeout,
                "application_name": f"taqamind-{config.role.value}",
                "options": " ".join(options),
                "prepare_threshold": None,
            },
            echo=False,
            hide_parameters=True,
        )
        event.listen(self._engine, "connect", _stamp_process)
        event.listen(self._engine, "checkout", _check_process)
        event.listen(self._engine, "reset", _reset_session)
        if observer is not None:
            instrument(self._engine, observer, config.pool_size + config.max_overflow)

    @property
    def config(self) -> DatabaseConfig:
        """Return immutable database configuration."""
        return self._config

    @property
    def engine(self) -> Engine:
        """Expose the engine for infrastructure integrations."""
        if self._pid != os.getpid():
            # Replace inherited sockets without closing the parent's connections.
            self._engine.dispose(close=False)
            self._pid = os.getpid()
        return self._engine

    def _connect(self) -> Connection:
        started = perf_counter_ns()
        try:
            conn = self.engine.connect()
        except SQLAlchemyError:
            observe(self._observer, "acquisition", success=False, started_ns=started)
            raise
        observe(self._observer, "acquisition", success=True, started_ns=started)
        return conn

    def record_retry(self, *, succeeded: bool) -> None:
        """Record an actual caller-managed retry after its outcome is known."""
        if type(succeeded) is not bool:
            raise TypeError("Retry outcome must be a boolean.")
        observe(self._observer, "retry", success=succeeded)

    def check_connection(self) -> DatabaseHealth:
        """Verify connectivity and expected database identity."""

        try:
            with self._connect() as connection:
                row = (
                    connection.execute(
                        text(
                            """
                        SELECT
                            pg_catalog.current_database() AS database,
                            current_user AS username,
                            pg_catalog.current_schema() AS schema_name,
                            pg_catalog.current_setting('server_version_num')::int AS version_num,
                            pg_catalog.current_setting('server_version')
                                AS server_version
                        """
                        )
                    )
                    .mappings()
                    .one()
                )

        except SQLAlchemyError:
            raise DatabaseConnectionError(
                "Unable to establish a valid PostgreSQL connection."
            ) from None

        if row["database"] != self._config.database:
            raise DatabaseConnectionError("Connected to an unexpected database.")

        if row["username"] != self._config.username:
            raise DatabaseConnectionError("Connected using an unexpected database role.")

        if row["schema_name"] != self._config.schema_name:
            raise DatabaseConnectionError("Connected to an unexpected database schema.")

        if row["version_num"] // 10000 != 17:
            raise DatabaseConnectionError("Expected a PostgreSQL 17 server.")

        return DatabaseHealth(
            database=row["database"],
            username=row["username"],
            schema_name=row["schema_name"],
            server_version=row["server_version"],
        )

    def transaction(self) -> AbstractContextManager[Connection]:
        """Execute operations inside an atomic write transaction."""
        return self._transaction(read_only=False)

    def read_transaction(self) -> AbstractContextManager[Connection]:
        """Execute operations inside a PostgreSQL read-only transaction."""
        return self._transaction(read_only=True)

    @contextmanager
    def _transaction(self, *, read_only: bool) -> Iterator[Connection]:
        try:
            with self._connect() as connection:
                started = perf_counter_ns()
                succeeded = False
                try:
                    with connection.begin():
                        if read_only:
                            connection.execute(text("SET TRANSACTION READ ONLY"))
                        yield connection
                    succeeded = True
                finally:
                    observe(self._observer, "transaction", success=succeeded, started_ns=started)
        except SQLAlchemyError:
            message = (
                "Read-only database transaction failed."
                if read_only
                else ("Database transaction failed.")
            )
            raise DatabaseTransactionError(message) from None

    def dispose(self) -> None:
        """Release pooled database connections."""
        self.engine.dispose()

    def __enter__(self) -> Database:
        return self

    def __exit__(
        self,
        exc_type: object,
        exc_value: object,
        traceback: object,
    ) -> None:
        self.dispose()


def _reset_session(dbapi_connection, connection_record, reset_state) -> None:
    """Clear committed session settings, roles and temp objects before pool reuse."""
    if reset_state.terminate_only or getattr(dbapi_connection, "closed", False):
        return
    dbapi_connection.rollback()
    previous = dbapi_connection.autocommit
    dbapi_connection.autocommit = True
    try:
        with dbapi_connection.cursor() as cursor:
            cursor.execute("DISCARD ALL")
    finally:
        dbapi_connection.autocommit = previous


def _stamp_process(dbapi_connection, connection_record) -> None:
    connection_record.info["pid"] = os.getpid()


def _check_process(dbapi_connection, connection_record, connection_proxy) -> None:
    """Also protect code that retained a reference to the raw Engine before fork."""
    if connection_record.info["pid"] != os.getpid():
        connection_record.dbapi_connection = connection_proxy.dbapi_connection = None
        raise DisconnectionError("Inherited connection cannot be used by a worker process.")

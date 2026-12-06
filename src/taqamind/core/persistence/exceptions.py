"""Exceptions raised by the persistence layer."""


class PersistenceError(Exception):
    """Base exception for persistence-related failures."""


class DatabaseConfigurationError(PersistenceError):
    """Raised when database configuration is invalid."""


class DatabaseConnectionError(PersistenceError):
    """Raised when a database connection cannot be established."""


class DatabaseTransactionError(PersistenceError):
    """Raised when a database transaction cannot be completed."""


class DatabaseAuthorizationError(PersistenceError):
    """Raised when a database operation is denied by authorization or RLS policy."""

    def __init__(
        self, message: str = "Database authorization denied.", *, sqlstate: str | None = None
    ):
        super().__init__(message)
        self.sqlstate = sqlstate


class DatabaseIntegrityError(PersistenceError):
    """Raised when a constraint, state machine, or integrity guard rejects a write."""

    def __init__(
        self,
        message: str = "Database integrity constraint rejected operation.",
        *,
        sqlstate: str | None = None,
    ):
        super().__init__(message)
        self.sqlstate = sqlstate

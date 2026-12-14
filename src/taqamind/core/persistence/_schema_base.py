"""Shared metadata and PostgreSQL transaction identifier type."""

from sqlalchemy import (
    MetaData,
)
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.types import UserDefinedType


class XID8(UserDefinedType):
    """PostgreSQL 64-bit transaction identifier (`xid8`)."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


ischema_names.setdefault("xid8", XID8)

DOMAIN_SCHEMAS = (
    "identity",
    "industrial",
    "ml",
    "analytics",
    "optimization",
    "integration",
    "operations",
    "audit",
)

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

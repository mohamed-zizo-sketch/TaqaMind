"""Constrain scientific execution to an authenticated, fenced worker attempt."""

from pathlib import Path

from alembic import op

revision = "0012_worker_execution_authority"
down_revision = "0011_active_bulk_quota_decoupling"
branch_labels = None
depends_on = None

_SQL = Path(__file__).with_name("0012_worker_sql")


def _run(name: str) -> None:
    op.execute((_SQL / name).read_text(encoding="utf-8"))


def upgrade() -> None:
    for script in (
        "schema.sql",
        "claim.sql",
        "authority.sql",
        "inputs.sql",
        "publication.sql",
        "artifacts.sql",
        "triggers.sql",
    ):
        _run(script)


def downgrade() -> None:
    _run("downgrade.sql")

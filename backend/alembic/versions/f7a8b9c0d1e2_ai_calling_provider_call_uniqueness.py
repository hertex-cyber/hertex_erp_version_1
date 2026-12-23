"""Prevent duplicate provider call association during webhook retries.

Revision ID: f7a8b9c0d1e2
Revises: e1f2a3b4c5d6
Create Date: 2026-12-21 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f7a8b9c0d1e2"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_calling_calls_connection_provider_id",
        "calling_calls",
        ["provider_connection_id", "provider_call_id"],
        unique=True,
        postgresql_where=sa.text("provider_call_id IS NOT NULL"),
        sqlite_where=sa.text("provider_call_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_calling_calls_connection_provider_id",
        table_name="calling_calls",
    )

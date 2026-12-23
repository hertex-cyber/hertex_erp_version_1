"""Widen external provider identifier columns for long Meta message IDs.

Revision ID: a9b8c7d6e5f4
Revises: f7a8b9c0d1e2
Create Date: 2026-12-22 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9b8c7d6e5f4"
down_revision: str | None = "f7a8b9c0d1e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("crm_social_messages", "external_message_id", 160, 512, False),
    ("crm_social_messages", "author_external_id", 160, 512, True),
    ("crm_inbox_assignments", "conversation_key", 255, 512, False),
    ("crm_inbox_assignments", "external_ref", 160, 512, True),
    ("crm_social_posts", "external_post_id", 160, 512, True),
    ("integration_webhook_events", "external_event_id", 160, 512, False),
)


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    for table, column, old_length, new_length, nullable in _COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=sa.String(length=old_length),
            type_=sa.String(length=new_length),
            existing_nullable=nullable,
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    for table, column, old_length, new_length, nullable in reversed(_COLUMNS):
        op.alter_column(
            table,
            column,
            existing_type=sa.String(length=new_length),
            type_=sa.String(length=old_length),
            existing_nullable=nullable,
        )

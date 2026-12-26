"""repair json list defaults

Revision ID: d9e0f1a2b3c4
Revises: c7d8e9f0a1b2
Create Date: 2026-12-26 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import context, op
from app.db.schema_sync import repair_json_list_defaults

revision: str = "d9e0f1a2b3c4"
down_revision: str | None = "c7d8e9f0a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        return
    repair_json_list_defaults(op.get_bind())


def downgrade() -> None:
    pass

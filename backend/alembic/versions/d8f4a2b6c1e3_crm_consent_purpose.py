"""crm consent purpose

Revision ID: d8f4a2b6c1e3
Revises: c7e9a1b2d4f6
Create Date: 2026-12-20 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d8f4a2b6c1e3"
down_revision: str | None = "c7e9a1b2d4f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crm_consent_records",
        sa.Column(
            "purpose",
            sa.String(length=40),
            server_default=sa.text("'marketing'"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_crm_consent_records_purpose", "crm_consent_records", ["purpose"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_crm_consent_records_purpose", table_name="crm_consent_records")
    op.drop_column("crm_consent_records", "purpose")

"""persist request-level POS checkout idempotency

Revision ID: e12f9a6b3c41
Revises: 27c8111b6c78
Create Date: 2026-12-15
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e12f9a6b3c41"
down_revision: str | None = "27c8111b6c78"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pos_checkout_requests",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=120), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("sale_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sale_id"], ["pos_sales.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_pos_checkout_requests_tenant_key"),
        sa.UniqueConstraint("sale_id", name="uq_pos_checkout_requests_sale_id"),
    )
    op.create_index("ix_pos_checkout_requests_tenant_id", "pos_checkout_requests", ["tenant_id"])
    op.create_index("ix_pos_checkout_requests_is_active", "pos_checkout_requests", ["is_active"])


def downgrade() -> None:
    op.drop_index("ix_pos_checkout_requests_is_active", table_name="pos_checkout_requests")
    op.drop_index("ix_pos_checkout_requests_tenant_id", table_name="pos_checkout_requests")
    op.drop_table("pos_checkout_requests")

"""AI Calling module foundation audit events

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-21 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: str | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "calling_audit_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("entity_type", sa.String(length=80), nullable=False),
        sa.Column("entity_id", sa.String(length=80), nullable=True),
        sa.Column("correlation_id", sa.String(length=120), nullable=True),
        sa.Column("payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "tenant_id",
        "actor_id",
        "action",
        "entity_type",
        "entity_id",
        "correlation_id",
        "created_at",
    ):
        op.create_index(
            op.f(f"ix_calling_audit_events_{column}"),
            "calling_audit_events",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_audit_events_tenant_created",
        "calling_audit_events",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_calling_audit_events_tenant_action",
        "calling_audit_events",
        ["tenant_id", "action"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_calling_audit_events_tenant_action", table_name="calling_audit_events")
    op.drop_index("ix_calling_audit_events_tenant_created", table_name="calling_audit_events")
    for column in (
        "created_at",
        "correlation_id",
        "entity_id",
        "entity_type",
        "action",
        "actor_id",
        "tenant_id",
    ):
        op.drop_index(
            op.f(f"ix_calling_audit_events_{column}"), table_name="calling_audit_events"
        )
    op.drop_table("calling_audit_events")

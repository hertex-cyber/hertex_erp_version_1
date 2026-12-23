"""AI Calling durable outbox, inbox idempotency and CRM links

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-22 00:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9d0e1f2a3b4"
down_revision: str | None = "b8c9d0e1f2a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _event_common() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(length=120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("correlation_id", sa.String(length=120), nullable=True),
        sa.Column("result", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    ]


def upgrade() -> None:
    op.create_table(
        "calling_outbox_events",
        *_event_common(),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_type", sa.String(length=60), nullable=False),
        sa.Column("aggregate_id", sa.String(length=80), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_calling_outbox_events_tenant_key"),
    )
    for column in (
        "tenant_id",
        "event_type",
        "aggregate_id",
        "status",
        "available_at",
        "lease_expires_at",
    ):
        op.create_index(op.f(f"ix_calling_outbox_events_{column}"), "calling_outbox_events", [column], unique=False)
    op.create_index("ix_calling_outbox_events_tenant_status", "calling_outbox_events", ["tenant_id", "status"], unique=False)
    op.create_index("ix_calling_outbox_events_status_available", "calling_outbox_events", ["status", "available_at"], unique=False)

    op.create_table(
        "calling_inbox_events",
        *_event_common(),
        sa.Column("source", sa.String(length=40), server_default=sa.text("'crm'"), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("event_key", sa.String(length=200), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "source", "event_key", name="uq_calling_inbox_events_tenant_source_key"),
    )
    for column in (
        "tenant_id",
        "source",
        "event_type",
        "event_key",
        "status",
        "available_at",
        "lease_expires_at",
    ):
        op.create_index(op.f(f"ix_calling_inbox_events_{column}"), "calling_inbox_events", [column], unique=False)
    op.create_index("ix_calling_inbox_events_tenant_status", "calling_inbox_events", ["tenant_id", "status"], unique=False)
    op.create_index("ix_calling_inbox_events_tenant_type", "calling_inbox_events", ["tenant_id", "event_type"], unique=False)
    op.create_index("ix_calling_inbox_events_status_available", "calling_inbox_events", ["status", "available_at"], unique=False)

    op.create_table(
        "calling_crm_links",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("local_type", sa.String(length=40), nullable=False),
        sa.Column("local_id", sa.UUID(), nullable=False),
        sa.Column("remote_type", sa.String(length=40), nullable=False),
        sa.Column("remote_id", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'linked'"), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "local_type",
            "local_id",
            "remote_type",
            name="uq_calling_crm_links_tenant_local_remote",
        ),
    )
    for column in (
        "tenant_id",
        "local_type",
        "local_id",
        "remote_type",
        "remote_id",
        "status",
    ):
        op.create_index(op.f(f"ix_calling_crm_links_{column}"), "calling_crm_links", [column], unique=False)
    op.create_index(
        "ix_calling_crm_links_tenant_remote",
        "calling_crm_links",
        ["tenant_id", "remote_type", "remote_id"],
        unique=False,
    )


def downgrade() -> None:
    for table in (
        "calling_crm_links",
        "calling_inbox_events",
        "calling_outbox_events",
    ):
        op.drop_table(table)

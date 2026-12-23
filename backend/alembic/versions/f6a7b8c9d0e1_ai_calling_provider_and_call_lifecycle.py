"""AI Calling provider connections and call lifecycle

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-21 20:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | None = "e5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base_columns() -> list[sa.Column]:
    return [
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
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "calling_provider_connections",
        *_base_columns(),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'unvalidated'"),
            nullable=False,
        ),
        sa.Column("config", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("credentials_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("credentials_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("credentials_key_version", sa.Integer(), nullable=True),
        sa.Column("credentials_hint", sa.String(length=80), nullable=True),
        sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "provider", name="uq_calling_provider_connections_tenant_provider"
        ),
    )
    for column in ("tenant_id", "is_active", "provider", "status"):
        op.create_index(
            op.f(f"ix_calling_provider_connections_{column}"),
            "calling_provider_connections",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_provider_connections_tenant_status",
        "calling_provider_connections",
        ["tenant_id", "status"],
        unique=False,
    )

    op.create_table(
        "calling_calls",
        *_base_columns(),
        sa.Column("agent_id", sa.UUID(), nullable=False),
        sa.Column("agent_version_number", sa.Integer(), nullable=False),
        sa.Column("provider_connection_id", sa.UUID(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_call_id", sa.String(length=200), nullable=True),
        sa.Column(
            "direction", sa.String(length=20), server_default=sa.text("'outbound'"), nullable=False
        ),
        sa.Column("from_number", sa.String(length=30), nullable=True),
        sa.Column("to_number", sa.String(length=30), nullable=False),
        sa.Column(
            "status", sa.String(length=30), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column("attempt_number", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("retry_of_call_id", sa.UUID(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "duration_seconds", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("context", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column(
            "provider_payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.ForeignKeyConstraint(["agent_id"], ["calling_agents.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["provider_connection_id"],
            ["calling_provider_connections.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["retry_of_call_id"], ["calling_calls.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_calling_calls_tenant_idempotency"
        ),
    )
    for column in (
        "tenant_id",
        "is_active",
        "agent_id",
        "provider_connection_id",
        "provider",
        "provider_call_id",
        "to_number",
        "status",
    ):
        op.create_index(
            op.f(f"ix_calling_calls_{column}"),
            "calling_calls",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_calls_tenant_status",
        "calling_calls",
        ["tenant_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_calling_calls_tenant_provider_call",
        "calling_calls",
        ["tenant_id", "provider_call_id"],
        unique=False,
    )

    op.create_table(
        "calling_call_jobs",
        *_base_columns(),
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column(
            "job_type", sa.String(length=40), server_default=sa.text("'dispatch_call'"), nullable=False
        ),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column(
            "status", sa.String(length=30), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(length=120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.ForeignKeyConstraint(["call_id"], ["calling_calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "call_id", name="uq_calling_call_jobs_tenant_call"
        ),
    )
    for column in (
        "tenant_id",
        "is_active",
        "call_id",
        "status",
        "scheduled_at",
        "lease_expires_at",
    ):
        op.create_index(
            op.f(f"ix_calling_call_jobs_{column}"),
            "calling_call_jobs",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_call_jobs_tenant_status",
        "calling_call_jobs",
        ["tenant_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_calling_call_jobs_status_scheduled",
        "calling_call_jobs",
        ["status", "scheduled_at"],
        unique=False,
    )

    op.create_table(
        "calling_call_state_events",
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
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column("from_state", sa.String(length=30), nullable=True),
        sa.Column("to_state", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.String(length=120), nullable=False),
        sa.Column("provider_event_key", sa.String(length=200), nullable=True),
        sa.Column("applied", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["call_id"], ["calling_calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider_event_key",
            name="uq_calling_call_state_events_provider_event",
        ),
    )
    for column in ("tenant_id", "call_id"):
        op.create_index(
            op.f(f"ix_calling_call_state_events_{column}"),
            "calling_call_state_events",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_call_state_events_call_created",
        "calling_call_state_events",
        ["call_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_calling_call_state_events_call_created",
        table_name="calling_call_state_events",
    )
    for column in ("call_id", "tenant_id"):
        op.drop_index(
            op.f(f"ix_calling_call_state_events_{column}"),
            table_name="calling_call_state_events",
        )
    op.drop_table("calling_call_state_events")

    op.drop_index(
        "ix_calling_call_jobs_status_scheduled", table_name="calling_call_jobs"
    )
    op.drop_index("ix_calling_call_jobs_tenant_status", table_name="calling_call_jobs")
    for column in (
        "lease_expires_at",
        "scheduled_at",
        "status",
        "call_id",
        "is_active",
        "tenant_id",
    ):
        op.drop_index(
            op.f(f"ix_calling_call_jobs_{column}"), table_name="calling_call_jobs"
        )
    op.drop_table("calling_call_jobs")

    op.drop_index("ix_calling_calls_tenant_provider_call", table_name="calling_calls")
    op.drop_index("ix_calling_calls_tenant_status", table_name="calling_calls")
    for column in (
        "status",
        "to_number",
        "provider_call_id",
        "provider",
        "provider_connection_id",
        "agent_id",
        "is_active",
        "tenant_id",
    ):
        op.drop_index(op.f(f"ix_calling_calls_{column}"), table_name="calling_calls")
    op.drop_table("calling_calls")

    op.drop_index(
        "ix_calling_provider_connections_tenant_status",
        table_name="calling_provider_connections",
    )
    for column in ("status", "provider", "is_active", "tenant_id"):
        op.drop_index(
            op.f(f"ix_calling_provider_connections_{column}"),
            table_name="calling_provider_connections",
        )
    op.drop_table("calling_provider_connections")

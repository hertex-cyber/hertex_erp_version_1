"""add zoho sap integration records

Revision ID: c9a7f0d4e2b1
Revises: 849004a6aca2
Create Date: 2026-11-21 20:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9a7f0d4e2b1"
down_revision: str | None = "849004a6aca2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "integration_sync_runs",
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("operation", sa.String(length=60), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("idempotency_key", sa.String(length=180), nullable=False),
        sa.Column("external_ref", sa.String(length=160), nullable=True),
        sa.Column("records_processed", sa.Integer(), nullable=False),
        sa.Column("records_created", sa.Integer(), nullable=False),
        sa.Column("records_updated", sa.Integer(), nullable=False),
        sa.Column("records_failed", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider",
            "operation",
            "idempotency_key",
            name="uq_integration_sync_run_tenant_provider_operation_key",
        ),
    )
    op.create_index(
        op.f("ix_integration_sync_runs_provider"),
        "integration_sync_runs",
        ["provider"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_operation"),
        "integration_sync_runs",
        ["operation"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_status"),
        "integration_sync_runs",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_idempotency_key"),
        "integration_sync_runs",
        ["idempotency_key"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_external_ref"),
        "integration_sync_runs",
        ["external_ref"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_tenant_id"),
        "integration_sync_runs",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_is_active"),
        "integration_sync_runs",
        ["is_active"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_started_at"),
        "integration_sync_runs",
        ["started_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_sync_runs_finished_at"),
        "integration_sync_runs",
        ["finished_at"],
        unique=False,
    )
    op.create_table(
        "integration_external_records",
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("external_type", sa.String(length=60), nullable=False),
        sa.Column("external_id", sa.String(length=160), nullable=False),
        sa.Column("local_type", sa.String(length=60), nullable=True),
        sa.Column("local_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider",
            "external_type",
            "external_id",
            name="uq_integration_external_record_tenant_provider_type_external",
        ),
    )
    op.create_index(
        op.f("ix_integration_external_records_provider"),
        "integration_external_records",
        ["provider"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_external_type"),
        "integration_external_records",
        ["external_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_external_id"),
        "integration_external_records",
        ["external_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_local_type"),
        "integration_external_records",
        ["local_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_status"),
        "integration_external_records",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_payload_hash"),
        "integration_external_records",
        ["payload_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_last_synced_at"),
        "integration_external_records",
        ["last_synced_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_tenant_id"),
        "integration_external_records",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_external_records_is_active"),
        "integration_external_records",
        ["is_active"],
        unique=False,
    )
    op.drop_constraint(
        "uq_integration_webhook_event_provider_type_external",
        "integration_webhook_events",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_integration_webhook_event_tenant_provider_type_external",
        "integration_webhook_events",
        ["tenant_id", "provider", "event_type", "external_event_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_integration_webhook_event_tenant_provider_type_external",
        "integration_webhook_events",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_integration_webhook_event_provider_type_external",
        "integration_webhook_events",
        ["provider", "event_type", "external_event_id"],
    )
    op.drop_index(
        op.f("ix_integration_external_records_is_active"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_tenant_id"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_last_synced_at"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_payload_hash"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_status"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_local_type"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_external_id"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_external_type"),
        table_name="integration_external_records",
    )
    op.drop_index(
        op.f("ix_integration_external_records_provider"),
        table_name="integration_external_records",
    )
    op.drop_table("integration_external_records")
    op.drop_index(
        op.f("ix_integration_sync_runs_finished_at"), table_name="integration_sync_runs"
    )
    op.drop_index(
        op.f("ix_integration_sync_runs_started_at"), table_name="integration_sync_runs"
    )
    op.drop_index(
        op.f("ix_integration_sync_runs_tenant_id"), table_name="integration_sync_runs"
    )
    op.drop_index(
        op.f("ix_integration_sync_runs_is_active"), table_name="integration_sync_runs"
    )
    op.drop_index(
        op.f("ix_integration_sync_runs_external_ref"), table_name="integration_sync_runs"
    )
    op.drop_index(
        op.f("ix_integration_sync_runs_idempotency_key"), table_name="integration_sync_runs"
    )
    op.drop_index(op.f("ix_integration_sync_runs_status"), table_name="integration_sync_runs")
    op.drop_index(op.f("ix_integration_sync_runs_operation"), table_name="integration_sync_runs")
    op.drop_index(op.f("ix_integration_sync_runs_provider"), table_name="integration_sync_runs")
    op.drop_table("integration_sync_runs")

"""AI Calling workflows, contacts, suppressions and campaigns

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-21 23:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8c9d0e1f2a3"
down_revision: str | None = "a7b8c9d0e1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
    ]


def _fks(tenant_nullable: bool = True) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
    ]


def upgrade() -> None:
    op.create_table(
        "calling_workflows",
        *_base_columns(),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("latest_version_number", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("draft_version_number", sa.Integer(), nullable=True),
        sa.Column("published_version_number", sa.Integer(), nullable=True),
        *_fks(),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("tenant_id", "is_active", "name", "status"):
        op.create_index(op.f(f"ix_calling_workflows_{column}"), "calling_workflows", [column], unique=False)
    op.create_index("ix_calling_workflows_tenant_status", "calling_workflows", ["tenant_id", "status"], unique=False)

    op.create_table(
        "calling_workflow_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("workflow_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("config", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by_id", sa.UUID(), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["workflow_id"], ["calling_workflows.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "workflow_id", "version_number", name="uq_calling_workflow_versions_tenant_workflow_version"),
    )
    for column in ("tenant_id", "workflow_id", "status"):
        op.create_index(op.f(f"ix_calling_workflow_versions_{column}"), "calling_workflow_versions", [column], unique=False)
    op.create_index("ix_calling_workflow_versions_tenant_workflow", "calling_workflow_versions", ["tenant_id", "workflow_id"], unique=False)
    op.create_index(
        "uq_calling_workflow_versions_one_published",
        "calling_workflow_versions",
        ["workflow_id"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
        sqlite_where=sa.text("status = 'published'"),
    )

    op.create_table(
        "calling_contacts",
        *_base_columns(),
        sa.Column("full_name", sa.String(length=160), server_default=sa.text("''"), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("company", sa.String(length=200), nullable=True),
        sa.Column("timezone", sa.String(length=64), server_default=sa.text("'Asia/Kolkata'"), nullable=False),
        sa.Column("language", sa.String(length=16), server_default=sa.text("'en'"), nullable=False),
        sa.Column("consent_status", sa.String(length=20), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("consent_source", sa.String(length=120), nullable=True),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'active'"), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("attributes", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        *_fks(),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("tenant_id", "is_active", "phone", "consent_status", "status"):
        op.create_index(op.f(f"ix_calling_contacts_{column}"), "calling_contacts", [column], unique=False)
    op.create_index("ix_calling_contacts_tenant_phone", "calling_contacts", ["tenant_id", "phone"], unique=False)
    op.create_index("ix_calling_contacts_tenant_status", "calling_contacts", ["tenant_id", "status"], unique=False)

    op.create_table(
        "calling_suppressions",
        *_base_columns(),
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.String(length=40), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'active'"), nullable=False),
        sa.ForeignKeyConstraint(["call_id"], ["calling_calls.id"], ondelete="SET NULL"),
        *_fks(),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("tenant_id", "is_active", "phone", "status"):
        op.create_index(op.f(f"ix_calling_suppressions_{column}"), "calling_suppressions", [column], unique=False)
    op.create_index("ix_calling_suppressions_tenant_phone", "calling_suppressions", ["tenant_id", "phone"], unique=False)
    op.create_index("ix_calling_suppressions_tenant_status", "calling_suppressions", ["tenant_id", "status"], unique=False)

    op.create_table(
        "calling_campaigns",
        *_base_columns(),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("agent_id", sa.UUID(), nullable=False),
        sa.Column("workflow_id", sa.UUID(), nullable=True),
        sa.Column("workflow_version_number", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("from_number", sa.String(length=30), nullable=True),
        sa.Column("scheduled_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settings", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["calling_agents.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["workflow_id"], ["calling_workflows.id"], ondelete="SET NULL"),
        *_fks(),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("tenant_id", "is_active", "name", "status", "agent_id"):
        op.create_index(op.f(f"ix_calling_campaigns_{column}"), "calling_campaigns", [column], unique=False)
    op.create_index("ix_calling_campaigns_tenant_status", "calling_campaigns", ["tenant_id", "status"], unique=False)

    op.create_table(
        "calling_campaign_recipients",
        *_base_columns(),
        sa.Column("campaign_id", sa.UUID(), nullable=False),
        sa.Column("contact_id", sa.UUID(), nullable=True),
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("full_name", sa.String(length=160), server_default=sa.text("''"), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("context", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["campaign_id"], ["calling_campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["calling_contacts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["call_id"], ["calling_calls.id"], ondelete="SET NULL"),
        *_fks(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "campaign_id", "phone", name="uq_calling_campaign_recipients_tenant_campaign_phone"),
    )
    for column in ("tenant_id", "is_active", "campaign_id", "status"):
        op.create_index(op.f(f"ix_calling_campaign_recipients_{column}"), "calling_campaign_recipients", [column], unique=False)
    op.create_index("ix_calling_campaign_recipients_tenant_campaign", "calling_campaign_recipients", ["tenant_id", "campaign_id"], unique=False)
    op.create_index("ix_calling_campaign_recipients_tenant_status", "calling_campaign_recipients", ["tenant_id", "status"], unique=False)


def downgrade() -> None:
    for table in (
        "calling_campaign_recipients",
        "calling_campaigns",
        "calling_suppressions",
        "calling_contacts",
        "calling_workflow_versions",
        "calling_workflows",
    ):
        op.drop_table(table)

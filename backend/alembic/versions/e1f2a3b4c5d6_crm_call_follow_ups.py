"""Add CRM call follow-ups and assignment policy controls.

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-12-21 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d0e1f2a3b4c5"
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
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    ]


def upgrade() -> None:
    op.add_column(
        "calling_call_assessments",
        sa.Column("callback_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "crm_call_automation_policies",
        sa.Column("auto_assign", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "crm_call_automation_policies",
        sa.Column(
            "respect_existing_owner",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "crm_call_automation_policies",
        sa.Column("create_follow_up", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "crm_call_automation_policies",
        sa.Column(
            "follow_up_sla_minutes",
            sa.Integer(),
            server_default=sa.text("240"),
            nullable=False,
        ),
    )
    op.add_column(
        "crm_call_automation_policies",
        sa.Column(
            "callback_sla_minutes",
            sa.Integer(),
            server_default=sa.text("60"),
            nullable=False,
        ),
    )
    op.add_column(
        "crm_call_automation_policies",
        sa.Column(
            "escalation_minutes",
            sa.Integer(),
            server_default=sa.text("120"),
            nullable=False,
        ),
    )

    op.create_table(
        "crm_call_follow_ups",
        *_base_columns(),
        sa.Column("lead_id", sa.UUID(), nullable=False),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("assessment_id", sa.UUID(), nullable=False),
        sa.Column("policy_id", sa.UUID(), nullable=True),
        sa.Column("activity_id", sa.UUID(), nullable=True),
        sa.Column("assigned_to_id", sa.UUID(), nullable=True),
        sa.Column("task_type", sa.String(length=40), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("priority", sa.String(length=20), server_default=sa.text("'normal'"), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'open'"), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("callback_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("details", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["policy_id"], ["crm_call_automation_policies.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["activity_id"], ["crm_activities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assigned_to_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "assessment_id",
            name="uq_crm_call_follow_ups_tenant_assessment",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_crm_call_follow_ups_tenant_idempotency",
        ),
    )
    for column in (
        "tenant_id",
        "created_by_id",
        "lead_id",
        "call_id",
        "assessment_id",
        "activity_id",
        "assigned_to_id",
        "task_type",
        "status",
        "due_at",
        "is_active",
    ):
        op.create_index(
            op.f(f"ix_crm_call_follow_ups_{column}"),
            "crm_call_follow_ups",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_crm_call_follow_ups_tenant_status_due",
        "crm_call_follow_ups",
        ["tenant_id", "status", "due_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("crm_call_follow_ups")
    for column in (
        "escalation_minutes",
        "callback_sla_minutes",
        "follow_up_sla_minutes",
        "create_follow_up",
        "respect_existing_owner",
        "auto_assign",
    ):
        op.drop_column("crm_call_automation_policies", column)
    op.drop_column("calling_call_assessments", "callback_at")

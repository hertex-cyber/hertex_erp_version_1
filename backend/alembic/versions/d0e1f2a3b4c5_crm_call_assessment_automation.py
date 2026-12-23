"""CRM call assessment automation policies, evidence and action history

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-22 01:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d0e1f2a3b4c5"
down_revision: str | None = "c9d0e1f2a3b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    ]


def upgrade() -> None:
    op.create_table(
        "crm_call_automation_policies",
        *_base_columns(),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("outcome", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("min_confidence", sa.Numeric(5, 4), server_default=sa.text("0"), nullable=False),
        sa.Column("min_qualification_score", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("target_lead_status", sa.String(length=40), nullable=True),
        sa.Column("add_score_evidence", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.UniqueConstraint("tenant_id", "outcome", name="uq_crm_call_automation_policies_tenant_outcome"),
    )
    for column in ("tenant_id", "created_by_id", "outcome", "enabled", "is_active"):
        op.create_index(
            op.f(f"ix_crm_call_automation_policies_{column}"),
            "crm_call_automation_policies",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_call_score_evidence",
        *_base_columns(),
        sa.Column("lead_id", sa.UUID(), nullable=False),
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column("assessment_id", sa.UUID(), nullable=False),
        sa.Column("outcome", sa.String(length=40), nullable=False),
        sa.Column("qualification_score", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), server_default=sa.text("0"), nullable=False),
        sa.Column("signals", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("requirements", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("objections", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("recommended_next_action", sa.String(length=80), nullable=True),
        sa.Column("added_to_score", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "tenant_id", "assessment_id", name="uq_crm_call_score_evidence_tenant_assessment"
        ),
    )
    for column in (
        "tenant_id",
        "created_by_id",
        "lead_id",
        "call_id",
        "assessment_id",
        "outcome",
        "is_active",
    ):
        op.create_index(
            op.f(f"ix_crm_call_score_evidence_{column}"),
            "crm_call_score_evidence",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_call_action_audits",
        *_base_columns(),
        sa.Column("lead_id", sa.UUID(), nullable=True),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("assessment_id", sa.UUID(), nullable=False),
        sa.Column("policy_id", sa.UUID(), nullable=True),
        sa.Column("event_key", sa.String(length=200), nullable=True),
        sa.Column("outcome", sa.String(length=40), nullable=True),
        sa.Column("action_type", sa.String(length=60), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("score_before", sa.Integer(), nullable=True),
        sa.Column("score_after", sa.Integer(), nullable=True),
        sa.Column("lead_status_before", sa.String(length=40), nullable=True),
        sa.Column("lead_status_after", sa.String(length=40), nullable=True),
        sa.Column("details", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["policy_id"], ["crm_call_automation_policies.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "assessment_id",
            "action_type",
            name="uq_crm_call_action_audits_tenant_assessment_action",
        ),
    )
    for column in (
        "tenant_id",
        "created_by_id",
        "lead_id",
        "call_id",
        "assessment_id",
        "event_key",
        "action_type",
        "status",
        "is_active",
    ):
        op.create_index(
            op.f(f"ix_crm_call_action_audits_{column}"),
            "crm_call_action_audits",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for table in (
        "crm_call_action_audits",
        "crm_call_score_evidence",
        "crm_call_automation_policies",
    ):
        op.drop_table(table)

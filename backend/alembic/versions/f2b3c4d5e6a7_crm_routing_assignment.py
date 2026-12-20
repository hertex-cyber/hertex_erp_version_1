"""crm routing pools, assignment history and response SLA fields

Revision ID: f2b3c4d5e6a7
Revises: e1a2b3c4d5f6
Create Date: 2026-12-20 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2b3c4d5e6a7"
down_revision: str | None = "e1a2b3c4d5f6"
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
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    ]


def _base_indexes(table: str, extra: tuple[str, ...] = ()) -> None:
    op.create_index(op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False)
    op.create_index(op.f(f"ix_{table}_is_active"), table, ["is_active"], unique=False)
    for column in extra:
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column], unique=False)


def upgrade() -> None:
    op.create_table(
        "crm_routing_pools",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("strategy", sa.String(length=30), nullable=False),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("criteria", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("sla_minutes", sa.Integer(), nullable=False),
        sa.Column("first_response_minutes", sa.Integer(), nullable=False),
        sa.Column("unassigned_escalation_minutes", sa.Integer(), nullable=False),
        sa.Column("fallback_user_id", sa.UUID(), nullable=True),
        sa.Column("cursor", sa.Integer(), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["fallback_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_crm_routing_pools_tenant_code"),
    )
    _base_indexes("crm_routing_pools", ("code",))

    op.create_table(
        "crm_routing_pool_members",
        sa.Column("pool_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("is_available", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("skills", sa.JSON(), nullable=False),
        sa.Column("last_assigned_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["pool_id"], ["crm_routing_pools.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "tenant_id", "pool_id", "user_id", name="uq_crm_routing_members_tenant_pool_user"
        ),
    )
    _base_indexes("crm_routing_pool_members", ("pool_id", "user_id", "last_assigned_at"))

    op.create_table(
        "crm_lead_assignment_history",
        sa.Column("lead_id", sa.UUID(), nullable=False),
        sa.Column("pool_id", sa.UUID(), nullable=True),
        sa.Column("from_owner_id", sa.UUID(), nullable=True),
        sa.Column("to_owner_id", sa.UUID(), nullable=True),
        sa.Column("assigned_by_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("strategy", sa.String(length=30), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("event_key", sa.String(length=255), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pool_id"], ["crm_routing_pools.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assigned_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id", "event_key", name="uq_crm_assignment_history_tenant_event"
        ),
    )
    _base_indexes(
        "crm_lead_assignment_history",
        ("lead_id", "pool_id", "to_owner_id", "action", "event_key"),
    )

    op.add_column("crm_leads", sa.Column("routing_pool_id", sa.UUID(), nullable=True))
    op.add_column(
        "crm_leads", sa.Column("assignment_sla_due_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "crm_leads", sa.Column("first_response_due_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "crm_leads", sa.Column("first_responded_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        "fk_crm_leads_routing_pool_id",
        "crm_leads",
        "crm_routing_pools",
        ["routing_pool_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_crm_leads_routing_pool_id", "crm_leads", ["routing_pool_id"], unique=False)
    op.create_index(
        "ix_crm_leads_assignment_sla_due_at", "crm_leads", ["assignment_sla_due_at"], unique=False
    )
    op.create_index(
        "ix_crm_leads_first_response_due_at", "crm_leads", ["first_response_due_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_crm_leads_first_response_due_at", table_name="crm_leads")
    op.drop_index("ix_crm_leads_assignment_sla_due_at", table_name="crm_leads")
    op.drop_index("ix_crm_leads_routing_pool_id", table_name="crm_leads")
    op.drop_constraint("fk_crm_leads_routing_pool_id", "crm_leads", type_="foreignkey")
    op.drop_column("crm_leads", "first_responded_at")
    op.drop_column("crm_leads", "first_response_due_at")
    op.drop_column("crm_leads", "assignment_sla_due_at")
    op.drop_column("crm_leads", "routing_pool_id")
    for table in (
        "crm_lead_assignment_history",
        "crm_routing_pool_members",
        "crm_routing_pools",
    ):
        op.drop_table(table)

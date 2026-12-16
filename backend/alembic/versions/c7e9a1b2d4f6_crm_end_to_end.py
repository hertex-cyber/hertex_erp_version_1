"""crm end to end

Revision ID: c7e9a1b2d4f6
Revises: 27c8111b6c78
Create Date: 2026-12-16 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7e9a1b2d4f6"
down_revision: str | None = "27c8111b6c78"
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
        sa.Column("is_active", sa.Boolean(), nullable=False),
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
        "crm_territories",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("code", sa.String(length=60), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("criteria", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["parent_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_crm_territories_tenant_code"),
    )
    _base_indexes("crm_territories", ("name", "code"))

    op.create_table(
        "crm_quotas",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("target_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("target_count", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
    )
    _base_indexes("crm_quotas", ("name", "period_start", "period_end"))

    op.create_table(
        "crm_commission_rules",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("rate_pct", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("flat_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("min_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
    )
    _base_indexes("crm_commission_rules", ("name",))

    op.create_table(
        "crm_commissions",
        sa.Column("deal_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("rule_id", sa.UUID(), nullable=True),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("basis_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("rate_pct", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("commission_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversal_reason", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["deal_id"], ["crm_deals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["rule_id"], ["crm_commission_rules.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_commissions_tenant_idempotency"
        ),
    )
    _base_indexes("crm_commissions", ("deal_id", "owner_id", "status"))

    op.create_table(
        "crm_deal_handoffs",
        sa.Column("deal_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=True),
        sa.Column("sales_order_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("mapping", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["deal_id"], ["crm_deals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "deal_id", name="uq_crm_deal_handoffs_tenant_deal"),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_deal_handoffs_tenant_idempotency"
        ),
    )
    _base_indexes("crm_deal_handoffs", ("deal_id", "status"))

    op.create_table(
        "crm_email_events",
        sa.Column("tracking_id", sa.String(length=80), nullable=False),
        sa.Column("event_type", sa.String(length=30), nullable=False),
        sa.Column("lead_id", sa.UUID(), nullable=True),
        sa.Column("contact_id", sa.UUID(), nullable=True),
        sa.Column("deal_id", sa.UUID(), nullable=True),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=60), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["contact_id"], ["crm_contacts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["deal_id"], ["crm_deals.id"], ondelete="SET NULL"),
    )
    _base_indexes(
        "crm_email_events",
        ("tracking_id", "event_type", "lead_id", "contact_id", "deal_id", "occurred_at"),
    )

    op.create_table(
        "crm_journeys",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("trigger_event", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("conditions", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("steps", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("reentry", sa.Boolean(), nullable=False),
        *_base_columns(),
    )
    _base_indexes("crm_journeys", ("name", "trigger_event", "status"))

    op.create_table(
        "crm_journey_enrollments",
        sa.Column("journey_id", sa.UUID(), nullable=False),
        sa.Column("lead_id", sa.UUID(), nullable=True),
        sa.Column("contact_id", sa.UUID(), nullable=True),
        sa.Column("deal_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("current_step", sa.Integer(), nullable=False),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["journey_id"], ["crm_journeys.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["contact_id"], ["crm_contacts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["deal_id"], ["crm_deals.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "journey_id",
            "lead_id",
            name="uq_crm_journey_enrollments_tenant_journey_lead",
        ),
    )
    _base_indexes("crm_journey_enrollments", ("journey_id", "lead_id", "status"))

    op.add_column(
        "crm_activities",
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'planned'"), nullable=False
        ),
    )
    op.add_column(
        "crm_activities", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "crm_activities", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(op.f("ix_crm_activities_status"), "crm_activities", ["status"], unique=False)

    op.add_column("crm_companies", sa.Column("source", sa.String(length=60), nullable=True))

    op.add_column("crm_contacts", sa.Column("owner_id", sa.UUID(), nullable=True))
    op.add_column("crm_contacts", sa.Column("dedupe_key", sa.String(length=255), nullable=True))
    op.create_index(op.f("ix_crm_contacts_dedupe_key"), "crm_contacts", ["dedupe_key"], unique=False)
    op.create_foreign_key(
        "crm_contacts_owner_id_fkey",
        "crm_contacts",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("crm_leads", sa.Column("territory_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "crm_leads_territory_id_fkey",
        "crm_leads",
        "crm_territories",
        ["territory_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("crm_deals", sa.Column("territory_id", sa.UUID(), nullable=True))
    op.add_column("crm_deals", sa.Column("linked_customer_id", sa.UUID(), nullable=True))
    op.add_column(
        "crm_deals",
        sa.Column(
            "handoff_status", sa.String(length=20), server_default=sa.text("'pending'"), nullable=False
        ),
    )
    op.add_column("crm_deals", sa.Column("handoff_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("crm_deals", sa.Column("handoff_error", sa.Text(), nullable=True))
    op.create_foreign_key(
        "crm_deals_territory_id_fkey",
        "crm_deals",
        "crm_territories",
        ["territory_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "crm_deals_linked_customer_id_fkey",
        "crm_deals",
        "customers",
        ["linked_customer_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("crm_deals_linked_customer_id_fkey", "crm_deals", type_="foreignkey")
    op.drop_constraint("crm_deals_territory_id_fkey", "crm_deals", type_="foreignkey")
    op.drop_column("crm_deals", "handoff_error")
    op.drop_column("crm_deals", "handoff_at")
    op.drop_column("crm_deals", "handoff_status")
    op.drop_column("crm_deals", "linked_customer_id")
    op.drop_column("crm_deals", "territory_id")

    op.drop_constraint("crm_leads_territory_id_fkey", "crm_leads", type_="foreignkey")
    op.drop_column("crm_leads", "territory_id")

    op.drop_constraint("crm_contacts_owner_id_fkey", "crm_contacts", type_="foreignkey")
    op.drop_index(op.f("ix_crm_contacts_dedupe_key"), table_name="crm_contacts")
    op.drop_column("crm_contacts", "dedupe_key")
    op.drop_column("crm_contacts", "owner_id")

    op.drop_column("crm_companies", "source")

    op.drop_index(op.f("ix_crm_activities_status"), table_name="crm_activities")
    op.drop_column("crm_activities", "cancelled_at")
    op.drop_column("crm_activities", "completed_at")
    op.drop_column("crm_activities", "status")

    for table in (
        "crm_journey_enrollments",
        "crm_journeys",
        "crm_email_events",
        "crm_deal_handoffs",
        "crm_commissions",
        "crm_commission_rules",
        "crm_quotas",
        "crm_territories",
    ):
        op.drop_table(table)

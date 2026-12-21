"""commission plans, payouts, disputes and incentives

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
Create Date: 2026-12-21 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f8a9b0c1d2e3"
down_revision: str | None = "e7f8a9b0c1d2"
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
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    ]


def upgrade() -> None:
    op.create_table(
        "crm_commission_plans",
        sa.Column("code", sa.String(length=60), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("basis", sa.String(length=30), server_default=sa.text("'booked'"), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default=sa.text("'INR'"), nullable=False),
        *_base_columns(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_crm_commission_plans_tenant_code"),
    )
    for column in ("tenant_id", "code", "name"):
        op.create_index(
            op.f(f"ix_crm_commission_plans_{column}"),
            "crm_commission_plans",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_commission_plan_versions",
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("team", sa.String(length=120), nullable=True),
        sa.Column("rate_pct", sa.Numeric(7, 4), server_default=sa.text("0"), nullable=False),
        sa.Column("flat_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("min_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("cap_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("margin_pct", sa.Numeric(7, 4), server_default=sa.text("100"), nullable=False),
        sa.Column("tiers", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("accelerators", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("split_rules", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("approval_matrix", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["plan_id"], ["crm_commission_plans.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["territory_id"], ["crm_territories.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "plan_id",
            "version",
            name="uq_crm_commission_plan_versions_tenant_plan_version",
        ),
    )
    for column in (
        "tenant_id",
        "plan_id",
        "effective_from",
        "effective_to",
        "status",
        "owner_id",
        "territory_id",
        "team",
    ):
        op.create_index(
            op.f(f"ix_crm_commission_plan_versions_{column}"),
            "crm_commission_plan_versions",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_commission_events",
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("source_type", sa.String(length=60), nullable=True),
        sa.Column("source_id", sa.UUID(), nullable=True),
        sa.Column("deal_id", sa.UUID(), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("basis_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("plan_version_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'processed'"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["deal_id"], ["crm_deals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["plan_version_id"],
            ["crm_commission_plan_versions.id"],
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_crm_commission_events_tenant_idempotency",
        ),
    )
    for column in (
        "tenant_id",
        "event_type",
        "source_id",
        "deal_id",
        "owner_id",
        "event_date",
    ):
        op.create_index(
            op.f(f"ix_crm_commission_events_{column}"),
            "crm_commission_events",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_commission_payout_batches",
        sa.Column("batch_number", sa.String(length=60), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("item_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("payroll_run_id", sa.UUID(), nullable=True),
        sa.Column("payroll_reference", sa.String(length=120), nullable=True),
        sa.Column("payroll_export", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posted_by_id", sa.UUID(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["payroll_run_id"], ["hr_payroll_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["posted_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "batch_number",
            name="uq_crm_commission_payout_batches_tenant_number",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_crm_commission_payout_batches_tenant_idempotency",
        ),
    )
    for column in ("tenant_id", "batch_number", "period_start", "period_end", "status"):
        op.create_index(
            op.f(f"ix_crm_commission_payout_batches_{column}"),
            "crm_commission_payout_batches",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_commission_payout_items",
        sa.Column("batch_id", sa.UUID(), nullable=False),
        sa.Column("commission_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("payroll_export_ref", sa.String(length=120), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["batch_id"], ["crm_commission_payout_batches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["commission_id"], ["crm_commissions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "commission_id",
            name="uq_crm_commission_payout_items_commission",
        ),
    )
    for column in ("tenant_id", "batch_id", "commission_id", "owner_id"):
        op.create_index(
            op.f(f"ix_crm_commission_payout_items_{column}"),
            "crm_commission_payout_items",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_commission_disputes",
        sa.Column("commission_id", sa.UUID(), nullable=False),
        sa.Column("raised_by_id", sa.UUID(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'open'"), nullable=False),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("adjustment_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("resolved_by_id", sa.UUID(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["commission_id"], ["crm_commissions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["raised_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resolved_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    for column in ("tenant_id", "commission_id", "status"):
        op.create_index(
            op.f(f"ix_crm_commission_disputes_{column}"),
            "crm_commission_disputes",
            [column],
            unique=False,
        )

    op.alter_column(
        "crm_commissions",
        "deal_id",
        existing_type=sa.UUID(),
        nullable=True,
    )
    op.add_column(
        "crm_commissions",
        sa.Column("plan_version_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "crm_commissions",
        sa.Column("commission_event_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "crm_commissions",
        sa.Column("parent_commission_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "crm_commissions",
        sa.Column("payout_batch_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "crm_commissions",
        sa.Column(
            "event_type",
            sa.String(length=40),
            server_default=sa.text("'deal_won'"),
            nullable=False,
        ),
    )
    op.add_column(
        "crm_commissions",
        sa.Column("event_date", sa.Date(), nullable=True),
    )
    op.add_column(
        "crm_commissions",
        sa.Column(
            "basis_type",
            sa.String(length=30),
            server_default=sa.text("'booked'"),
            nullable=False,
        ),
    )
    op.add_column(
        "crm_commissions",
        sa.Column(
            "currency",
            sa.String(length=10),
            server_default=sa.text("'INR'"),
            nullable=False,
        ),
    )
    op.add_column(
        "crm_commissions",
        sa.Column(
            "split_pct",
            sa.Numeric(7, 4),
            server_default=sa.text("100"),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "fk_crm_commissions_plan_version_id",
        "crm_commissions",
        "crm_commission_plan_versions",
        ["plan_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_crm_commissions_commission_event_id",
        "crm_commissions",
        "crm_commission_events",
        ["commission_event_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_crm_commissions_parent_commission_id",
        "crm_commissions",
        "crm_commissions",
        ["parent_commission_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_crm_commissions_payout_batch_id",
        "crm_commissions",
        "crm_commission_payout_batches",
        ["payout_batch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    for column in (
        "plan_version_id",
        "commission_event_id",
        "parent_commission_id",
        "payout_batch_id",
        "event_type",
        "event_date",
        "currency",
    ):
        op.create_index(
            op.f(f"ix_crm_commissions_{column}"),
            "crm_commissions",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for column in (
        "currency",
        "event_date",
        "event_type",
        "payout_batch_id",
        "parent_commission_id",
        "commission_event_id",
        "plan_version_id",
    ):
        op.drop_index(op.f(f"ix_crm_commissions_{column}"), table_name="crm_commissions")
    op.drop_constraint(
        "fk_crm_commissions_payout_batch_id", "crm_commissions", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_crm_commissions_parent_commission_id", "crm_commissions", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_crm_commissions_commission_event_id", "crm_commissions", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_crm_commissions_plan_version_id", "crm_commissions", type_="foreignkey"
    )
    for column in (
        "split_pct",
        "currency",
        "basis_type",
        "event_date",
        "event_type",
        "payout_batch_id",
        "parent_commission_id",
        "commission_event_id",
        "plan_version_id",
    ):
        op.drop_column("crm_commissions", column)
    op.alter_column(
        "crm_commissions",
        "deal_id",
        existing_type=sa.UUID(),
        nullable=False,
    )
    op.drop_table("crm_commission_disputes")
    op.drop_table("crm_commission_payout_items")
    op.drop_table("crm_commission_payout_batches")
    op.drop_table("crm_commission_events")
    op.drop_table("crm_commission_plan_versions")
    op.drop_table("crm_commission_plans")

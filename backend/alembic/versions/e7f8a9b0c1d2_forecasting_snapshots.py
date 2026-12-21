"""forecast snapshots and adjustments

Revision ID: e7f8a9b0c1d2
Revises: d6e7f8a9b0c1
Create Date: 2026-12-21 11:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7f8a9b0c1d2"
down_revision: str | None = "d6e7f8a9b0c1"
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
        "crm_forecast_snapshots",
        sa.Column("name", sa.String(length=160), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("scope_type", sa.String(length=30), server_default=sa.text("'company'"), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("team", sa.String(length=120), nullable=True),
        sa.Column("currency", sa.String(length=10), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("commit_criteria_version", sa.String(length=60), nullable=False),
        sa.Column("inputs_hash", sa.String(length=64), nullable=False),
        sa.Column("deal_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("committed_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("best_case_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("pipeline_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("weighted_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("adjustment_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("forecast_total_amount", sa.Numeric(14, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("items", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("category_totals", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("scenarios", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("data_quality_warnings", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("inputs", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
    )
    for column in (
        "tenant_id",
        "is_active",
        "period_start",
        "period_end",
        "scope_type",
        "owner_id",
        "territory_id",
        "team",
        "as_of",
        "inputs_hash",
    ):
        op.create_index(op.f(f"ix_crm_forecast_snapshots_{column}"), "crm_forecast_snapshots", [column], unique=False)

    op.create_table(
        "crm_forecast_adjustments",
        sa.Column("snapshot_id", sa.UUID(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("scope_type", sa.String(length=30), server_default=sa.text("'company'"), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("territory_id", sa.UUID(), nullable=True),
        sa.Column("team", sa.String(length=120), nullable=True),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("adjusted_by_id", sa.UUID(), nullable=True),
        sa.Column("adjusted_at", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["snapshot_id"], ["crm_forecast_snapshots.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["adjusted_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    for column in (
        "tenant_id",
        "is_active",
        "snapshot_id",
        "period_start",
        "period_end",
        "scope_type",
        "owner_id",
        "territory_id",
        "team",
        "category",
    ):
        op.create_index(op.f(f"ix_crm_forecast_adjustments_{column}"), "crm_forecast_adjustments", [column], unique=False)


def downgrade() -> None:
    op.drop_table("crm_forecast_adjustments")
    op.drop_table("crm_forecast_snapshots")

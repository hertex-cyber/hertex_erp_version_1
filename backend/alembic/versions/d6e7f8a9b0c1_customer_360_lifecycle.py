"""customer 360, lifecycle, onboarding, health and opportunities

Revision ID: d6e7f8a9b0c1
Revises: c5e6f7a8b9c0
Create Date: 2026-12-21 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d6e7f8a9b0c1"
down_revision: str | None = "c5e6f7a8b9c0"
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


def _base_indexes(table: str, extra: tuple[str, ...] = ()) -> None:
    op.create_index(op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False)
    op.create_index(op.f(f"ix_{table}_is_active"), table, ["is_active"], unique=False)
    for column in extra:
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column], unique=False)


def upgrade() -> None:
    op.create_table(
        "crm_lifecycle_stages",
        sa.Column("code", sa.String(length=60), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sequence", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_terminal", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "allowed_transitions",
            sa.JSON(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        *_base_columns(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_crm_lifecycle_stages_tenant_code"),
    )
    _base_indexes("crm_lifecycle_stages", ("code",))

    op.create_table(
        "crm_customer_lifecycle_states",
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("current_stage_id", sa.UUID(), nullable=True),
        sa.Column(
            "current_stage_code",
            sa.String(length=60),
            server_default=sa.text("'prospect'"),
            nullable=False,
        ),
        sa.Column("stage_since", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["current_stage_id"], ["crm_lifecycle_stages.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "customer_id",
            name="uq_crm_customer_lifecycle_states_customer",
        ),
    )
    _base_indexes("crm_customer_lifecycle_states", ("customer_id", "current_stage_code"))

    op.create_table(
        "crm_customer_lifecycle_transitions",
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("from_stage_code", sa.String(length=60), nullable=True),
        sa.Column("to_stage_code", sa.String(length=60), nullable=False),
        sa.Column("to_stage_id", sa.UUID(), nullable=True),
        sa.Column("reason_code", sa.String(length=80), nullable=True),
        sa.Column("reason_notes", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=40), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("transitioned_by_id", sa.UUID(), nullable=True),
        sa.Column("transitioned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "metadata_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["to_stage_id"], ["crm_lifecycle_stages.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["transitioned_by_id"], ["users.id"], ondelete="SET NULL"
        ),
    )
    _base_indexes(
        "crm_customer_lifecycle_transitions",
        ("customer_id", "to_stage_code", "transitioned_at"),
    )

    op.create_table(
        "crm_customer_onboarding_plans",
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=30), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("customer_success_owner_id", sa.UUID(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("target_go_live_date", sa.Date(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["customer_success_owner_id"], ["users.id"], ondelete="SET NULL"
        ),
    )
    _base_indexes(
        "crm_customer_onboarding_plans",
        ("customer_id", "status", "customer_success_owner_id"),
    )

    op.create_table(
        "crm_customer_onboarding_milestones",
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sequence", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=30), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by_id", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["crm_customer_onboarding_plans.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["completed_by_id"], ["users.id"], ondelete="SET NULL"
        ),
    )
    _base_indexes("crm_customer_onboarding_milestones", ("plan_id", "status"))

    op.create_table(
        "crm_customer_health_snapshots",
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("score", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("band", sa.String(length=20), nullable=False),
        sa.Column("model_version", sa.String(length=40), nullable=False),
        sa.Column(
            "components",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "inputs",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("inputs_hash", sa.String(length=64), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("calculated_by_id", sa.UUID(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["calculated_by_id"], ["users.id"], ondelete="SET NULL"
        ),
    )
    _base_indexes(
        "crm_customer_health_snapshots",
        ("customer_id", "inputs_hash", "calculated_at"),
    )

    op.create_table(
        "crm_customer_opportunities",
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=30), server_default=sa.text("'open'"), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), server_default=sa.text("0"), nullable=False),
        sa.Column("currency", sa.String(length=10), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("source_order_id", sa.UUID(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
    )
    _base_indexes("crm_customer_opportunities", ("customer_id", "kind", "status"))

    op.create_table(
        "crm_customer_lifecycle_outcomes",
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("reason_code", sa.String(length=80), nullable=False),
        sa.Column("reason_notes", sa.Text(), nullable=True),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_by_id", sa.UUID(), nullable=True),
        sa.Column("win_back_eligible", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by_id"], ["users.id"], ondelete="SET NULL"
        ),
    )
    _base_indexes("crm_customer_lifecycle_outcomes", ("customer_id", "outcome"))

    op.add_column(
        "crm_journey_enrollments",
        sa.Column("customer_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_crm_journey_enrollments_customer_id",
        "crm_journey_enrollments",
        "customers",
        ["customer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_crm_journey_enrollments_customer_id"),
        "crm_journey_enrollments",
        ["customer_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_crm_journey_enrollments_customer_id"),
        table_name="crm_journey_enrollments",
    )
    op.drop_constraint(
        "fk_crm_journey_enrollments_customer_id",
        "crm_journey_enrollments",
        type_="foreignkey",
    )
    op.drop_column("crm_journey_enrollments", "customer_id")
    op.drop_table("crm_customer_lifecycle_outcomes")
    op.drop_table("crm_customer_opportunities")
    op.drop_table("crm_customer_health_snapshots")
    op.drop_table("crm_customer_onboarding_milestones")
    op.drop_table("crm_customer_onboarding_plans")
    op.drop_table("crm_customer_lifecycle_transitions")
    op.drop_table("crm_customer_lifecycle_states")
    op.drop_table("crm_lifecycle_stages")

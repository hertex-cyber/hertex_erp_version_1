"""crm journey versioning, execution ledger and task escalation fields

Revision ID: a3c4d5e6f7a8
Revises: f2b3c4d5e6a7
Create Date: 2026-12-20 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a3c4d5e6f7a8"
down_revision: str | None = "f2b3c4d5e6a7"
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
    op.add_column("crm_journeys", sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False))
    op.add_column("crm_journeys", sa.Column("published_version", sa.Integer(), nullable=True))
    op.add_column("crm_journeys", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("crm_journeys", sa.Column("goal", sa.JSON(), server_default=sa.text("'{}'"), nullable=False))
    op.add_column("crm_journeys", sa.Column("exit_conditions", sa.JSON(), server_default=sa.text("'{}'"), nullable=False))
    op.add_column("crm_journeys", sa.Column("quiet_hours", sa.JSON(), server_default=sa.text("'{}'"), nullable=False))
    op.add_column("crm_journeys", sa.Column("channel_rules", sa.JSON(), server_default=sa.text("'{}'"), nullable=False))

    op.create_table(
        "crm_journey_versions",
        sa.Column("journey_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("trigger_event", sa.String(length=80), nullable=False),
        sa.Column("conditions", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("goal", sa.JSON(), nullable=False),
        sa.Column("exit_conditions", sa.JSON(), nullable=False),
        sa.Column("quiet_hours", sa.JSON(), nullable=False),
        sa.Column("channel_rules", sa.JSON(), nullable=False),
        sa.Column("published_by_id", sa.UUID(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["journey_id"], ["crm_journeys.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id", "journey_id", "version", name="uq_crm_journey_versions_tenant_journey_version"
        ),
    )
    _base_indexes("crm_journey_versions", ("journey_id", "version"))

    op.create_table(
        "crm_journey_step_executions",
        sa.Column("journey_id", sa.UUID(), nullable=False),
        sa.Column("enrollment_id", sa.UUID(), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("action_key", sa.String(length=120), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lock_owner", sa.String(length=120), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replay_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["journey_id"], ["crm_journeys.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["enrollment_id"], ["crm_journey_enrollments.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "tenant_id",
            "enrollment_id",
            "step_index",
            "action_key",
            name="uq_crm_journey_executions_tenant_enrollment_step",
        ),
    )
    _base_indexes(
        "crm_journey_step_executions",
        ("journey_id", "enrollment_id", "status", "next_attempt_at"),
    )

    op.add_column(
        "crm_journey_enrollments",
        sa.Column("journey_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("crm_journey_enrollments", sa.Column("exit_reason", sa.String(length=120), nullable=True))
    op.drop_constraint(
        "uq_crm_journey_enrollments_tenant_journey_lead",
        "crm_journey_enrollments",
        type_="unique",
    )
    op.add_column("crm_activities", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("crm_activities", "escalated_at")
    op.create_unique_constraint(
        "uq_crm_journey_enrollments_tenant_journey_lead",
        "crm_journey_enrollments",
        ["tenant_id", "journey_id", "lead_id"],
    )
    op.drop_column("crm_journey_enrollments", "exit_reason")
    op.drop_column("crm_journey_enrollments", "journey_version")
    for table in ("crm_journey_step_executions", "crm_journey_versions"):
        op.drop_table(table)
    for column in (
        "channel_rules",
        "quiet_hours",
        "exit_conditions",
        "goal",
        "published_at",
        "published_version",
        "version",
    ):
        op.drop_column("crm_journeys", column)

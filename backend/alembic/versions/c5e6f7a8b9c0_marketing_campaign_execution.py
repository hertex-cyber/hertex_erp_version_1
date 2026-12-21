"""marketing templates, segment versions, recipient ledger and suppressions

Revision ID: c5e6f7a8b9c0
Revises: b4d5e6f7a8b9
Create Date: 2026-12-20 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5e6f7a8b9c0"
down_revision: str | None = "b4d5e6f7a8b9"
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
        "marketing_templates",
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("channel", sa.String(length=40), server_default=sa.text("'whatsapp'"), nullable=False),
        sa.Column("language", sa.String(length=20), server_default=sa.text("'en'"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=30), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("current_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("approved_version", sa.Integer(), nullable=True),
        *_base_columns(),
        sa.UniqueConstraint("tenant_id", "name", name="uq_marketing_templates_tenant_name"),
    )
    _base_indexes("marketing_templates", ("name", "channel", "status"))

    op.create_table(
        "marketing_template_versions",
        sa.Column("template_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(length=20), server_default=sa.text("'en'"), nullable=False),
        sa.Column("subject", sa.String(length=300), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("variables", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("status", sa.String(length=30), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("provider_status", sa.String(length=30), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("provider_template_name", sa.String(length=200), nullable=True),
        sa.Column("approval_note", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["template_id"], ["marketing_templates.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "template_id",
            "version",
            name="uq_marketing_template_versions_tenant_template_version",
        ),
    )
    _base_indexes("marketing_template_versions", ("template_id", "status"))

    op.create_table(
        "marketing_campaign_recipients",
        sa.Column("campaign_id", sa.UUID(), nullable=False),
        sa.Column("campaign_send_id", sa.UUID(), nullable=True),
        sa.Column("segment_id", sa.UUID(), nullable=True),
        sa.Column("template_version_id", sa.UUID(), nullable=True),
        sa.Column("recipient_type", sa.String(length=20), nullable=False),
        sa.Column("recipient_id", sa.UUID(), nullable=False),
        sa.Column("address", sa.String(length=255), nullable=False),
        sa.Column("channel", sa.String(length=40), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("unsubscribe_token", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=30), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("reason", sa.String(length=120), nullable=True),
        sa.Column("consent_status", sa.String(length=30), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lock_owner", sa.String(length=120), nullable=True),
        sa.Column("provider_message_id", sa.String(length=160), nullable=True),
        sa.Column("channel_message_id", sa.UUID(), nullable=True),
        sa.Column("rendered_subject", sa.String(length=500), nullable=True),
        sa.Column("rendered_body", sa.Text(), nullable=True),
        sa.Column("variables", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("consent_snapshot", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("metadata_json", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("converted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("conversion_reference", sa.String(length=160), nullable=True),
        sa.Column("conversion_value", sa.Numeric(14, 2), nullable=True),
        sa.Column("conversion_currency", sa.String(length=3), nullable=True),
        sa.Column("replay_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["campaign_id"], ["marketing_campaigns.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["campaign_send_id"], ["marketing_campaign_sends.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["segment_id"], ["marketing_segments.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["marketing_template_versions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["channel_message_id"], ["channel_messages.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "campaign_id",
            "idempotency_key",
            name="uq_marketing_recipients_tenant_campaign_key",
        ),
        sa.UniqueConstraint(
            "unsubscribe_token", name="uq_marketing_campaign_recipients_token"
        ),
    )
    _base_indexes(
        "marketing_campaign_recipients",
        (
            "campaign_id",
            "campaign_send_id",
            "recipient_type",
            "recipient_id",
            "address",
            "channel",
            "idempotency_key",
            "status",
            "next_attempt_at",
            "provider_message_id",
        ),
    )

    op.create_table(
        "marketing_suppressions",
        sa.Column("channel", sa.String(length=40), nullable=False),
        sa.Column("address", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.String(length=60), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("source", sa.String(length=160), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.UniqueConstraint(
            "tenant_id",
            "channel",
            "address",
            name="uq_marketing_suppressions_tenant_channel_address",
        ),
    )
    _base_indexes("marketing_suppressions", ("channel", "address"))

    op.add_column("marketing_segments", sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False))

    op.add_column("marketing_campaigns", sa.Column("segment_id", sa.UUID(), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("template_id", sa.UUID(), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("template_version_id", sa.UUID(), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("segment_version", sa.Integer(), nullable=True))
    op.add_column(
        "marketing_campaigns",
        sa.Column("segment_snapshot", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("template_snapshot", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("batch_size", sa.Integer(), server_default=sa.text("100"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("rate_limit_per_minute", sa.Integer(), server_default=sa.text("60"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("retry_backoff_seconds", sa.Integer(), server_default=sa.text("300"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("quiet_hours", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("channel_window", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column("marketing_campaigns", sa.Column("approved_by_id", sa.UUID(), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("launched_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketing_campaigns", sa.Column("last_error", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_marketing_campaigns_segment",
        "marketing_campaigns",
        "marketing_segments",
        ["segment_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_marketing_campaigns_template",
        "marketing_campaigns",
        "marketing_templates",
        ["template_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_marketing_campaigns_template_version",
        "marketing_campaigns",
        "marketing_template_versions",
        ["template_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_marketing_campaigns_approved_by",
        "marketing_campaigns",
        "users",
        ["approved_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_marketing_campaigns_segment_id", "marketing_campaigns", ["segment_id"])
    op.create_index("ix_marketing_campaigns_template_id", "marketing_campaigns", ["template_id"])

    op.add_column(
        "marketing_campaign_sends", sa.Column("template_version_id", sa.UUID(), nullable=True)
    )
    op.add_column(
        "marketing_campaign_sends", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "marketing_campaign_sends", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("total_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("queued_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("read_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("skipped_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("suppressed_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("opted_out_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("dead_letter_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("converted_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("marketing_campaign_sends", sa.Column("last_error", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_marketing_campaign_sends_template_version",
        "marketing_campaign_sends",
        "marketing_template_versions",
        ["template_version_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_marketing_campaign_sends_template_version",
        "marketing_campaign_sends",
        type_="foreignkey",
    )
    for column in (
        "last_error",
        "converted_count",
        "dead_letter_count",
        "opted_out_count",
        "suppressed_count",
        "skipped_count",
        "read_count",
        "queued_count",
        "total_count",
        "completed_at",
        "started_at",
        "template_version_id",
    ):
        op.drop_column("marketing_campaign_sends", column)

    op.drop_index("ix_marketing_campaigns_template_id", table_name="marketing_campaigns")
    op.drop_index("ix_marketing_campaigns_segment_id", table_name="marketing_campaigns")
    for constraint in (
        "fk_marketing_campaigns_approved_by",
        "fk_marketing_campaigns_template_version",
        "fk_marketing_campaigns_template",
        "fk_marketing_campaigns_segment",
    ):
        op.drop_constraint(constraint, "marketing_campaigns", type_="foreignkey")
    for column in (
        "last_error",
        "completed_at",
        "resumed_at",
        "paused_at",
        "launched_at",
        "approved_at",
        "approved_by_id",
        "channel_window",
        "quiet_hours",
        "retry_backoff_seconds",
        "max_attempts",
        "rate_limit_per_minute",
        "batch_size",
        "template_snapshot",
        "segment_snapshot",
        "segment_version",
        "template_version_id",
        "template_id",
        "segment_id",
    ):
        op.drop_column("marketing_campaigns", column)
    op.drop_column("marketing_segments", "version")

    op.drop_table("marketing_suppressions")
    op.drop_table("marketing_campaign_recipients")
    op.drop_table("marketing_template_versions")
    op.drop_table("marketing_templates")

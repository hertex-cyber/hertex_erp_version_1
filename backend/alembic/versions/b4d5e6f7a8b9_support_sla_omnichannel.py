"""support SLA policies, queues, events, CSAT, attachments and omnichannel fields

Revision ID: b4d5e6f7a8b9
Revises: a3c4d5e6f7a8
Create Date: 2026-12-20 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b4d5e6f7a8b9"
down_revision: str | None = "a3c4d5e6f7a8"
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
        "support_sla_policies",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("priority", sa.String(length=20), server_default=sa.text("'medium'"), nullable=False),
        sa.Column("channel", sa.String(length=30), server_default=sa.text("'*'"), nullable=False),
        sa.Column("first_response_minutes", sa.Integer(), server_default=sa.text("240"), nullable=False),
        sa.Column("resolution_minutes", sa.Integer(), server_default=sa.text("1440"), nullable=False),
        sa.Column("business_hours_only", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("business_calendar", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("reopen_window_hours", sa.Integer(), server_default=sa.text("168"), nullable=False),
        sa.Column("escalation_user_id", sa.UUID(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["escalation_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_support_sla_policies_tenant_name"),
    )
    _base_indexes("support_sla_policies", ("priority", "channel"))

    op.create_table(
        "support_queues",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("channels", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("skills", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("strategy", sa.String(length=30), server_default=sa.text("'round_robin'"), nullable=False),
        sa.Column("cursor", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *_base_columns(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_support_queues_tenant_code"),
    )
    _base_indexes("support_queues", ("code",))

    op.create_table(
        "support_queue_members",
        sa.Column("queue_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("skills", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("is_available", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("capacity", sa.Integer(), server_default=sa.text("10"), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["queue_id"], ["support_queues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "tenant_id", "queue_id", "user_id", name="uq_support_queue_members_tenant_queue_user"
        ),
    )
    _base_indexes("support_queue_members", ("queue_id", "user_id", "is_available"))

    op.create_table(
        "support_ticket_events",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["ticket_id"], ["support_tickets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
    )
    _base_indexes("support_ticket_events", ("ticket_id", "event_type", "at"))

    op.create_table(
        "support_csat",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["ticket_id"], ["support_tickets.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "ticket_id", name="uq_support_csat_tenant_ticket"),
    )
    _base_indexes("support_csat", ("ticket_id",))

    op.create_table(
        "support_attachments",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("uploaded_by_id", sa.UUID(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=False),
        sa.Column("scan_status", sa.String(length=20), server_default=sa.text("'safe'"), nullable=False),
        sa.Column("metadata_json", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["ticket_id"], ["support_tickets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    _base_indexes("support_attachments", ("ticket_id", "scan_status"))

    op.add_column("support_tickets", sa.Column("linked_lead_id", sa.UUID(), nullable=True))
    op.add_column("support_tickets", sa.Column("linked_contact_id", sa.UUID(), nullable=True))
    op.add_column("support_tickets", sa.Column("requester_phone", sa.String(length=30), nullable=True))
    op.add_column("support_tickets", sa.Column("queue_id", sa.UUID(), nullable=True))
    op.add_column("support_tickets", sa.Column("sla_policy_id", sa.UUID(), nullable=True))
    op.add_column("support_tickets", sa.Column("sla_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("first_response_due_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("first_response_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("first_response_breached_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("resolution_breached_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("breached_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("support_tickets", sa.Column("escalated_to_id", sa.UUID(), nullable=True))
    op.add_column("support_tickets", sa.Column("resolution_window_minutes", sa.Integer(), nullable=True))
    op.add_column("support_tickets", sa.Column("resolution_note", sa.Text(), nullable=True))
    op.add_column("support_tickets", sa.Column("resolution_category", sa.String(length=80), nullable=True))
    op.add_column("support_tickets", sa.Column("reopened_count", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.add_column("support_tickets", sa.Column("csat_rating", sa.Integer(), nullable=True))
    op.add_column("support_tickets", sa.Column("tags", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.add_column("support_tickets", sa.Column("required_skills", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.create_foreign_key("fk_support_tickets_linked_lead", "support_tickets", "crm_leads", ["linked_lead_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_support_tickets_linked_contact", "support_tickets", "crm_contacts", ["linked_contact_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_support_tickets_queue", "support_tickets", "support_queues", ["queue_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_support_tickets_sla_policy", "support_tickets", "support_sla_policies", ["sla_policy_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_support_tickets_escalated_to", "support_tickets", "users", ["escalated_to_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_support_tickets_queue_id", "support_tickets", ["queue_id"])
    op.create_index("ix_support_tickets_requester_phone", "support_tickets", ["requester_phone"])
    op.create_index("ix_support_tickets_linked_lead_id", "support_tickets", ["linked_lead_id"])
    op.create_index("ix_support_tickets_linked_contact_id", "support_tickets", ["linked_contact_id"])
    op.create_index("ix_support_tickets_assignee_id", "support_tickets", ["assignee_id"])
    op.create_index("ix_support_tickets_sla_due_at", "support_tickets", ["sla_due_at"])
    op.create_index("ix_support_tickets_first_response_due_at", "support_tickets", ["first_response_due_at"])
    op.create_index("ix_support_tickets_breached_at", "support_tickets", ["breached_at"])
    op.create_index("ix_support_tickets_resolution_category", "support_tickets", ["resolution_category"])

    op.add_column("support_ticket_messages", sa.Column("direction", sa.String(length=20), server_default=sa.text("'outbound'"), nullable=False))
    op.add_column("support_ticket_messages", sa.Column("message_type", sa.String(length=20), server_default=sa.text("'text'"), nullable=False))
    op.add_column("support_ticket_messages", sa.Column("attachment_ids", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.add_column("support_ticket_messages", sa.Column("channel_message_id", sa.UUID(), nullable=True))
    op.add_column("support_ticket_messages", sa.Column("external_message_id", sa.String(length=160), nullable=True))
    op.create_foreign_key("fk_support_ticket_messages_channel_message", "support_ticket_messages", "channel_messages", ["channel_message_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("uq_support_ticket_messages_tenant_channel_message", "support_ticket_messages", ["tenant_id", "channel_message_id"])
    op.create_index("ix_support_ticket_messages_channel_message_id", "support_ticket_messages", ["channel_message_id"])
    op.create_index("ix_support_ticket_messages_external_message_id", "support_ticket_messages", ["external_message_id"])


def downgrade() -> None:
    op.drop_index("ix_support_ticket_messages_external_message_id", table_name="support_ticket_messages")
    op.drop_index("ix_support_ticket_messages_channel_message_id", table_name="support_ticket_messages")
    op.drop_constraint("uq_support_ticket_messages_tenant_channel_message", "support_ticket_messages", type_="unique")
    op.drop_constraint("fk_support_ticket_messages_channel_message", "support_ticket_messages", type_="foreignkey")
    for column in ("external_message_id", "channel_message_id", "attachment_ids", "message_type", "direction"):
        op.drop_column("support_ticket_messages", column)

    for index in (
        "ix_support_tickets_resolution_category",
        "ix_support_tickets_breached_at",
        "ix_support_tickets_first_response_due_at",
        "ix_support_tickets_sla_due_at",
        "ix_support_tickets_assignee_id",
        "ix_support_tickets_linked_contact_id",
        "ix_support_tickets_linked_lead_id",
        "ix_support_tickets_requester_phone",
        "ix_support_tickets_queue_id",
    ):
        op.drop_index(index, table_name="support_tickets")
    for constraint in (
        "fk_support_tickets_escalated_to",
        "fk_support_tickets_sla_policy",
        "fk_support_tickets_queue",
        "fk_support_tickets_linked_contact",
        "fk_support_tickets_linked_lead",
    ):
        op.drop_constraint(constraint, "support_tickets", type_="foreignkey")
    for column in (
        "required_skills", "tags", "csat_rating", "reopened_count", "resolution_category",
        "resolution_note", "resolution_window_minutes", "escalated_to_id", "escalated_at",
        "breached_at", "resolution_breached_at", "first_response_breached_at",
        "first_response_at", "first_response_due_at", "sla_started_at", "sla_policy_id",
        "queue_id", "requester_phone", "linked_contact_id", "linked_lead_id",
    ):
        op.drop_column("support_tickets", column)
    for table in (
        "support_attachments", "support_csat", "support_ticket_events",
        "support_queue_members", "support_queues", "support_sla_policies",
    ):
        op.drop_table(table)

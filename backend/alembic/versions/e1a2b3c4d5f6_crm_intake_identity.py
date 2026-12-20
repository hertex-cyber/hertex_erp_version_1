"""crm intake and identity resolution

Revision ID: e1a2b3c4d5f6
Revises: d8f4a2b6c1e3
Create Date: 2026-12-20 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e1a2b3c4d5f6"
down_revision: str | None = "d8f4a2b6c1e3"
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
        "crm_intake_forms",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("token", sa.String(length=120), nullable=False),
        sa.Column("source", sa.String(length=60), nullable=False),
        sa.Column("default_owner_id", sa.UUID(), nullable=True),
        sa.Column("default_territory_id", sa.UUID(), nullable=True),
        sa.Column("settings", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["default_owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["default_territory_id"], ["crm_territories.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("token", name="uq_crm_intake_forms_token"),
    )
    _base_indexes("crm_intake_forms", ("name", "token"))

    op.create_table(
        "crm_lead_intake_events",
        sa.Column("request_version", sa.String(length=20), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=60), nullable=False),
        sa.Column("channel", sa.String(length=40), nullable=True),
        sa.Column("external_event_id", sa.String(length=160), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("lead_id", sa.UUID(), nullable=True),
        sa.Column("matched_by", sa.String(length=40), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("normalized", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=120), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id", "provider", "idempotency_key",
            name="uq_crm_intake_events_tenant_provider_key",
        ),
    )
    _base_indexes(
        "crm_lead_intake_events",
        ("provider", "source", "channel", "external_event_id", "idempotency_key", "status", "lead_id", "correlation_id", "occurred_at"),
    )

    op.create_table(
        "crm_lead_touchpoints",
        sa.Column("lead_id", sa.UUID(), nullable=False),
        sa.Column("contact_id", sa.UUID(), nullable=True),
        sa.Column("channel", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=60), nullable=False),
        sa.Column("medium", sa.String(length=120), nullable=True),
        sa.Column("campaign", sa.String(length=160), nullable=True),
        sa.Column("term", sa.String(length=160), nullable=True),
        sa.Column("content", sa.String(length=160), nullable=True),
        sa.Column("campaign_ref", sa.String(length=160), nullable=True),
        sa.Column("adset_ref", sa.String(length=160), nullable=True),
        sa.Column("ad_ref", sa.String(length=160), nullable=True),
        sa.Column("creative_ref", sa.String(length=160), nullable=True),
        sa.Column("click_id", sa.String(length=160), nullable=True),
        sa.Column("landing_page", sa.String(length=500), nullable=True),
        sa.Column("external_ref", sa.String(length=160), nullable=True),
        sa.Column("touchpoint_key", sa.String(length=160), nullable=False),
        sa.Column("first_touch", sa.Boolean(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["crm_contacts.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "touchpoint_key", name="uq_crm_touchpoints_tenant_key"),
    )
    _base_indexes(
        "crm_lead_touchpoints",
        ("lead_id", "contact_id", "channel", "source", "campaign_ref", "click_id", "external_ref", "touchpoint_key", "first_touch", "occurred_at"),
    )

    op.create_table(
        "crm_lead_import_batches",
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("valid_count", sa.Integer(), nullable=False),
        sa.Column("duplicate_count", sa.Integer(), nullable=False),
        sa.Column("invalid_count", sa.Integer(), nullable=False),
        sa.Column("committed_count", sa.Integer(), nullable=False),
        sa.Column("preview", sa.JSON(), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_crm_import_batches_tenant_key"),
    )
    _base_indexes("crm_lead_import_batches", ("status", "idempotency_key"))


def downgrade() -> None:
    for table in (
        "crm_lead_import_batches",
        "crm_lead_touchpoints",
        "crm_lead_intake_events",
        "crm_intake_forms",
    ):
        op.drop_table(table)

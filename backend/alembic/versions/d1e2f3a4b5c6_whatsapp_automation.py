"""Tenant-scoped WhatsApp Business accounts, template metadata and campaign tracking.

Revision ID: d1e2f3a4b5c6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-25 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "a9b8c7d6e5f4"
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
        "integration_whatsapp_accounts",
        *_base_columns(),
        sa.Column("phone_number_id", sa.String(length=160), nullable=False),
        sa.Column("waba_id", sa.String(length=160), nullable=True),
        sa.Column("display_phone_number", sa.String(length=40), nullable=True),
        sa.Column("verified_name", sa.String(length=200), nullable=True),
        sa.Column("access_token_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("access_token_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("access_token_key_version", sa.Integer(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("quality_rating", sa.String(length=40), nullable=True),
        sa.Column("messaging_limit_tier", sa.String(length=80), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("webhook_subscribed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_metadata", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "phone_number_id", name="uq_whatsapp_accounts_tenant_phone_number"
        ),
    )
    op.create_index(
        "ix_integration_whatsapp_accounts_phone_number_id",
        "integration_whatsapp_accounts",
        ["phone_number_id"],
    )
    op.create_index(
        "ix_integration_whatsapp_accounts_waba_id",
        "integration_whatsapp_accounts",
        ["waba_id"],
    )

    op.add_column(
        "marketing_template_versions",
        sa.Column("provider_template_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "marketing_template_versions",
        sa.Column("provider_category", sa.String(length=40), server_default=sa.text("'marketing'"), nullable=False),
    )
    op.add_column(
        "marketing_template_versions",
        sa.Column("provider_components", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
    )
    op.add_column(
        "marketing_template_versions",
        sa.Column("parameter_mapping", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column(
        "marketing_template_versions",
        sa.Column("provider_payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column(
        "marketing_template_versions",
        sa.Column("provider_rejected_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "marketing_template_versions",
        sa.Column("provider_synced_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.add_column(
        "marketing_campaigns",
        sa.Column("whatsapp_account_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "marketing_campaigns",
        sa.Column("timezone", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_marketing_campaigns_whatsapp_account",
        "marketing_campaigns",
        "integration_whatsapp_accounts",
        ["whatsapp_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_marketing_campaigns_whatsapp_account_id",
        "marketing_campaigns",
        ["whatsapp_account_id"],
    )

    op.add_column(
        "marketing_campaign_sends",
        sa.Column("whatsapp_account_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("provider_phone_number_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "marketing_campaign_sends",
        sa.Column("template_language", sa.String(length=20), nullable=True),
    )
    op.create_foreign_key(
        "fk_marketing_campaign_sends_whatsapp_account",
        "marketing_campaign_sends",
        "integration_whatsapp_accounts",
        ["whatsapp_account_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column(
        "marketing_campaign_recipients",
        sa.Column("provider_status", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "marketing_campaign_recipients",
        sa.Column("provider_error_code", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "marketing_campaign_recipients",
        sa.Column("provider_error_title", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "marketing_campaign_recipients",
        sa.Column("provider_error_detail", sa.Text(), nullable=True),
    )
    op.add_column(
        "marketing_campaign_recipients",
        sa.Column("template_parameters", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
    )


def downgrade() -> None:
    for column in (
        "template_parameters",
        "provider_error_detail",
        "provider_error_title",
        "provider_error_code",
        "provider_status",
    ):
        op.drop_column("marketing_campaign_recipients", column)
    op.drop_constraint(
        "fk_marketing_campaign_sends_whatsapp_account",
        "marketing_campaign_sends",
        type_="foreignkey",
    )
    for column in (
        "template_language",
        "provider_phone_number_id",
        "whatsapp_account_id",
    ):
        op.drop_column("marketing_campaign_sends", column)
    op.drop_index(
        "ix_marketing_campaigns_whatsapp_account_id",
        table_name="marketing_campaigns",
    )
    op.drop_constraint(
        "fk_marketing_campaigns_whatsapp_account",
        "marketing_campaigns",
        type_="foreignkey",
    )
    for column in ("timezone", "scheduled_at", "whatsapp_account_id"):
        op.drop_column("marketing_campaigns", column)
    for column in (
        "provider_synced_at",
        "provider_rejected_reason",
        "provider_payload",
        "parameter_mapping",
        "provider_components",
        "provider_category",
        "provider_template_id",
    ):
        op.drop_column("marketing_template_versions", column)
    op.drop_table("integration_whatsapp_accounts")

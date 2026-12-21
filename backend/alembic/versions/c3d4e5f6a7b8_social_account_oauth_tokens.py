"""Store encrypted OAuth tokens on CRM social accounts."""

from alembic import op
import sqlalchemy as sa

revision = "c3d4e5f6a7b8"
down_revision = "b0c1d2e3f4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "crm_social_accounts",
        sa.Column("access_token_ciphertext", sa.LargeBinary(), nullable=True),
    )
    op.add_column(
        "crm_social_accounts",
        sa.Column("access_token_nonce", sa.LargeBinary(), nullable=True),
    )
    op.add_column(
        "crm_social_accounts",
        sa.Column("access_token_key_version", sa.Integer(), nullable=True),
    )
    op.add_column(
        "crm_social_accounts",
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "crm_social_accounts",
        sa.Column("provider_metadata", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.alter_column("crm_social_accounts", "provider_metadata", server_default=None)


def downgrade() -> None:
    op.drop_column("crm_social_accounts", "provider_metadata")
    op.drop_column("crm_social_accounts", "token_expires_at")
    op.drop_column("crm_social_accounts", "access_token_key_version")
    op.drop_column("crm_social_accounts", "access_token_nonce")
    op.drop_column("crm_social_accounts", "access_token_ciphertext")

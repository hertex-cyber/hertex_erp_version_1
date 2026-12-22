"""AI Calling agent builder and immutable versions

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-21 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: str | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "calling_agents",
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
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False
        ),
        sa.Column(
            "latest_version_number",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("draft_version_number", sa.Integer(), nullable=True),
        sa.Column("published_version_number", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("tenant_id", "is_active", "name", "status"):
        op.create_index(
            op.f(f"ix_calling_agents_{column}"),
            "calling_agents",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_agents_tenant_status",
        "calling_agents",
        ["tenant_id", "status"],
        unique=False,
    )

    op.create_table(
        "calling_agent_versions",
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
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("agent_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'draft'"), nullable=False
        ),
        sa.Column("config", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by_id", sa.UUID(), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["agent_id"], ["calling_agents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["published_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "agent_id",
            "version_number",
            name="uq_calling_agent_versions_tenant_agent_version",
        ),
    )
    for column in ("tenant_id", "agent_id", "status"):
        op.create_index(
            op.f(f"ix_calling_agent_versions_{column}"),
            "calling_agent_versions",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_agent_versions_tenant_agent",
        "calling_agent_versions",
        ["tenant_id", "agent_id"],
        unique=False,
    )
    op.create_index(
        "uq_calling_agent_versions_one_published",
        "calling_agent_versions",
        ["agent_id"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
        sqlite_where=sa.text("status = 'published'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_calling_agent_versions_one_published", table_name="calling_agent_versions"
    )
    op.drop_index(
        "ix_calling_agent_versions_tenant_agent", table_name="calling_agent_versions"
    )
    for column in ("status", "agent_id", "tenant_id"):
        op.drop_index(
            op.f(f"ix_calling_agent_versions_{column}"),
            table_name="calling_agent_versions",
        )
    op.drop_table("calling_agent_versions")
    op.drop_index("ix_calling_agents_tenant_status", table_name="calling_agents")
    for column in ("status", "name", "is_active", "tenant_id"):
        op.drop_index(
            op.f(f"ix_calling_agents_{column}"), table_name="calling_agents"
        )
    op.drop_table("calling_agents")

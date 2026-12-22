"""AI Calling transcripts, assessments and retention

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-21 21:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: str | None = "f6a7b8c9d0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "calling_transcript_segments",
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
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(length=20), nullable=False),
        sa.Column("start_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("end_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("provider_segment_id", sa.String(length=200), nullable=True),
        sa.Column("is_final", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("source", sa.String(length=40), server_default=sa.text("'api'"), nullable=False),
        sa.ForeignKeyConstraint(["call_id"], ["calling_calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "call_id",
            "sequence",
            name="uq_calling_transcript_segments_tenant_call_sequence",
        ),
    )
    for column in ("tenant_id", "call_id"):
        op.create_index(
            op.f(f"ix_calling_transcript_segments_{column}"),
            "calling_transcript_segments",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_transcript_segments_tenant_call",
        "calling_transcript_segments",
        ["tenant_id", "call_id"],
        unique=False,
    )

    op.create_table(
        "calling_call_assessments",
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
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'needs_review'"), nullable=False
        ),
        sa.Column("outcome", sa.String(length=40), nullable=True),
        sa.Column("qualification_score", sa.Integer(), nullable=True),
        sa.Column("confidence", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "confidence_threshold",
            sa.Float(),
            server_default=sa.text("0.75"),
            nullable=False,
        ),
        sa.Column("low_confidence", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("signals", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("requirements", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("objections", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("recommended_next_action", sa.String(length=50), nullable=True),
        sa.Column(
            "requires_human_review", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("review_decision", sa.String(length=20), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_by_id", sa.UUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["call_id"], ["calling_calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "call_id", name="uq_calling_call_assessments_tenant_call"
        ),
    )
    for column in ("tenant_id", "call_id", "status"):
        op.create_index(
            op.f(f"ix_calling_call_assessments_{column}"),
            "calling_call_assessments",
            [column],
            unique=False,
        )
    op.create_index(
        "ix_calling_call_assessments_tenant_status",
        "calling_call_assessments",
        ["tenant_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_calling_call_assessments_tenant_status",
        table_name="calling_call_assessments",
    )
    for column in ("status", "call_id", "tenant_id"):
        op.drop_index(
            op.f(f"ix_calling_call_assessments_{column}"),
            table_name="calling_call_assessments",
        )
    op.drop_table("calling_call_assessments")

    op.drop_index(
        "ix_calling_transcript_segments_tenant_call",
        table_name="calling_transcript_segments",
    )
    for column in ("call_id", "tenant_id"):
        op.drop_index(
            op.f(f"ix_calling_transcript_segments_{column}"),
            table_name="calling_transcript_segments",
        )
    op.drop_table("calling_transcript_segments")

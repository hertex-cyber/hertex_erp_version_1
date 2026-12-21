"""AI qualification models, predictions and next-best-action recommendations

Revision ID: a9b0c1d2e3f4
Revises: f8a9b0c1d2e3
Create Date: 2026-12-21 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9b0c1d2e3f4"
down_revision: str | None = "f8a9b0c1d2e3"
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
        "crm_qualification_models",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("version", sa.String(length=80), nullable=False),
        sa.Column(
            "model_type",
            sa.String(length=40),
            server_default=sa.text("'logistic_regression'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=30),
            server_default=sa.text("'candidate'"),
            nullable=False,
        ),
        sa.Column("artifact", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("feature_names", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("training_summary", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("metrics", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("baseline_metrics", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("comparison", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("data_quality", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id", "version", name="uq_crm_qualification_models_tenant_version"
        ),
    )
    for column in ("tenant_id", "version", "status", "trained_at"):
        op.create_index(
            op.f(f"ix_crm_qualification_models_{column}"),
            "crm_qualification_models",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_qualification_predictions",
        sa.Column("lead_id", sa.UUID(), nullable=False),
        sa.Column("model_id", sa.UUID(), nullable=True),
        sa.Column("model_version", sa.String(length=80), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("grade", sa.String(length=2), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("components", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("evidence", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("top_features", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("missing_data", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("features", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("baseline_score", sa.Integer(), nullable=False),
        sa.Column("baseline_grade", sa.String(length=2), nullable=False),
        sa.Column("requires_review", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("stale_model", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("fallback_reason", sa.String(length=80), nullable=True),
        sa.Column("predicted_at", sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["model_id"], ["crm_qualification_models.id"], ondelete="SET NULL"
        ),
    )
    for column in ("tenant_id", "lead_id", "model_id", "model_version", "predicted_at"):
        op.create_index(
            op.f(f"ix_crm_qualification_predictions_{column}"),
            "crm_qualification_predictions",
            [column],
            unique=False,
        )

    op.create_table(
        "crm_qualification_recommendations",
        sa.Column("lead_id", sa.UUID(), nullable=False),
        sa.Column("prediction_id", sa.UUID(), nullable=False),
        sa.Column("model_version", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=160), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("due_in_days", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=30),
            server_default=sa.text("'proposed'"),
            nullable=False,
        ),
        sa.Column("override_action", sa.String(length=160), nullable=True),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column("reviewed_by_id", sa.UUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["prediction_id"], ["crm_qualification_predictions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "prediction_id",
            name="uq_crm_qualification_recommendations_prediction",
        ),
    )
    for column in ("tenant_id", "lead_id", "prediction_id", "priority", "status"):
        op.create_index(
            op.f(f"ix_crm_qualification_recommendations_{column}"),
            "crm_qualification_recommendations",
            [column],
            unique=False,
        )


def downgrade() -> None:
    op.drop_table("crm_qualification_recommendations")
    op.drop_table("crm_qualification_predictions")
    op.drop_table("crm_qualification_models")

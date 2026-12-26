"""HR tax workflow, attendance batches, e-sign and positions.

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f0
Create Date: 2026-12-26 11:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b6c7d8e9f0a1"
down_revision: str | None = "a5b6c7d8e9f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _offline() -> bool:
    return bool(op.get_context().as_sql)


def _has_table(table_name: str) -> bool:
    if _offline():
        return False
    return bool(sa.inspect(op.get_bind()).has_table(table_name))


def _column_names(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {str(column["name"]) for column in sa.inspect(op.get_bind()).get_columns(table_name)}


def _index_names(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {
        str(index["name"])
        for index in sa.inspect(op.get_bind()).get_indexes(table_name)
        if index.get("name")
    }


def _add_column(table_name: str, column: sa.Column) -> None:
    if not _has_table(table_name):
        return
    if _offline() or column.name not in _column_names(table_name):
        op.add_column(table_name, column)


def _create_index(name: str, table_name: str, columns: list[str]) -> None:
    if not _has_table(table_name):
        return
    if _offline() or name not in _index_names(table_name):
        op.create_index(name, table_name, columns)


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
    ]


def _base_constraints() -> list:
    return [
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    ]


def upgrade() -> None:
    _add_column("hr_departments", sa.Column("parent_department_id", sa.UUID(), nullable=True))
    _create_index("ix_hr_departments_parent_department_id", "hr_departments", ["parent_department_id"])
    if _has_table("hr_departments") and "parent_department_id" in _column_names("hr_departments"):
        bind = None if _offline() else op.get_bind()
        if bind is None or bind.dialect.name != "sqlite":
            if bind is not None:
                fks = {fk.get("name") for fk in sa.inspect(bind).get_foreign_keys("hr_departments")}
                if "fk_hr_departments_parent" not in fks:
                    op.create_foreign_key(
                        "fk_hr_departments_parent",
                        "hr_departments",
                        "hr_departments",
                        ["parent_department_id"],
                        ["id"],
                        ondelete="SET NULL",
                    )
        else:
            with op.batch_alter_table("hr_departments", recreate="always") as batch:
                batch.create_foreign_key(
                    "fk_hr_departments_parent",
                    "hr_departments",
                    ["parent_department_id"],
                    ["id"],
                    ondelete="SET NULL",
                )

    _add_column("hr_tax_declarations", sa.Column("submitted_by_id", sa.UUID(), nullable=True))
    _add_column("hr_tax_declarations", sa.Column("verification_json", sa.JSON(), nullable=True))
    _add_column("hr_tax_declarations", sa.Column("rejection_reason", sa.Text(), nullable=True))
    for index_name, column in (
        ("ix_hr_tax_declarations_submitted_by_id", "submitted_by_id"),
        ("ix_hr_tax_declarations_rejection_reason", "rejection_reason"),
    ):
        if index_name == "ix_hr_tax_declarations_submitted_by_id":
            _create_index(index_name, "hr_tax_declarations", [column])

    offer_columns = (
        sa.Column("esign_provider", sa.String(length=60), nullable=True),
        sa.Column(
            "esign_status",
            sa.String(length=20),
            nullable=False,
            server_default="not_requested",
        ),
        sa.Column("esign_sign_url", sa.Text(), nullable=True),
        sa.Column("esign_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("esign_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("esign_declined_reason", sa.Text(), nullable=True),
    )
    for column in offer_columns:
        _add_column("hr_offers", column)
    _create_index("ix_hr_offers_esign_status", "hr_offers", ["esign_status"])

    if _offline() or not _has_table("hr_positions"):
        op.create_table(
            "hr_positions",
            *_base_columns(),
            sa.Column("code", sa.String(length=60), nullable=False),
            sa.Column("title", sa.String(length=160), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("department_id", sa.UUID(), nullable=True),
            sa.Column("reports_to_position_id", sa.UUID(), nullable=True),
            sa.Column("grade", sa.String(length=40), nullable=True),
            sa.Column("job_family", sa.String(length=80), nullable=True),
            sa.Column("employment_category", sa.String(length=60), nullable=True),
            sa.Column("work_location", sa.String(length=160), nullable=True),
            sa.Column("legal_entity", sa.String(length=160), nullable=True),
            sa.Column("min_salary", sa.Numeric(14, 2), nullable=True),
            sa.Column("max_salary", sa.Numeric(14, 2), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            *_base_constraints(),
            sa.ForeignKeyConstraint(["department_id"], ["hr_departments.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["reports_to_position_id"],
                ["hr_positions.id"],
                name="fk_hr_positions_reports_to",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint("tenant_id", "code", name="uq_hr_positions_tenant_code"),
        )
    for index_name, columns in (
        ("ix_hr_positions_code", ["code"]),
        ("ix_hr_positions_department_id", ["department_id"]),
        ("ix_hr_positions_reports_to_position_id", ["reports_to_position_id"]),
        ("ix_hr_positions_grade", ["grade"]),
        ("ix_hr_positions_job_family", ["job_family"]),
    ):
        _create_index(index_name, "hr_positions", columns)

    if _offline() or not _has_table("hr_attendance_import_batches"):
        op.create_table(
            "hr_attendance_import_batches",
            *_base_columns(),
            sa.Column("source", sa.String(length=30), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="queued"),
            sa.Column("start_date", sa.Date(), nullable=True),
            sa.Column("end_date", sa.Date(), nullable=True),
            sa.Column("device_base_url", sa.String(length=500), nullable=True),
            sa.Column("csv_text", sa.Text(), nullable=True),
            sa.Column("rows_received", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("punches_created", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("punches_existing", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("rows_failed", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("summaries_reconciled", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("errors_json", sa.JSON(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            *_base_constraints(),
        )
    for index_name, columns in (
        ("ix_hr_attendance_import_batches_source", ["source"]),
        ("ix_hr_attendance_import_batches_status", ["status"]),
    ):
        _create_index(index_name, "hr_attendance_import_batches", columns)


def downgrade() -> None:
    for table_name in ("hr_attendance_import_batches", "hr_positions"):
        if _offline() or _has_table(table_name):
            op.drop_table(table_name)
    for index_name, table_name in (
        ("ix_hr_offers_esign_status", "hr_offers"),
        ("ix_hr_departments_parent_department_id", "hr_departments"),
    ):
        if _offline() or ( _has_table(table_name) and index_name in _index_names(table_name)):
            op.drop_index(index_name, table_name=table_name)
    for column in (
        "esign_declined_reason",
        "esign_completed_at",
        "esign_requested_at",
        "esign_sign_url",
        "esign_status",
        "esign_provider",
    ):
        if _offline() or ( _has_table("hr_offers") and column in _column_names("hr_offers")):
            op.drop_column("hr_offers", column)
    for column in ("rejection_reason", "verification_json", "submitted_by_id"):
        if _offline() or ( _has_table("hr_tax_declarations") and column in _column_names("hr_tax_declarations")):
            op.drop_column("hr_tax_declarations", column)
    if _offline() or ( _has_table("hr_departments") and "parent_department_id" in _column_names("hr_departments")):
        op.drop_column("hr_departments", "parent_department_id")

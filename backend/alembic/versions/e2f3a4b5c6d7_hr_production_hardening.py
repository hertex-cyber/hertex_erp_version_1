"""HR production hardening: employee status history, active payslip uniqueness and challan journals.

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-12-25 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e2f3a4b5c6d7"
down_revision: str | None = "d1e2f3a4b5c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _offline() -> bool:
    return bool(op.get_context().as_sql)


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return False if _offline() else bool(_inspector().has_table(table_name))


def _column_names(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {str(column["name"]) for column in _inspector().get_columns(table_name)}


def _index_names(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {
        str(index["name"]) for index in _inspector().get_indexes(table_name) if index.get("name")
    }


def _constraint_names(table_name: str, type_: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    inspector = _inspector()
    if type_ == "unique":
        constraints = inspector.get_unique_constraints(table_name)
    elif type_ == "foreignkey":
        constraints = inspector.get_foreign_keys(table_name)
    elif type_ == "check":
        constraints = inspector.get_check_constraints(table_name)
    else:
        constraints = []
    return {
        str(constraint["name"]) for constraint in constraints if constraint.get("name")
    }


def _add_column(table_name: str, column: sa.Column) -> None:
    if _offline() or column.name not in _column_names(table_name):
        op.add_column(table_name, column)


def _create_index(index_name: str, table_name: str, columns, **kw) -> None:
    if _offline() or index_name not in _index_names(table_name):
        op.create_index(index_name, table_name, columns, **kw)


def _drop_index(index_name: str, table_name: str) -> None:
    if _offline() or index_name in _index_names(table_name):
        op.drop_index(index_name, table_name=table_name)


def upgrade() -> None:
    if not _has_table("hr_employee_status_history"):
        op.create_table(
            "hr_employee_status_history",
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("from_status", sa.String(length=30), nullable=True),
            sa.Column("to_status", sa.String(length=30), nullable=False),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("changed_by_id", sa.UUID(), nullable=True),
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
            sa.Column(
                "is_active",
                sa.Boolean(),
                server_default=sa.true(),
                nullable=False,
            ),
            sa.Column("created_by_id", sa.UUID(), nullable=True),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["changed_by_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
    for column in ("tenant_id", "employee_id", "effective_date", "is_active"):
        _create_index(
            op.f(f"ix_hr_employee_status_history_{column}"),
            "hr_employee_status_history",
            [column],
            unique=False,
        )

    _add_column(
        "hr_statutory_challans",
        sa.Column("report_id", sa.UUID(), nullable=True),
    )
    _add_column(
        "hr_statutory_challans",
        sa.Column("journal_entry_id", sa.UUID(), nullable=True),
    )
    if _has_table("hr_statutory_challans"):
        if "report_id" not in _index_names("hr_statutory_challans") and "report_id" in _column_names(
            "hr_statutory_challans"
        ):
            op.create_index(
                "ix_hr_statutory_challans_report_id",
                "hr_statutory_challans",
                ["report_id"],
                unique=False,
            )
        dialect = op.get_bind().dialect.name
        if dialect == "sqlite":
            with op.batch_alter_table("hr_statutory_challans", recreate="always") as batch:
                batch.create_foreign_key(
                    "fk_hr_statutory_challans_report",
                    "hr_compliance_reports",
                    ["report_id"],
                    ["id"],
                    ondelete="RESTRICT",
                )
                batch.create_foreign_key(
                    "fk_hr_statutory_challans_journal_entry",
                    "finance_journal_entries",
                    ["journal_entry_id"],
                    ["id"],
                    ondelete="RESTRICT",
                )
                batch.create_unique_constraint(
                    "uq_hr_statutory_challans_journal_entry", ["journal_entry_id"]
                )
        elif dialect == "postgresql":
            if "fk_hr_statutory_challans_report" not in _constraint_names(
                "hr_statutory_challans", "foreignkey"
            ):
                op.create_foreign_key(
                    "fk_hr_statutory_challans_report",
                    "hr_statutory_challans",
                    "hr_compliance_reports",
                    ["report_id"],
                    ["id"],
                    ondelete="RESTRICT",
                )
            if "fk_hr_statutory_challans_journal_entry" not in _constraint_names(
                "hr_statutory_challans", "foreignkey"
            ):
                op.create_foreign_key(
                    "fk_hr_statutory_challans_journal_entry",
                    "hr_statutory_challans",
                    "finance_journal_entries",
                    ["journal_entry_id"],
                    ["id"],
                    ondelete="RESTRICT",
                )
            if "uq_hr_statutory_challans_journal_entry" not in _constraint_names(
                "hr_statutory_challans", "unique"
            ):
                op.create_unique_constraint(
                    "uq_hr_statutory_challans_journal_entry",
                    "hr_statutory_challans",
                    ["journal_entry_id"],
                )

    if _has_table("hr_offers") and "ck_hr_offers_status" in _constraint_names("hr_offers", "check"):
        dialect = op.get_bind().dialect.name
        offer_status_sql = (
            "status IN ('draft','pending_approval','approved','rejected',"
            "'sent','declined','expired','accepted')"
        )
        if dialect == "sqlite":
            with op.batch_alter_table("hr_offers", recreate="always") as batch:
                batch.drop_constraint("ck_hr_offers_status", type_="check")
                batch.create_check_constraint("ck_hr_offers_status", offer_status_sql)
        else:
            op.drop_constraint("ck_hr_offers_status", "hr_offers", type_="check")
            op.create_check_constraint("ck_hr_offers_status", "hr_offers", offer_status_sql)

    if _has_table("hr_payslips"):
        if "uq_hr_payslips_tenant_run_employee" in _constraint_names("hr_payslips", "unique"):
            dialect = op.get_bind().dialect.name
            if dialect == "sqlite":
                with op.batch_alter_table("hr_payslips", recreate="always") as batch:
                    batch.drop_constraint(
                        "uq_hr_payslips_tenant_run_employee", type_="unique"
                    )
            else:
                op.drop_constraint(
                    "uq_hr_payslips_tenant_run_employee", "hr_payslips", type_="unique"
                )
        _create_index(
            "uq_hr_payslips_tenant_run_employee_active",
            "hr_payslips",
            ["tenant_id", "payroll_run_id", "employee_id"],
            unique=True,
            sqlite_where=sa.text("status != 'void'"),
            postgresql_where=sa.text("status != 'void'"),
        )


def downgrade() -> None:
    if _has_table("hr_offers") and "ck_hr_offers_status" in _constraint_names("hr_offers", "check"):
        dialect = op.get_bind().dialect.name
        offer_status_sql = (
            "status IN ('draft','pending_approval','approved',"
            "'sent','declined','expired','accepted')"
        )
        if dialect == "sqlite":
            with op.batch_alter_table("hr_offers", recreate="always") as batch:
                batch.drop_constraint("ck_hr_offers_status", type_="check")
                batch.create_check_constraint("ck_hr_offers_status", offer_status_sql)
        else:
            op.drop_constraint("ck_hr_offers_status", "hr_offers", type_="check")
            op.create_check_constraint("ck_hr_offers_status", "hr_offers", offer_status_sql)

    if _has_table("hr_payslips"):
        _drop_index("uq_hr_payslips_tenant_run_employee_active", "hr_payslips")
        if "uq_hr_payslips_tenant_run_employee" not in _constraint_names("hr_payslips", "unique"):
            dialect = op.get_bind().dialect.name
            if dialect == "sqlite":
                with op.batch_alter_table("hr_payslips", recreate="always") as batch:
                    batch.create_unique_constraint(
                        "uq_hr_payslips_tenant_run_employee",
                        ["tenant_id", "payroll_run_id", "employee_id"],
                    )
            elif dialect == "postgresql":
                op.create_unique_constraint(
                    "uq_hr_payslips_tenant_run_employee",
                    "hr_payslips",
                    ["tenant_id", "payroll_run_id", "employee_id"],
                )

    if _has_table("hr_statutory_challans"):
        dialect = op.get_bind().dialect.name
        if dialect == "sqlite":
            with op.batch_alter_table("hr_statutory_challans", recreate="always") as batch:
                batch.drop_constraint(
                    "uq_hr_statutory_challans_journal_entry", type_="unique"
                )
                batch.drop_constraint(
                    "fk_hr_statutory_challans_journal_entry", type_="foreignkey"
                )
                batch.drop_constraint("fk_hr_statutory_challans_report", type_="foreignkey")
                batch.drop_column("journal_entry_id")
                batch.drop_column("report_id")
        else:
            if "uq_hr_statutory_challans_journal_entry" in _constraint_names(
                "hr_statutory_challans", "unique"
            ):
                op.drop_constraint(
                    "uq_hr_statutory_challans_journal_entry",
                    "hr_statutory_challans",
                    type_="unique",
                )
            if "fk_hr_statutory_challans_journal_entry" in _constraint_names(
                "hr_statutory_challans", "foreignkey"
            ):
                op.drop_constraint(
                    "fk_hr_statutory_challans_journal_entry",
                    "hr_statutory_challans",
                    type_="foreignkey",
                )
            if "fk_hr_statutory_challans_report" in _constraint_names(
                "hr_statutory_challans", "foreignkey"
            ):
                op.drop_constraint(
                    "fk_hr_statutory_challans_report",
                    "hr_statutory_challans",
                    type_="foreignkey",
                )
            if "report_id" in _column_names("hr_statutory_challans"):
                op.drop_index(
                    op.f("ix_hr_statutory_challans_report_id"),
                    table_name="hr_statutory_challans",
                )
                op.drop_column("hr_statutory_challans", "report_id")
            if "journal_entry_id" in _column_names("hr_statutory_challans"):
                op.drop_column("hr_statutory_challans", "journal_entry_id")
        _drop_index(
            "ix_hr_statutory_challans_report_id", "hr_statutory_challans"
        )

    if _has_table("hr_employee_status_history"):
        for column in ("tenant_id", "employee_id", "effective_date", "is_active"):
            _drop_index(
                op.f(f"ix_hr_employee_status_history_{column}"),
                "hr_employee_status_history",
            )
        op.drop_table("hr_employee_status_history")

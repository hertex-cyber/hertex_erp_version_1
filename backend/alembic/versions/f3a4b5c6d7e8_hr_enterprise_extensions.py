"""HR enterprise extensions: org, lifecycle, shifts, rosters, recruitment and payroll metadata.

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-12-25 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3a4b5c6d7e8"
down_revision: str | None = "e2f3a4b5c6d7"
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
    else:
        constraints = []
    return {str(constraint["name"]) for constraint in constraints if constraint.get("name")}


def _add_column(table_name: str, column: sa.Column) -> None:
    if not _has_table(table_name):
        return
    if _offline() or column.name not in _column_names(table_name):
        op.add_column(table_name, column)


def _create_index(index_name: str, table_name: str, columns, **kw) -> None:
    if not _has_table(table_name):
        return
    if _offline() or index_name not in _index_names(table_name):
        op.create_index(index_name, table_name, columns, **kw)


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
    ]


def _base_fks() -> list:
    return [
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    ]


def _create_table_if_missing(table_name: str, columns: list[sa.Column], constraints: list) -> None:
    if _offline() or not _has_table(table_name):
        op.create_table(table_name, *columns, *constraints)


def upgrade() -> None:
    _add_column("hr_employees", sa.Column("reporting_manager_id", sa.UUID(), nullable=True))
    _add_column("hr_employees", sa.Column("position_code", sa.String(length=60), nullable=True))
    _add_column("hr_employees", sa.Column("grade", sa.String(length=40), nullable=True))
    _add_column("hr_employees", sa.Column("work_location", sa.String(length=160), nullable=True))
    _add_column("hr_employees", sa.Column("legal_entity", sa.String(length=160), nullable=True))
    _add_column("hr_employees", sa.Column("cost_center_code", sa.String(length=60), nullable=True))
    _add_column("hr_employees", sa.Column("probation_end_date", sa.Date(), nullable=True))
    _add_column("hr_employees", sa.Column("emergency_contact_name", sa.String(length=160), nullable=True))
    _add_column("hr_employees", sa.Column("emergency_contact_phone", sa.String(length=30), nullable=True))
    _create_index("ix_hr_employees_reporting_manager_id", "hr_employees", ["reporting_manager_id"])
    _create_index("ix_hr_employees_position_code", "hr_employees", ["position_code"])
    _create_index("ix_hr_employees_grade", "hr_employees", ["grade"])
    _create_index("ix_hr_employees_work_location", "hr_employees", ["work_location"])
    _create_index("ix_hr_employees_legal_entity", "hr_employees", ["legal_entity"])
    _create_index("ix_hr_employees_cost_center_code", "hr_employees", ["cost_center_code"])
    if _has_table("hr_employees"):
        dialect = op.get_bind().dialect.name
        if "reporting_manager_id" in _column_names("hr_employees"):
            if dialect == "sqlite":
                with op.batch_alter_table("hr_employees", recreate="always") as batch:
                    batch.create_foreign_key(
                        "fk_hr_employees_manager",
                        "hr_employees",
                        ["reporting_manager_id"],
                        ["id"],
                        ondelete="SET NULL",
                    )
            elif "fk_hr_employees_manager" not in _constraint_names("hr_employees", "foreignkey"):
                op.create_foreign_key(
                    "fk_hr_employees_manager",
                    "hr_employees",
                    "hr_employees",
                    ["reporting_manager_id"],
                    ["id"],
                    ondelete="SET NULL",
                )

    _add_column("hr_payslips", sa.Column("cost_center_code", sa.String(length=60), nullable=True))
    _create_index("ix_hr_payslips_cost_center_code", "hr_payslips", ["cost_center_code"])
    _add_column("hr_leave_policies", sa.Column("carry_forward_expiry_months", sa.Integer(), nullable=True))
    _add_column(
        "hr_leave_policies",
        sa.Column("pro_rate_joining", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    _add_column("hr_attendance", sa.Column("regularization_reason", sa.Text(), nullable=True))
    _add_column("hr_attendance", sa.Column("regularized_by_id", sa.UUID(), nullable=True))
    _add_column("hr_attendance", sa.Column("regularized_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_candidates", sa.Column("talent_pool", sa.Boolean(), server_default=sa.false(), nullable=False))
    _add_column("hr_candidates", sa.Column("skills_json", sa.JSON(), nullable=True))
    _add_column("hr_candidates", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_job_postings", sa.Column("slug", sa.String(length=180), nullable=True))
    _add_column("hr_job_postings", sa.Column("location", sa.String(length=160), nullable=True))
    _add_column("hr_job_postings", sa.Column("job_type", sa.String(length=40), nullable=True))
    _add_column("hr_job_postings", sa.Column("is_public", sa.Boolean(), server_default=sa.true(), nullable=False))
    _create_index("ix_hr_job_postings_slug", "hr_job_postings", ["slug"])
    _create_index("ix_hr_job_postings_location", "hr_job_postings", ["location"])
    _add_column("hr_applications", sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_applications", sa.Column("sla_due_at", sa.DateTime(timezone=True), nullable=True))
    _create_index("ix_hr_applications_sla_due_at", "hr_applications", ["sla_due_at"])
    _add_column("hr_interviews", sa.Column("timezone", sa.String(length=60), nullable=True))
    _add_column("hr_interviews", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_interviews", sa.Column("reschedule_reason", sa.Text(), nullable=True))
    _add_column("hr_offers", sa.Column("rejection_reason", sa.Text(), nullable=True))
    _add_column("hr_offers", sa.Column("esignature_reference", sa.String(length=160), nullable=True))
    _add_column("hr_offers", sa.Column("document_id", sa.UUID(), nullable=True))

    _create_table_if_missing(
        "hr_employee_movements",
        _base_columns()
        + [
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("movement_type", sa.String(length=40), nullable=False),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.Column("from_department_id", sa.UUID(), nullable=True),
            sa.Column("to_department_id", sa.UUID(), nullable=True),
            sa.Column("from_designation", sa.String(length=150), nullable=True),
            sa.Column("to_designation", sa.String(length=150), nullable=True),
            sa.Column("from_grade", sa.String(length=40), nullable=True),
            sa.Column("to_grade", sa.String(length=40), nullable=True),
            sa.Column("from_manager_id", sa.UUID(), nullable=True),
            sa.Column("to_manager_id", sa.UUID(), nullable=True),
            sa.Column("old_salary", sa.Numeric(14, 2), nullable=True),
            sa.Column("new_salary", sa.Numeric(14, 2), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="applied"),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
        ],
        _base_fks()
        + [
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["from_department_id"], ["hr_departments.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["to_department_id"], ["hr_departments.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["from_manager_id"], ["hr_employees.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["to_manager_id"], ["hr_employees.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for column in ("tenant_id", "employee_id", "movement_type", "effective_date"):
        _create_index(f"ix_hr_employee_movements_{column}", "hr_employee_movements", [column])

    _create_table_if_missing(
        "hr_employee_exit_settlements",
        _base_columns()
        + [
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("date_of_exit", sa.Date(), nullable=False),
            sa.Column("notice_period_days", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("leave_encashment_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
            sa.Column("leave_encashment_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("gratuity_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("notice_recovery", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("other_recoveries", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("other_payments", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("net_settlement", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("clearance_json", sa.JSON(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("payment_reference", sa.String(length=120), nullable=True),
        ],
        _base_fks()
        + [
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for column in ("tenant_id", "employee_id", "status"):
        _create_index(f"ix_hr_employee_exit_settlements_{column}", "hr_employee_exit_settlements", [column])

    _create_table_if_missing(
        "hr_shifts",
        _base_columns()
        + [
            sa.Column("code", sa.String(length=40), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("start_time", sa.Time(), nullable=False),
            sa.Column("end_time", sa.Time(), nullable=False),
            sa.Column("timezone", sa.String(length=60), nullable=False, server_default="Asia/Kolkata"),
            sa.Column("unpaid_break_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("late_grace_minutes", sa.Integer(), nullable=False, server_default="15"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        _base_fks()
        + [
            sa.UniqueConstraint("tenant_id", "code", name="uq_hr_shifts_tenant_code"),
        ],
    )
    _create_index("ix_hr_shifts_code", "hr_shifts", ["code"])

    _create_table_if_missing(
        "hr_holidays",
        _base_columns()
        + [
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("holiday_date", sa.Date(), nullable=False),
            sa.Column("location", sa.String(length=120), nullable=False, server_default="ALL"),
            sa.Column("is_optional", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        ],
        _base_fks()
        + [
            sa.UniqueConstraint(
                "tenant_id", "holiday_date", "location", name="uq_hr_holidays_tenant_date_location"
            ),
        ],
    )
    _create_index("ix_hr_holidays_holiday_date", "hr_holidays", ["holiday_date"])

    _create_table_if_missing(
        "hr_employee_rosters",
        _base_columns()
        + [
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("shift_id", sa.UUID(), nullable=True),
            sa.Column("is_week_off", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_holiday", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("location", sa.String(length=120), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
        ],
        _base_fks()
        + [
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["shift_id"], ["hr_shifts.id"], ondelete="SET NULL"),
            sa.UniqueConstraint(
                "tenant_id", "employee_id", "work_date", name="uq_hr_rosters_tenant_employee_date"
            ),
        ],
    )
    _create_index("ix_hr_employee_rosters_employee_id", "hr_employee_rosters", ["employee_id"])
    _create_index("ix_hr_employee_rosters_work_date", "hr_employee_rosters", ["work_date"])
    _create_index("ix_hr_employee_rosters_shift_id", "hr_employee_rosters", ["shift_id"])

    _create_table_if_missing(
        "hr_comp_off_credits",
        _base_columns()
        + [
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("worked_date", sa.Date(), nullable=False),
            sa.Column("overtime_minutes", sa.Integer(), nullable=False),
            sa.Column("days", sa.Numeric(6, 2), nullable=False),
            sa.Column("expires_on", sa.Date(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="approved"),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
        ],
        _base_fks()
        + [
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    _create_index("ix_hr_comp_off_credits_employee_id", "hr_comp_off_credits", ["employee_id"])
    _create_index("ix_hr_comp_off_credits_worked_date", "hr_comp_off_credits", ["worked_date"])
    _create_index("ix_hr_comp_off_credits_status", "hr_comp_off_credits", ["status"])
    _create_index("ix_hr_comp_off_credits_expires_on", "hr_comp_off_credits", ["expires_on"])


def downgrade() -> None:
    for table in (
        "hr_comp_off_credits",
        "hr_employee_rosters",
        "hr_holidays",
        "hr_shifts",
        "hr_employee_exit_settlements",
        "hr_employee_movements",
    ):
        if _has_table(table):
            op.drop_table(table)
    for table, columns in {
        "hr_offers": ["document_id", "esignature_reference", "rejection_reason"],
        "hr_interviews": ["reschedule_reason", "cancelled_at", "timezone"],
        "hr_applications": ["sla_due_at", "rejected_at"],
        "hr_job_postings": ["is_public", "job_type", "location", "slug"],
        "hr_candidates": ["withdrawn_at", "skills_json", "talent_pool"],
        "hr_attendance": ["regularized_at", "regularized_by_id", "regularization_reason"],
        "hr_leave_policies": ["pro_rate_joining", "carry_forward_expiry_months"],
        "hr_payslips": ["cost_center_code"],
        "hr_employees": [
            "emergency_contact_phone",
            "emergency_contact_name",
            "probation_end_date",
            "cost_center_code",
            "legal_entity",
            "work_location",
            "grade",
            "position_code",
            "reporting_manager_id",
        ],
    }.items():
        if not _has_table(table):
            continue
        existing = _column_names(table)
        for column in columns:
            if column in existing:
                op.drop_column(table, column)

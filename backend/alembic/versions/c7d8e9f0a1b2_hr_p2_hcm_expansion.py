"""HR P2 enterprise HCM expansion.

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
Create Date: 2026-12-26 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: str | None = "b6c7d8e9f0a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _offline() -> bool:
    return bool(op.get_context().as_sql)


def _has_table(table_name: str) -> bool:
    if _offline():
        return False
    return bool(sa.inspect(op.get_bind()).has_table(table_name))


def _index_names(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {
        str(index["name"])
        for index in sa.inspect(op.get_bind()).get_indexes(table_name)
        if index.get("name")
    }


def _create_index(name: str, table_name: str, columns: list[str]) -> None:
    if _offline() or not _has_table(table_name):
        return
    if name not in _index_names(table_name):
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


def _table(
    table_name: str,
    columns: list[sa.Column],
    constraints: list | None = None,
) -> None:
    if not _offline() and _has_table(table_name):
        return
    op.create_table(
        table_name,
        *_base_columns(),
        *columns,
        *_base_constraints(),
        *(constraints or []),
    )


def upgrade() -> None:
    _table(
        "hr_review_cycles",
        [
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("cycle_type", sa.String(length=40), nullable=False, server_default="annual"),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("start_date", sa.Date(), nullable=False),
            sa.Column("end_date", sa.Date(), nullable=False),
            sa.Column("self_review_deadline", sa.Date(), nullable=True),
            sa.Column("manager_review_deadline", sa.Date(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','active','calibration','closed')",
                name="ck_hr_review_cycles_status",
            ),
            sa.UniqueConstraint("tenant_id", "name", name="uq_hr_review_cycles_tenant_name"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_review_cycles_name", ["name"]),
        ("ix_hr_review_cycles_status", ["status"]),
    ):
        _create_index(index_name, "hr_review_cycles", columns)

    _table(
        "hr_goals",
        [
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("review_cycle_id", sa.UUID(), nullable=True),
            sa.Column("parent_goal_id", sa.UUID(), nullable=True),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("goal_type", sa.String(length=30), nullable=False, server_default="goal"),
            sa.Column("category", sa.String(length=80), nullable=True),
            sa.Column("weight", sa.Numeric(5, 2), nullable=True),
            sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("start_date", sa.Date(), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("key_results_json", sa.JSON(), nullable=True),
            sa.Column("aligned_position_code", sa.String(length=60), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','active','completed','cancelled')",
                name="ck_hr_goals_status",
            ),
            sa.CheckConstraint("progress >= 0 AND progress <= 100", name="ck_hr_goals_progress"),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["review_cycle_id"], ["hr_review_cycles.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["parent_goal_id"],
                ["hr_goals.id"],
                name="fk_hr_goals_parent",
                ondelete="SET NULL",
            ),
        ],
    )
    for index_name, columns in (
        ("ix_hr_goals_employee_id", ["employee_id"]),
        ("ix_hr_goals_review_cycle_id", ["review_cycle_id"]),
        ("ix_hr_goals_parent_goal_id", ["parent_goal_id"]),
        ("ix_hr_goals_goal_type", ["goal_type"]),
        ("ix_hr_goals_status", ["status"]),
        ("ix_hr_goals_due_date", ["due_date"]),
    ):
        _create_index(index_name, "hr_goals", columns)

    _table(
        "hr_performance_reviews",
        [
            sa.Column("review_cycle_id", sa.UUID(), nullable=False),
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("reviewer_id", sa.UUID(), nullable=True),
            sa.Column("overall_rating", sa.Numeric(3, 2), nullable=True),
            sa.Column("ratings_json", sa.JSON(), nullable=True),
            sa.Column("self_comments", sa.Text(), nullable=True),
            sa.Column("manager_comments", sa.Text(), nullable=True),
            sa.Column("development_plan", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=30), nullable=False, server_default="draft"),
            sa.Column("self_submitted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("manager_submitted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','self_submitted','manager_submitted','completed')",
                name="ck_hr_performance_reviews_status",
            ),
            sa.UniqueConstraint(
                "tenant_id",
                "review_cycle_id",
                "employee_id",
                name="uq_hr_performance_reviews_cycle_employee",
            ),
            sa.ForeignKeyConstraint(["review_cycle_id"], ["hr_review_cycles.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["reviewer_id"], ["hr_employees.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_performance_reviews_review_cycle_id", ["review_cycle_id"]),
        ("ix_hr_performance_reviews_employee_id", ["employee_id"]),
        ("ix_hr_performance_reviews_reviewer_id", ["reviewer_id"]),
        ("ix_hr_performance_reviews_status", ["status"]),
    ):
        _create_index(index_name, "hr_performance_reviews", columns)

    _table(
        "hr_feedback_entries",
        [
            sa.Column("review_cycle_id", sa.UUID(), nullable=True),
            sa.Column("subject_employee_id", sa.UUID(), nullable=False),
            sa.Column("reviewer_employee_id", sa.UUID(), nullable=True),
            sa.Column("relationship", sa.String(length=40), nullable=False, server_default="peer"),
            sa.Column("rating", sa.Numeric(3, 2), nullable=True),
            sa.Column("comments", sa.Text(), nullable=True),
            sa.Column("is_anonymous", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="requested"),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('requested','submitted','acknowledged')",
                name="ck_hr_feedback_entries_status",
            ),
            sa.ForeignKeyConstraint(["review_cycle_id"], ["hr_review_cycles.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["subject_employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["reviewer_employee_id"], ["hr_employees.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_feedback_entries_review_cycle_id", ["review_cycle_id"]),
        ("ix_hr_feedback_entries_subject_employee_id", ["subject_employee_id"]),
        ("ix_hr_feedback_entries_reviewer_employee_id", ["reviewer_employee_id"]),
        ("ix_hr_feedback_entries_status", ["status"]),
    ):
        _create_index(index_name, "hr_feedback_entries", columns)

    _table(
        "hr_benefit_plans",
        [
            sa.Column("code", sa.String(length=60), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("plan_type", sa.String(length=50), nullable=False, server_default="health_insurance"),
            sa.Column("provider", sa.String(length=160), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("coverage_amount", sa.Numeric(14, 2), nullable=True),
            sa.Column("employer_contribution", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("employee_contribution", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("eligibility_json", sa.JSON(), nullable=True),
            sa.Column("effective_from", sa.Date(), nullable=True),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','active','retired')",
                name="ck_hr_benefit_plans_status",
            ),
            sa.UniqueConstraint("tenant_id", "code", name="uq_hr_benefit_plans_tenant_code"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_benefit_plans_code", ["code"]),
        ("ix_hr_benefit_plans_plan_type", ["plan_type"]),
        ("ix_hr_benefit_plans_status", ["status"]),
    ):
        _create_index(index_name, "hr_benefit_plans", columns)

    _table(
        "hr_benefit_enrollments",
        [
            sa.Column("plan_id", sa.UUID(), nullable=False),
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("coverage_start", sa.Date(), nullable=True),
            sa.Column("coverage_end", sa.Date(), nullable=True),
            sa.Column("dependents_json", sa.JSON(), nullable=True),
            sa.Column("employee_contribution", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("employer_contribution", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("terminated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('pending','active','rejected','terminated')",
                name="ck_hr_benefit_enrollments_status",
            ),
            sa.ForeignKeyConstraint(["plan_id"], ["hr_benefit_plans.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_benefit_enrollments_plan_id", ["plan_id"]),
        ("ix_hr_benefit_enrollments_employee_id", ["employee_id"]),
        ("ix_hr_benefit_enrollments_status", ["status"]),
    ):
        _create_index(index_name, "hr_benefit_enrollments", columns)

    _table(
        "hr_reimbursement_claims",
        [
            sa.Column("number", sa.String(length=50), nullable=True),
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("claim_type", sa.String(length=50), nullable=False, server_default="other"),
            sa.Column("amount", sa.Numeric(14, 2), nullable=False),
            sa.Column("expense_date", sa.Date(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("receipt_document_id", sa.UUID(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("payment_reference", sa.String(length=120), nullable=True),
            sa.Column("rejection_reason", sa.Text(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','submitted','approved','rejected','paid')",
                name="ck_hr_reimbursement_claims_status",
            ),
            sa.UniqueConstraint("tenant_id", "number", name="uq_hr_reimbursement_claims_tenant_number"),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_reimbursement_claims_number", ["number"]),
        ("ix_hr_reimbursement_claims_employee_id", ["employee_id"]),
        ("ix_hr_reimbursement_claims_claim_type", ["claim_type"]),
        ("ix_hr_reimbursement_claims_expense_date", ["expense_date"]),
        ("ix_hr_reimbursement_claims_status", ["status"]),
    ):
        _create_index(index_name, "hr_reimbursement_claims", columns)

    _table(
        "hr_employee_loans",
        [
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("loan_type", sa.String(length=40), nullable=False, server_default="advance"),
            sa.Column("principal", sa.Numeric(14, 2), nullable=False),
            sa.Column("installment_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("installment_amount", sa.Numeric(14, 2), nullable=True),
            sa.Column("repaid_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
            sa.Column("purpose", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="requested"),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("disbursed_at", sa.Date(), nullable=True),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('requested','approved','rejected','active','closed')",
                name="ck_hr_employee_loans_status",
            ),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_employee_loans_employee_id", ["employee_id"]),
        ("ix_hr_employee_loans_loan_type", ["loan_type"]),
        ("ix_hr_employee_loans_status", ["status"]),
    ):
        _create_index(index_name, "hr_employee_loans", columns)

    _table(
        "hr_courses",
        [
            sa.Column("code", sa.String(length=60), nullable=False),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("course_type", sa.String(length=40), nullable=False, server_default="self_paced"),
            sa.Column("category", sa.String(length=80), nullable=True),
            sa.Column("duration_hours", sa.Numeric(6, 2), nullable=True),
            sa.Column("mandatory", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("validity_months", sa.Integer(), nullable=True),
            sa.Column("content_url", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','published','archived')",
                name="ck_hr_courses_status",
            ),
            sa.UniqueConstraint("tenant_id", "code", name="uq_hr_courses_tenant_code"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_courses_code", ["code"]),
        ("ix_hr_courses_course_type", ["course_type"]),
        ("ix_hr_courses_category", ["category"]),
        ("ix_hr_courses_mandatory", ["mandatory"]),
        ("ix_hr_courses_status", ["status"]),
    ):
        _create_index(index_name, "hr_courses", columns)

    _table(
        "hr_course_assignments",
        [
            sa.Column("course_id", sa.UUID(), nullable=False),
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="assigned"),
            sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("score", sa.Numeric(5, 2), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("certificate_reference", sa.String(length=160), nullable=True),
            sa.Column("certified_until", sa.Date(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('assigned','in_progress','completed','cancelled')",
                name="ck_hr_course_assignments_status",
            ),
            sa.CheckConstraint(
                "progress >= 0 AND progress <= 100", name="ck_hr_course_assignments_progress"
            ),
            sa.ForeignKeyConstraint(["course_id"], ["hr_courses.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_course_assignments_course_id", ["course_id"]),
        ("ix_hr_course_assignments_employee_id", ["employee_id"]),
        ("ix_hr_course_assignments_due_date", ["due_date"]),
        ("ix_hr_course_assignments_status", ["status"]),
    ):
        _create_index(index_name, "hr_course_assignments", columns)

    _table(
        "hr_employee_cases",
        [
            sa.Column("number", sa.String(length=50), nullable=True),
            sa.Column("case_type", sa.String(length=40), nullable=False, server_default="grievance"),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("complainant_employee_id", sa.UUID(), nullable=True),
            sa.Column("subject_employee_id", sa.UUID(), nullable=True),
            sa.Column("filed_by_id", sa.UUID(), nullable=True),
            sa.Column("assigned_to_id", sa.UUID(), nullable=True),
            sa.Column("confidentiality", sa.String(length=20), nullable=False, server_default="standard"),
            sa.Column("priority", sa.String(length=20), nullable=False, server_default="normal"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="open"),
            sa.Column("filed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("findings", sa.Text(), nullable=True),
            sa.Column("resolution", sa.Text(), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('open','investigating','resolved','closed')",
                name="ck_hr_employee_cases_status",
            ),
            sa.UniqueConstraint("tenant_id", "number", name="uq_hr_employee_cases_tenant_number"),
            sa.ForeignKeyConstraint(["complainant_employee_id"], ["hr_employees.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["subject_employee_id"], ["hr_employees.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["filed_by_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["assigned_to_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_employee_cases_number", ["number"]),
        ("ix_hr_employee_cases_case_type", ["case_type"]),
        ("ix_hr_employee_cases_complainant_employee_id", ["complainant_employee_id"]),
        ("ix_hr_employee_cases_subject_employee_id", ["subject_employee_id"]),
        ("ix_hr_employee_cases_assigned_to_id", ["assigned_to_id"]),
        ("ix_hr_employee_cases_confidentiality", ["confidentiality"]),
        ("ix_hr_employee_cases_priority", ["priority"]),
        ("ix_hr_employee_cases_status", ["status"]),
    ):
        _create_index(index_name, "hr_employee_cases", columns)

    _table(
        "hr_case_actions",
        [
            sa.Column("case_id", sa.UUID(), nullable=False),
            sa.Column("action_type", sa.String(length=50), nullable=False),
            sa.Column("notes", sa.Text(), nullable=False),
            sa.Column("action_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("actor_id", sa.UUID(), nullable=True),
            sa.Column("document_id", sa.UUID(), nullable=True),
            sa.Column("outcome", sa.Text(), nullable=True),
        ],
        [
            sa.ForeignKeyConstraint(["case_id"], ["hr_employee_cases.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_case_actions_case_id", ["case_id"]),
        ("ix_hr_case_actions_action_type", ["action_type"]),
    ):
        _create_index(index_name, "hr_case_actions", columns)

    _table(
        "hr_headcount_plans",
        [
            sa.Column("title", sa.String(length=180), nullable=False),
            sa.Column("department_id", sa.UUID(), nullable=True),
            sa.Column("position_code", sa.String(length=60), nullable=True),
            sa.Column("financial_year", sa.String(length=12), nullable=False),
            sa.Column("planned_headcount", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("current_headcount", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("budget_amount", sa.Numeric(14, 2), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("owner_id", sa.UUID(), nullable=True),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','approved','active','closed')",
                name="ck_hr_headcount_plans_status",
            ),
            sa.ForeignKeyConstraint(["department_id"], ["hr_departments.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_headcount_plans_department_id", ["department_id"]),
        ("ix_hr_headcount_plans_position_code", ["position_code"]),
        ("ix_hr_headcount_plans_financial_year", ["financial_year"]),
        ("ix_hr_headcount_plans_status", ["status"]),
    ):
        _create_index(index_name, "hr_headcount_plans", columns)

    _table(
        "hr_succession_plans",
        [
            sa.Column("position_id", sa.UUID(), nullable=True),
            sa.Column("position_code", sa.String(length=60), nullable=True),
            sa.Column("incumbent_employee_id", sa.UUID(), nullable=True),
            sa.Column("criticality", sa.String(length=20), nullable=False, server_default="medium"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("approved_by_id", sa.UUID(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','active','closed')",
                name="ck_hr_succession_plans_status",
            ),
            sa.ForeignKeyConstraint(["position_id"], ["hr_positions.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["incumbent_employee_id"], ["hr_employees.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_succession_plans_position_id", ["position_id"]),
        ("ix_hr_succession_plans_position_code", ["position_code"]),
        ("ix_hr_succession_plans_incumbent_employee_id", ["incumbent_employee_id"]),
        ("ix_hr_succession_plans_criticality", ["criticality"]),
        ("ix_hr_succession_plans_status", ["status"]),
    ):
        _create_index(index_name, "hr_succession_plans", columns)

    _table(
        "hr_succession_candidates",
        [
            sa.Column("plan_id", sa.UUID(), nullable=False),
            sa.Column("employee_id", sa.UUID(), nullable=False),
            sa.Column("readiness", sa.String(length=20), nullable=False, server_default="1_year"),
            sa.Column("rating", sa.Numeric(3, 2), nullable=True),
            sa.Column("development_notes", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.UniqueConstraint(
                "tenant_id",
                "plan_id",
                "employee_id",
                name="uq_hr_succession_candidates_plan_employee",
            ),
            sa.ForeignKeyConstraint(["plan_id"], ["hr_succession_plans.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        ],
    )
    for index_name, columns in (
        ("ix_hr_succession_candidates_plan_id", ["plan_id"]),
        ("ix_hr_succession_candidates_employee_id", ["employee_id"]),
        ("ix_hr_succession_candidates_readiness", ["readiness"]),
        ("ix_hr_succession_candidates_status", ["status"]),
    ):
        _create_index(index_name, "hr_succession_candidates", columns)

    _table(
        "hr_compensation_benchmarks",
        [
            sa.Column("job_family", sa.String(length=80), nullable=False),
            sa.Column("grade", sa.String(length=40), nullable=True),
            sa.Column("location", sa.String(length=160), nullable=True),
            sa.Column("source", sa.String(length=160), nullable=True),
            sa.Column("currency", sa.String(length=10), nullable=False, server_default="INR"),
            sa.Column("p25", sa.Numeric(14, 2), nullable=True),
            sa.Column("p50", sa.Numeric(14, 2), nullable=True),
            sa.Column("p75", sa.Numeric(14, 2), nullable=True),
            sa.Column("p90", sa.Numeric(14, 2), nullable=True),
            sa.Column("effective_date", sa.Date(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        ],
        [
            sa.CheckConstraint(
                "status IN ('draft','active','expired')",
                name="ck_hr_compensation_benchmarks_status",
            ),
        ],
    )
    for index_name, columns in (
        ("ix_hr_compensation_benchmarks_job_family", ["job_family"]),
        ("ix_hr_compensation_benchmarks_grade", ["grade"]),
        ("ix_hr_compensation_benchmarks_location", ["location"]),
        ("ix_hr_compensation_benchmarks_effective_date", ["effective_date"]),
        ("ix_hr_compensation_benchmarks_status", ["status"]),
    ):
        _create_index(index_name, "hr_compensation_benchmarks", columns)


def downgrade() -> None:
    for table_name in (
        "hr_compensation_benchmarks",
        "hr_succession_candidates",
        "hr_succession_plans",
        "hr_headcount_plans",
        "hr_case_actions",
        "hr_employee_cases",
        "hr_course_assignments",
        "hr_courses",
        "hr_employee_loans",
        "hr_reimbursement_claims",
        "hr_benefit_enrollments",
        "hr_benefit_plans",
        "hr_feedback_entries",
        "hr_performance_reviews",
        "hr_goals",
        "hr_review_cycles",
    ):
        if _offline() or _has_table(table_name):
            op.drop_table(table_name)

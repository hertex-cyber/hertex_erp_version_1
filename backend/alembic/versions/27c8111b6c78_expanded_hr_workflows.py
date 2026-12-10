"""expanded hr workflows

Revision ID: 27c8111b6c78
Revises: c9a7f0d4e2b1
Create Date: 2026-11-29 12:46:59.200394

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "27c8111b6c78"
down_revision: str | None = "c9a7f0d4e2b1"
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
    if type_ == "foreignkey":
        constraints = inspector.get_foreign_keys(table_name)
    elif type_ == "unique":
        constraints = inspector.get_unique_constraints(table_name)
    elif type_ == "check":
        constraints = inspector.get_check_constraints(table_name)
    elif type_ == "primary":
        primary = inspector.get_pk_constraint(table_name)
        name = primary.get("name") if primary else None
        return {str(name)} if name else set()
    else:
        return set()
    return {str(constraint["name"]) for constraint in constraints if constraint.get("name")}


def _type_key(type_: sa.types.TypeEngine) -> tuple[object, object, object]:
    return (
        type(type_).__name__,
        getattr(type_, "precision", None),
        getattr(type_, "scale", None),
    )


def _create_table(table_name: str, *args, **kw) -> None:
    if _offline() or not _has_table(table_name):
        op.create_table(table_name, *args, **kw)


def _create_index(index_name, table_name: str, columns, **kw) -> None:
    if _offline() or str(index_name) not in _index_names(table_name):
        op.create_index(index_name, table_name, columns, **kw)


def _add_column(table_name: str, column: sa.Column, **kw) -> None:
    if _offline() or column.name not in _column_names(table_name):
        op.add_column(table_name, column, **kw)


def _alter_column(table_name: str, column_name: str, **kw) -> None:
    if _offline():
        op.alter_column(table_name, column_name, **kw)
        return
    if op.get_bind().dialect.name == "sqlite":
        return
    columns = (
        {str(column["name"]): column for column in _inspector().get_columns(table_name)}
        if _has_table(table_name)
        else {}
    )
    column = columns.get(column_name)
    if column is None:
        return
    target_type = kw.get("type_") or kw.get("existing_type")
    if target_type is not None and _type_key(column["type"]) == _type_key(target_type):
        return
    op.alter_column(table_name, column_name, **kw)


def _drop_column(table_name: str, column_name: str, **kw) -> None:
    if _offline() or column_name in _column_names(table_name):
        op.drop_column(table_name, column_name, **kw)


def _foreign_key_exists(
    table_name: str,
    referred_table: str,
    columns,
    referred_columns,
) -> bool:
    if not _has_table(table_name):
        return False
    expected_columns = list(columns)
    expected_referred = list(referred_columns)
    for foreign_key in _inspector().get_foreign_keys(table_name):
        if (
            foreign_key.get("referred_table") == referred_table
            and list(foreign_key.get("constrained_columns") or []) == expected_columns
            and list(foreign_key.get("referred_columns") or []) == expected_referred
        ):
            return True
    return False


def _unique_exists(table_name: str, columns) -> bool:
    if not _has_table(table_name):
        return False
    expected = set(columns)
    return any(
        set(constraint.get("column_names") or []) == expected
        for constraint in _inspector().get_unique_constraints(table_name)
    )


def _create_foreign_key(
    constraint_name,
    table_name: str,
    referred_table: str,
    columns,
    referred_columns,
    **kw,
) -> None:
    if _offline() or (
        constraint_name not in _constraint_names(table_name, "foreignkey")
        and not _foreign_key_exists(table_name, referred_table, columns, referred_columns)
    ):
        op.create_foreign_key(
            constraint_name,
            table_name,
            referred_table,
            columns,
            referred_columns,
            **kw,
        )


def _create_unique_constraint(constraint_name, table_name: str, columns, **kw) -> None:
    if _offline() or (
        constraint_name not in _constraint_names(table_name, "unique")
        and not _unique_exists(table_name, columns)
    ):
        op.create_unique_constraint(constraint_name, table_name, columns, **kw)


def _drop_constraint(constraint_name, table_name: str, type_: str, **kw) -> None:
    if _offline() or constraint_name in _constraint_names(table_name, type_):
        op.drop_constraint(constraint_name, table_name, type_=type_, **kw)


def _drop_index(index_name, table_name: str, **kw) -> None:
    if _offline() or str(index_name) in _index_names(table_name):
        op.drop_index(index_name, table_name=table_name, **kw)


def _drop_table(table_name: str, **kw) -> None:
    if _offline() or _has_table(table_name):
        op.drop_table(table_name, **kw)


def _add_backfilled_column(table_name: str, column: sa.Column, default: str) -> None:
    if not _offline() and column.name in _column_names(table_name):
        return
    column = sa.Column(
        column.name,
        column.type,
        nullable=column.nullable,
        server_default=sa.text(default),
        comment=column.comment,
    )
    op.add_column(table_name, column)
    op.alter_column(table_name, column.name, server_default=None)


def upgrade() -> None:
    _create_table(
        "hr_ai_signals",
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=False),
        sa.Column("signal_type", sa.String(length=60), nullable=False),
        sa.Column("score", sa.Numeric(precision=6, scale=3), nullable=True),
        sa.Column("features_json", sa.JSON(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("model_version", sa.String(length=60), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_status", sa.String(length=20), nullable=False),
        sa.Column("reviewed_by_id", sa.UUID(), nullable=True),
        sa.Column("on_behalf_of_id", sa.UUID(), nullable=True),
        sa.Column("reversal_reference", sa.String(length=120), nullable=True),
        sa.Column("proposed_json", sa.JSON(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("is_active", "review_status", "signal_type", "subject_id", "subject_type", "tenant_id"):
        _create_index(op.f(f"ix_hr_ai_signals_{name}"), "hr_ai_signals", [name], unique=False)

    _create_table(
        "hr_candidates",
        sa.Column("first_name", sa.String(length=120), nullable=False),
        sa.Column("last_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("resume_document_id", sa.UUID(), nullable=True),
        sa.Column("source", sa.String(length=60), nullable=True),
        sa.Column("consent_status", sa.String(length=20), nullable=False),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_text", sa.Text(), nullable=True),
        sa.Column("dpdp_notice_version", sa.String(length=40), nullable=True),
        sa.Column("whatsapp_opt_in", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "email", name="uq_hr_candidates_tenant_email"),
    )
    for name in ("consent_status", "email", "first_name", "is_active", "phone", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_candidates_{name}"), "hr_candidates", [name], unique=False)

    _create_table(
        "hr_leave_policies",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("leave_type", sa.String(length=40), nullable=False),
        sa.Column("applicable_from", sa.Date(), nullable=True),
        sa.Column("locations_json", sa.JSON(), nullable=True),
        sa.Column("employment_types_json", sa.JSON(), nullable=True),
        sa.Column("accrual_method", sa.String(length=40), nullable=False),
        sa.Column("accrual_rate", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("max_days", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("carry_forward_limit", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("encashment_allowed", sa.Boolean(), nullable=False),
        sa.Column("include_holidays", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hr_leave_policies_tenant_code"),
    )
    for name in ("code", "is_active", "leave_type", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_leave_policies_{name}"), "hr_leave_policies", [name], unique=False)

    _create_table(
        "hr_outbox_events",
        sa.Column("event_name", sa.String(length=120), nullable=False),
        sa.Column("aggregate_type", sa.String(length=60), nullable=False),
        sa.Column("aggregate_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=180), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("status IN ('pending','published','failed','dead_letter')", name="ck_hr_outbox_events_status"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "event_name", "idempotency_key", name="uq_hr_outbox_tenant_event_idempotency"),
    )
    _create_index("ix_hr_outbox_dispatch", "hr_outbox_events", ["status", "next_attempt_at"], unique=False)
    for name in ("aggregate_id", "event_name", "is_active", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_outbox_events_{name}"), "hr_outbox_events", [name], unique=False)

    _create_table(
        "hr_salary_components",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("type", sa.String(length=30), nullable=False),
        sa.Column("statutory_flag", sa.String(length=30), nullable=True),
        sa.Column("taxable", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hr_salary_components_tenant_code"),
    )
    for name in ("code", "is_active", "tenant_id", "type"):
        _create_index(op.f(f"ix_hr_salary_components_{name}"), "hr_salary_components", [name], unique=False)

    _create_table(
        "hr_statutory_challans",
        sa.Column("rule_type", sa.String(length=40), nullable=False),
        sa.Column("period", sa.String(length=20), nullable=False),
        sa.Column("number", sa.String(length=60), nullable=True),
        sa.Column("challan_number", sa.String(length=80), nullable=True),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payment_reference", sa.String(length=120), nullable=True),
        sa.Column("document_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("challan_number", "is_active", "number", "period", "rule_type", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_statutory_challans_{name}"), "hr_statutory_challans", [name], unique=False)

    _create_table(
        "hr_statutory_rule_sets",
        sa.Column("code", sa.String(length=60), nullable=False),
        sa.Column("financial_year", sa.String(length=9), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("source_urls_json", sa.JSON(), nullable=True),
        sa.Column("compliance_reviewer", sa.String(length=160), nullable=True),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("status IN ('draft','active','expired','rejected')", name="ck_hr_statutory_rule_sets_status"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", "financial_year", "state_code", name="uq_hr_rule_sets_tenant_code_fy_state"),
    )
    for name in ("code", "effective_from", "financial_year", "is_active", "state_code", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_statutory_rule_sets_{name}"), "hr_statutory_rule_sets", [name], unique=False)

    _create_table(
        "hr_compliance_reports",
        sa.Column("report_type", sa.String(length=50), nullable=False),
        sa.Column("period", sa.String(length=20), nullable=False),
        sa.Column("rule_set_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_document_id", sa.UUID(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_by_id", sa.UUID(), nullable=True),
        sa.Column("acknowledgement_reference", sa.String(length=120), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("status IN ('draft','generated','reviewed','submitted','acknowledged','failed')", name="ck_hr_compliance_reports_status"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["rule_set_id"], ["hr_statutory_rule_sets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["submitted_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("is_active", "period", "report_type", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_compliance_reports_{name}"), "hr_compliance_reports", [name], unique=False)

    _create_table(
        "hr_statutory_rules",
        sa.Column("rule_set_id", sa.UUID(), nullable=False),
        sa.Column("rule_key", sa.String(length=60), nullable=False),
        sa.Column("rule_value_json", sa.JSON(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["rule_set_id"], ["hr_statutory_rule_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("effective_from", "is_active", "rule_key", "rule_set_id", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_statutory_rules_{name}"), "hr_statutory_rules", [name], unique=False)

    _create_table(
        "hr_attendance_punches",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("punch_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("punch_type", sa.String(length=20), nullable=False),
        sa.Column("device_id", sa.String(length=80), nullable=True),
        sa.Column("external_id", sa.String(length=120), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("raw_payload", sa.JSON(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "source", "external_id", name="uq_hr_punches_tenant_source_external"),
    )
    for name in ("device_id", "employee_id", "is_active", "punch_at", "tenant_id", "work_date"):
        _create_index(op.f(f"ix_hr_attendance_punches_{name}"), "hr_attendance_punches", [name], unique=False)
    _create_index("ix_hr_punches_tenant_employee_punch", "hr_attendance_punches", ["tenant_id", "employee_id", "punch_at"], unique=False)

    _create_table(
        "hr_employee_documents",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("document_type", sa.String(length=60), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("verified_by_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("document_id", "document_type", "employee_id", "is_active", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_employee_documents_{name}"), "hr_employee_documents", [name], unique=False)

    _create_table(
        "hr_leave_balances",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("leave_type", sa.String(length=40), nullable=False),
        sa.Column("financial_year", sa.String(length=9), nullable=False),
        sa.Column("opening", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("accrued", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("used", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("pending", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("adjustment", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("available", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "employee_id", "leave_type", "financial_year", name="uq_hr_leave_balances_tenant_scope"),
    )
    for name in ("employee_id", "financial_year", "is_active", "leave_type", "tenant_id"):
        _create_index(op.f(f"ix_hr_leave_balances_{name}"), "hr_leave_balances", [name], unique=False)

    _create_table(
        "hr_leave_ledger",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("leave_type", sa.String(length=40), nullable=False),
        sa.Column("financial_year", sa.String(length=9), nullable=False),
        sa.Column("transaction_type", sa.String(length=30), nullable=False),
        sa.Column("days", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("reference_type", sa.String(length=60), nullable=True),
        sa.Column("reference_id", sa.UUID(), nullable=True),
        sa.Column("balance_after", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("employee_id", "financial_year", "is_active", "leave_type", "reference_id", "tenant_id", "transaction_type"):
        _create_index(op.f(f"ix_hr_leave_ledger_{name}"), "hr_leave_ledger", [name], unique=False)

    _create_table(
        "hr_payroll_adjustments",
        sa.Column("payroll_run_id", sa.UUID(), nullable=False),
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("component_code", sa.String(length=40), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("reference_document_id", sa.UUID(), nullable=True),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["payroll_run_id"], ["hr_payroll_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("component_code", "employee_id", "is_active", "payroll_run_id", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_payroll_adjustments_{name}"), "hr_payroll_adjustments", [name], unique=False)

    _create_table(
        "hr_requisitions",
        sa.Column("number", sa.String(length=50), nullable=True),
        sa.Column("department_id", sa.UUID(), nullable=True),
        sa.Column("role_title", sa.String(length=160), nullable=False),
        sa.Column("headcount", sa.Integer(), nullable=False),
        sa.Column("job_type", sa.String(length=40), nullable=True),
        sa.Column("location", sa.String(length=120), nullable=True),
        sa.Column("budget_min", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("budget_max", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("hiring_manager_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("status IN ('draft','approval_pending','approved','rejected','published','closed','on_hold')", name="ck_hr_requisitions_status"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["department_id"], ["hr_departments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["hiring_manager_id"], ["hr_employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "number", name="uq_hr_requisitions_tenant_number"),
    )
    for name in ("department_id", "is_active", "number", "role_title", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_requisitions_{name}"), "hr_requisitions", [name], unique=False)

    _create_table(
        "hr_salary_structures",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("component_amounts_json", sa.JSON(), nullable=False),
        sa.Column("gross_monthly", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "employee_id", "effective_from", name="uq_hr_salary_structures_tenant_employee_from"),
    )
    for name in ("effective_from", "employee_id", "is_active", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_salary_structures_{name}"), "hr_salary_structures", [name], unique=False)

    _create_table(
        "hr_tax_declarations",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("financial_year", sa.String(length=9), nullable=False),
        sa.Column("regime", sa.String(length=20), nullable=False),
        sa.Column("declaration_json", sa.JSON(), nullable=False),
        sa.Column("proof_document_ids", sa.JSON(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "employee_id", "financial_year", name="uq_hr_tax_declarations_tenant_employee_fy"),
    )
    for name in ("employee_id", "financial_year", "is_active", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_tax_declarations_{name}"), "hr_tax_declarations", [name], unique=False)

    _create_table(
        "hr_attendance_exceptions",
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("attendance_id", sa.UUID(), nullable=True),
        sa.Column("exception_type", sa.String(length=60), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("resolution_status", sa.String(length=20), nullable=False),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("resolved_by_id", sa.UUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["attendance_id"], ["hr_attendance.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resolved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("employee_id", "exception_type", "is_active", "resolution_status", "tenant_id", "work_date"):
        _create_index(op.f(f"ix_hr_attendance_exceptions_{name}"), "hr_attendance_exceptions", [name], unique=False)

    _create_table(
        "hr_job_postings",
        sa.Column("requisition_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("channels_json", sa.JSON(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requisition_id"], ["hr_requisitions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("is_active", "requisition_id", "status", "tenant_id", "title"):
        _create_index(op.f(f"ix_hr_job_postings_{name}"), "hr_job_postings", [name], unique=False)

    _create_table(
        "hr_pipeline_stages",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("stage_order", sa.Integer(), nullable=False),
        sa.Column("requisition_id", sa.UUID(), nullable=True),
        sa.Column("sla_hours", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requisition_id"], ["hr_requisitions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hr_pipeline_stages_tenant_code"),
    )
    for name in ("code", "is_active", "requisition_id", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_pipeline_stages_{name}"), "hr_pipeline_stages", [name], unique=False)

    _create_table(
        "hr_applications",
        sa.Column("candidate_id", sa.UUID(), nullable=False),
        sa.Column("requisition_id", sa.UUID(), nullable=False),
        sa.Column("stage_id", sa.UUID(), nullable=True),
        sa.Column("source", sa.String(length=60), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("rating", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("status IN ('sourced','applied','screening','interview','offer','declined','expired','accepted','rejected')", name="ck_hr_applications_status"),
        sa.ForeignKeyConstraint(["candidate_id"], ["hr_candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requisition_id"], ["hr_requisitions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["stage_id"], ["hr_pipeline_stages.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "candidate_id", "requisition_id", name="uq_hr_applications_tenant_candidate_req"),
    )
    for name in ("candidate_id", "is_active", "requisition_id", "stage_id", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_applications_{name}"), "hr_applications", [name], unique=False)

    _create_table(
        "hr_interviews",
        sa.Column("application_id", sa.UUID(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("interviewer_ids", sa.JSON(), nullable=True),
        sa.Column("mode", sa.String(length=30), nullable=True),
        sa.Column("location_or_link", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("feedback_json", sa.JSON(), nullable=True),
        sa.Column("scorecard_json", sa.JSON(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["application_id"], ["hr_applications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("application_id", "is_active", "scheduled_at", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_interviews_{name}"), "hr_interviews", [name], unique=False)

    _create_table(
        "hr_offers",
        sa.Column("application_id", sa.UUID(), nullable=False),
        sa.Column("number", sa.String(length=50), nullable=True),
        sa.Column("salary_json", sa.JSON(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("declined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_id", sa.UUID(), nullable=True),
        sa.Column("employee_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("status IN ('draft','pending_approval','approved','sent','declined','expired','accepted')", name="ck_hr_offers_status"),
        sa.ForeignKeyConstraint(["application_id"], ["hr_applications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["hr_employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "number", name="uq_hr_offers_tenant_number"),
    )
    for name in ("application_id", "is_active", "number", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_offers_{name}"), "hr_offers", [name], unique=False)

    _create_table(
        "hr_recruitment_activities",
        sa.Column("candidate_id", sa.UUID(), nullable=False),
        sa.Column("application_id", sa.UUID(), nullable=True),
        sa.Column("channel", sa.String(length=30), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("template_code", sa.String(length=80), nullable=True),
        sa.Column("message_id", sa.UUID(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["application_id"], ["hr_applications.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["candidate_id"], ["hr_candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for name in ("application_id", "candidate_id", "channel", "is_active", "message_id", "status", "tenant_id"):
        _create_index(op.f(f"ix_hr_recruitment_activities_{name}"), "hr_recruitment_activities", [name], unique=False)

    for name, type_, default in [
        ("worked_minutes", sa.Integer(), "0"),
        ("overtime_minutes", sa.Integer(), "0"),
        ("late_minutes", sa.Integer(), "0"),
        ("early_exit_minutes", sa.Integer(), "0"),
    ]:
        _add_backfilled_column("hr_attendance", sa.Column(name, type_, nullable=False), default)
    _add_column("hr_attendance", sa.Column("shift_code", sa.String(length=40), nullable=True))
    _add_backfilled_column("hr_attendance", sa.Column("source", sa.String(length=30), nullable=False), "'manual'")
    _add_column("hr_attendance", sa.Column("first_punch_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_attendance", sa.Column("last_punch_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_attendance", sa.Column("exception_flags", sa.JSON(), nullable=True))
    _add_backfilled_column("hr_attendance", sa.Column("version", sa.Integer(), nullable=False), "1")
    _create_index(op.f("ix_hr_attendance_shift_code"), "hr_attendance", ["shift_code"], unique=False)
    _create_unique_constraint("uq_hr_attendance_tenant_employee_date", "hr_attendance", ["tenant_id", "employee_id", "work_date"])

    _add_column("hr_departments", sa.Column("code", sa.String(length=40), nullable=True))
    _add_column("hr_departments", sa.Column("manager_employee_id", sa.UUID(), nullable=True))
    _add_column("hr_departments", sa.Column("cost_center_code", sa.String(length=60), nullable=True))
    _add_column("hr_departments", sa.Column("effective_from", sa.Date(), nullable=True))
    _add_column("hr_departments", sa.Column("effective_to", sa.Date(), nullable=True))
    _add_backfilled_column("hr_departments", sa.Column("version", sa.Integer(), nullable=False), "1")
    for name in ("code", "cost_center_code", "manager_employee_id"):
        _create_index(op.f(f"ix_hr_departments_{name}"), "hr_departments", [name], unique=False)
    _create_unique_constraint("uq_hr_departments_tenant_code", "hr_departments", ["tenant_id", "code"])
    _create_foreign_key("fk_hr_departments_manager", "hr_departments", "hr_employees", ["manager_employee_id"], ["id"], use_alter=True)

    _add_column("hr_employees", sa.Column("middle_name", sa.String(length=120), nullable=True))
    _add_column("hr_employees", sa.Column("user_id", sa.UUID(), nullable=True))
    _add_column("hr_employees", sa.Column("gender", sa.String(length=30), nullable=True))
    _add_column("hr_employees", sa.Column("marital_status", sa.String(length=30), nullable=True))
    _add_column("hr_employees", sa.Column("blood_group", sa.String(length=10), nullable=True))
    _add_column("hr_employees", sa.Column("nationality", sa.String(length=80), nullable=True))
    _add_column("hr_employees", sa.Column("confirmation_date", sa.Date(), nullable=True))
    _add_backfilled_column("hr_employees", sa.Column("notice_period_days", sa.Integer(), nullable=False), "0")
    _add_column("hr_employees", sa.Column("exit_reason", sa.Text(), nullable=True))
    _add_column("hr_employees", sa.Column("exit_type", sa.String(length=40), nullable=True))
    _add_backfilled_column("hr_employees", sa.Column("rehire_eligible", sa.Boolean(), nullable=False), "false")
    _add_backfilled_column("hr_employees", sa.Column("tax_regime", sa.String(length=20), nullable=False), "'not_declared'")
    _add_column("hr_employees", sa.Column("resident_status", sa.String(length=30), nullable=True))
    _add_column("hr_employees", sa.Column("age_band", sa.String(length=20), nullable=True))
    _add_backfilled_column("hr_employees", sa.Column("pf_eligible", sa.Boolean(), nullable=False), "true")
    _add_backfilled_column("hr_employees", sa.Column("esi_eligible", sa.Boolean(), nullable=False), "true")
    _add_column("hr_employees", sa.Column("pf_state", sa.String(length=10), nullable=True))
    _add_column("hr_employees", sa.Column("pt_state", sa.String(length=10), nullable=True))
    _add_column("hr_employees", sa.Column("pt_registration_number", sa.String(length=80), nullable=True))
    _add_column("hr_employees", sa.Column("aadhaar_last4", sa.String(length=4), nullable=True))
    _add_column("hr_employees", sa.Column("bank_account_ciphertext", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("bank_account_nonce", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("bank_account_key_version", sa.Integer(), nullable=True))
    _add_column("hr_employees", sa.Column("pan_number_ciphertext", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("pan_number_nonce", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("pan_number_key_version", sa.Integer(), nullable=True))
    _add_column("hr_employees", sa.Column("uan_number_ciphertext", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("uan_number_nonce", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("uan_number_key_version", sa.Integer(), nullable=True))
    _add_column("hr_employees", sa.Column("pf_number_ciphertext", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("pf_number_nonce", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("pf_number_key_version", sa.Integer(), nullable=True))
    _add_column("hr_employees", sa.Column("esic_number_ciphertext", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("esic_number_nonce", sa.LargeBinary(), nullable=True))
    _add_column("hr_employees", sa.Column("esic_number_key_version", sa.Integer(), nullable=True))
    _add_backfilled_column("hr_employees", sa.Column("version", sa.Integer(), nullable=False), "1")
    for name in ("pf_state", "pt_state", "user_id"):
        _create_index(op.f(f"ix_hr_employees_{name}"), "hr_employees", [name], unique=False)
    _create_unique_constraint("uq_hr_employees_tenant_code", "hr_employees", ["tenant_id", "employee_code"])
    _create_foreign_key("fk_hr_employees_user", "hr_employees", "users", ["user_id"], ["id"], ondelete="SET NULL")
    _drop_column("hr_employees", "bank_account")

    _add_column("hr_leave_requests", sa.Column("policy_id", sa.UUID(), nullable=True))
    _add_backfilled_column("hr_leave_requests", sa.Column("is_half_day", sa.Boolean(), nullable=False), "false")
    _add_column("hr_leave_requests", sa.Column("half_day_part", sa.String(length=10), nullable=True))
    _add_column("hr_leave_requests", sa.Column("attachment_document_id", sa.UUID(), nullable=True))
    _add_column("hr_leave_requests", sa.Column("balance_after", sa.Numeric(precision=6, scale=2), nullable=True))
    _add_column("hr_leave_requests", sa.Column("rejection_reason", sa.Text(), nullable=True))
    _add_column("hr_leave_requests", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    _add_backfilled_column("hr_leave_requests", sa.Column("version", sa.Integer(), nullable=False), "1")
    _alter_column("hr_leave_requests", "days", existing_type=sa.Numeric(precision=6, scale=1), type_=sa.Numeric(precision=6, scale=2), existing_nullable=False)
    _create_index(op.f("ix_hr_leave_requests_policy_id"), "hr_leave_requests", ["policy_id"], unique=False)
    _create_foreign_key("fk_hr_leave_requests_policy", "hr_leave_requests", "hr_leave_policies", ["policy_id"], ["id"], ondelete="SET NULL")

    _add_column("hr_payroll_runs", sa.Column("number", sa.String(length=50), nullable=True))
    _add_column("hr_payroll_runs", sa.Column("rule_set_id", sa.UUID(), nullable=True))
    _add_column("hr_payroll_runs", sa.Column("cut_off_date", sa.Date(), nullable=True))
    _add_backfilled_column("hr_payroll_runs", sa.Column("attendance_applied", sa.Boolean(), nullable=False), "false")
    _add_backfilled_column("hr_payroll_runs", sa.Column("employee_count", sa.Integer(), nullable=False), "0")
    _add_backfilled_column("hr_payroll_runs", sa.Column("total_employer_cost", sa.Numeric(precision=14, scale=2), nullable=False), "0")
    _add_column("hr_payroll_runs", sa.Column("component_totals_json", sa.JSON(), nullable=True))
    _add_column("hr_payroll_runs", sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_payroll_runs", sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_payroll_runs", sa.Column("payment_batch_id", sa.String(length=80), nullable=True))
    _add_backfilled_column("hr_payroll_runs", sa.Column("locked", sa.Boolean(), nullable=False), "false")
    _add_column("hr_payroll_runs", sa.Column("validation_errors_json", sa.JSON(), nullable=True))
    _add_backfilled_column("hr_payroll_runs", sa.Column("version", sa.Integer(), nullable=False), "1")
    for name in ("number", "rule_set_id"):
        _create_index(op.f(f"ix_hr_payroll_runs_{name}"), "hr_payroll_runs", [name], unique=False)
    _create_unique_constraint("uq_hr_payroll_runs_tenant_number", "hr_payroll_runs", ["tenant_id", "number"])
    _create_foreign_key("fk_hr_payroll_runs_rule_set", "hr_payroll_runs", "hr_statutory_rule_sets", ["rule_set_id"], ["id"], ondelete="RESTRICT")

    _add_column("hr_payslips", sa.Column("number", sa.String(length=50), nullable=True))
    _add_column("hr_payslips", sa.Column("rule_snapshot_id", sa.UUID(), nullable=True))
    _add_column("hr_payslips", sa.Column("salary_structure_snapshot_id", sa.UUID(), nullable=True))
    _add_column("hr_payslips", sa.Column("rule_snapshot_json", sa.JSON(), nullable=True))
    _add_backfilled_column("hr_payslips", sa.Column("status", sa.String(length=20), nullable=False), "'generated'")
    _add_backfilled_column("hr_payslips", sa.Column("currency", sa.String(length=3), nullable=False), "'INR'")
    _add_column("hr_payslips", sa.Column("earnings_json", sa.JSON(), nullable=True))
    _add_column("hr_payslips", sa.Column("employee_deductions_json", sa.JSON(), nullable=True))
    _add_column("hr_payslips", sa.Column("employer_contributions_json", sa.JSON(), nullable=True))
    _add_backfilled_column("hr_payslips", sa.Column("total_employee_deductions", sa.Numeric(precision=14, scale=2), nullable=False), "0")
    _add_backfilled_column("hr_payslips", sa.Column("net_payable", sa.Numeric(precision=14, scale=2), nullable=False), "0")
    _add_backfilled_column("hr_payslips", sa.Column("employer_cost", sa.Numeric(precision=14, scale=2), nullable=False), "0")
    _add_column("hr_payslips", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("hr_payslips", sa.Column("payment_reference", sa.String(length=120), nullable=True))
    _add_column("hr_payslips", sa.Column("replaces_payslip_id", sa.UUID(), nullable=True))
    _add_backfilled_column("hr_payslips", sa.Column("version", sa.Integer(), nullable=False), "1")
    for name in ("number", "rule_snapshot_id", "status"):
        _create_index(op.f(f"ix_hr_payslips_{name}"), "hr_payslips", [name], unique=False)
    _create_unique_constraint("uq_hr_payslips_tenant_canonical_number", "hr_payslips", ["tenant_id", "number"])
    _create_unique_constraint("uq_hr_payslips_tenant_run_employee", "hr_payslips", ["tenant_id", "payroll_run_id", "employee_id"])
    _create_foreign_key("fk_hr_payslips_rule_snapshot", "hr_payslips", "hr_statutory_rule_sets", ["rule_snapshot_id"], ["id"], ondelete="RESTRICT")
    _create_foreign_key("fk_hr_payslips_salary_structure_snapshot", "hr_payslips", "hr_salary_structures", ["salary_structure_snapshot_id"], ["id"], ondelete="RESTRICT")
    _create_foreign_key("fk_hr_payslips_replaces", "hr_payslips", "hr_payslips", ["replaces_payslip_id"], ["id"], ondelete="RESTRICT")


def downgrade() -> None:
    _drop_constraint("fk_hr_payslips_replaces", "hr_payslips", type_="foreignkey")
    _drop_constraint("fk_hr_payslips_salary_structure_snapshot", "hr_payslips", type_="foreignkey")
    _drop_constraint("fk_hr_payslips_rule_snapshot", "hr_payslips", type_="foreignkey")
    _drop_constraint("uq_hr_payslips_tenant_run_employee", "hr_payslips", type_="unique")
    _drop_constraint("uq_hr_payslips_tenant_canonical_number", "hr_payslips", type_="unique")
    for name in ("number", "rule_snapshot_id", "status"):
        _drop_index(op.f(f"ix_hr_payslips_{name}"), table_name="hr_payslips")
    for name in (
        "version",
        "replaces_payslip_id",
        "payment_reference",
        "paid_at",
        "employer_cost",
        "net_payable",
        "total_employee_deductions",
        "employer_contributions_json",
        "employee_deductions_json",
        "earnings_json",
        "currency",
        "status",
        "rule_snapshot_json",
        "salary_structure_snapshot_id",
        "rule_snapshot_id",
        "number",
    ):
        _drop_column("hr_payslips", name)

    _drop_constraint("fk_hr_payroll_runs_rule_set", "hr_payroll_runs", type_="foreignkey")
    _drop_constraint("uq_hr_payroll_runs_tenant_number", "hr_payroll_runs", type_="unique")
    for name in ("number", "rule_set_id"):
        _drop_index(op.f(f"ix_hr_payroll_runs_{name}"), table_name="hr_payroll_runs")
    for name in (
        "version",
        "validation_errors_json",
        "locked",
        "payment_batch_id",
        "finalized_at",
        "generated_at",
        "component_totals_json",
        "total_employer_cost",
        "employee_count",
        "attendance_applied",
        "cut_off_date",
        "rule_set_id",
        "number",
    ):
        _drop_column("hr_payroll_runs", name)

    _drop_constraint("fk_hr_leave_requests_policy", "hr_leave_requests", type_="foreignkey")
    _drop_index(op.f("ix_hr_leave_requests_policy_id"), table_name="hr_leave_requests")
    _alter_column("hr_leave_requests", "days", existing_type=sa.Numeric(precision=6, scale=2), type_=sa.Numeric(precision=6, scale=1), existing_nullable=False)
    for name in (
        "version",
        "cancelled_at",
        "rejection_reason",
        "balance_after",
        "attachment_document_id",
        "half_day_part",
        "is_half_day",
        "policy_id",
    ):
        _drop_column("hr_leave_requests", name)

    _add_column("hr_employees", sa.Column("bank_account", sa.VARCHAR(length=80), nullable=True))
    _drop_constraint("fk_hr_employees_user", "hr_employees", type_="foreignkey")
    _drop_constraint("uq_hr_employees_tenant_code", "hr_employees", type_="unique")
    for name in ("pf_state", "pt_state", "user_id"):
        _drop_index(op.f(f"ix_hr_employees_{name}"), table_name="hr_employees")
    for name in (
        "version",
        "esic_number_key_version",
        "esic_number_nonce",
        "esic_number_ciphertext",
        "pf_number_key_version",
        "pf_number_nonce",
        "pf_number_ciphertext",
        "uan_number_key_version",
        "uan_number_nonce",
        "uan_number_ciphertext",
        "pan_number_key_version",
        "pan_number_nonce",
        "pan_number_ciphertext",
        "bank_account_key_version",
        "bank_account_nonce",
        "bank_account_ciphertext",
        "aadhaar_last4",
        "pt_registration_number",
        "pt_state",
        "pf_state",
        "esi_eligible",
        "pf_eligible",
        "age_band",
        "resident_status",
        "tax_regime",
        "rehire_eligible",
        "exit_type",
        "exit_reason",
        "notice_period_days",
        "confirmation_date",
        "nationality",
        "blood_group",
        "marital_status",
        "gender",
        "user_id",
        "middle_name",
    ):
        _drop_column("hr_employees", name)

    _drop_constraint("fk_hr_departments_manager", "hr_departments", type_="foreignkey")
    _drop_constraint("uq_hr_departments_tenant_code", "hr_departments", type_="unique")
    for name in ("code", "cost_center_code", "manager_employee_id"):
        _drop_index(op.f(f"ix_hr_departments_{name}"), table_name="hr_departments")
    for name in ("version", "effective_to", "effective_from", "cost_center_code", "manager_employee_id", "code"):
        _drop_column("hr_departments", name)

    _drop_constraint("uq_hr_attendance_tenant_employee_date", "hr_attendance", type_="unique")
    _drop_index(op.f("ix_hr_attendance_shift_code"), table_name="hr_attendance")
    for name in (
        "version",
        "exception_flags",
        "last_punch_at",
        "first_punch_at",
        "source",
        "shift_code",
        "early_exit_minutes",
        "late_minutes",
        "overtime_minutes",
        "worked_minutes",
    ):
        _drop_column("hr_attendance", name)

    for table in (
        "hr_recruitment_activities",
        "hr_offers",
        "hr_interviews",
        "hr_applications",
        "hr_pipeline_stages",
        "hr_job_postings",
        "hr_attendance_exceptions",
        "hr_tax_declarations",
        "hr_salary_structures",
        "hr_requisitions",
        "hr_payroll_adjustments",
        "hr_leave_ledger",
        "hr_leave_balances",
        "hr_employee_documents",
        "hr_attendance_punches",
        "hr_statutory_rules",
        "hr_compliance_reports",
        "hr_statutory_rule_sets",
        "hr_statutory_challans",
        "hr_salary_components",
        "hr_outbox_events",
        "hr_leave_policies",
        "hr_candidates",
        "hr_ai_signals",
    ):
        _drop_table(table)

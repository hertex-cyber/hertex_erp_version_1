from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import TenantBaseModel

EMPLOYEE_STATUSES = "'draft','active','inactive','on_leave','notice_period','exited'"
ATTENDANCE_STATUSES = (
    "'missing','punched','present','late','half_day','absent','leave','holiday','exception','resolved'"
)
LEAVE_STATUSES = "'draft','pending','approved','rejected','cancelled','consumed'"
PAYROLL_RUN_STATUSES = "'draft','generating','review','processed','paid','closed','failed'"
PAYSLIP_STATUSES = "'generated','reviewed','posted','paid','void'"
RULE_SET_STATUSES = "'draft','active','expired','rejected'"
COMPLIANCE_STATUSES = "'draft','generated','reviewed','submitted','acknowledged','failed'"
REQUISITION_STATUSES = "'draft','approval_pending','approved','rejected','published','closed','on_hold'"
APPLICATION_STATUSES = (
    "'sourced','applied','screening','interview','offer','declined','expired','accepted','rejected'"
)
OFFER_STATUSES = "'draft','pending_approval','approved','rejected','sent','declined','expired','accepted'"
OUTBOX_STATUSES = "'pending','published','failed','dead_letter'"


class Department(TenantBaseModel):
    __tablename__ = "hr_departments"

    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    parent_department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_departments.id", ondelete="SET NULL", use_alter=True, name="fk_hr_departments_parent"),
        nullable=True,
        index=True,
    )
    manager_employee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_employees.id", use_alter=True, name="fk_hr_departments_manager"),
        nullable=True,
        index=True,
    )
    cost_center_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    effective_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hr_departments_tenant_code"),
    )


class Position(TenantBaseModel):
    __tablename__ = "hr_positions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hr_positions_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_departments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reports_to_position_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_positions.id", ondelete="SET NULL", use_alter=True, name="fk_hr_positions_reports_to"),
        nullable=True,
        index=True,
    )
    grade: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    job_family: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    employment_category: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    work_location: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    legal_entity: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    min_salary: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    max_salary: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Employee(TenantBaseModel):
    __tablename__ = "hr_employees"
    __table_args__ = (
        CheckConstraint(f"status IN ({EMPLOYEE_STATUSES})", name="ck_hr_employees_status"),
        UniqueConstraint("tenant_id", "employee_code", name="uq_hr_employees_tenant_code"),
    )

    employee_code: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    first_name: Mapped[str] = mapped_column(String(120), nullable=False)
    last_name: Mapped[str] = mapped_column(String(120), default="")
    middle_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    designation: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_departments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    date_of_joining: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    date_of_birth: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    date_of_exit: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    employment_type: Mapped[str] = mapped_column(String(40), default="full_time")
    gender: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    marital_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    blood_group: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    nationality: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    salary: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active", index=True)
    confirmation_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    notice_period_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    exit_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    exit_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    rehire_eligible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tax_regime: Mapped[str] = mapped_column(String(20), default="not_declared", nullable=False)
    resident_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    age_band: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    pf_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    esi_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    pf_state: Mapped[Optional[str]] = mapped_column(String(10), nullable=True, index=True)
    pt_state: Mapped[Optional[str]] = mapped_column(String(10), nullable=True, index=True)
    pt_registration_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    reporting_manager_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_employees.id", ondelete="SET NULL", use_alter=True, name="fk_hr_employees_manager"),
        nullable=True,
        index=True,
    )
    position_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    grade: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    work_location: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    legal_entity: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    cost_center_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    probation_end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    emergency_contact_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    emergency_contact_phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    aadhaar_last4: Mapped[Optional[str]] = mapped_column(String(4), nullable=True)
    bank_account_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    bank_account_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    bank_account_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    pan_number_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    pan_number_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    pan_number_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    uan_number_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    uan_number_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    uan_number_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    pf_number_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    pf_number_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    pf_number_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    esic_number_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    esic_number_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    esic_number_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    department: Mapped[Optional[Department]] = relationship(
        foreign_keys=[department_id], lazy="selectin"
    )


class EmployeeStatusHistory(TenantBaseModel):
    __tablename__ = "hr_employee_status_history"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class EmployeeMovement(TenantBaseModel):
    __tablename__ = "hr_employee_movements"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    movement_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    from_department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_departments.id", ondelete="SET NULL"), nullable=True
    )
    to_department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_departments.id", ondelete="SET NULL"), nullable=True
    )
    from_designation: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    to_designation: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    from_grade: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    to_grade: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    from_manager_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True
    )
    to_manager_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True
    )
    old_salary: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    new_salary: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="applied", index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class EmployeeExitSettlement(TenantBaseModel):
    __tablename__ = "hr_employee_exit_settlements"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date_of_exit: Mapped[date] = mapped_column(Date, nullable=False)
    notice_period_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    leave_encashment_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    leave_encashment_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    gratuity_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    notice_recovery: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    other_recoveries: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    other_payments: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    net_settlement: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    clearance_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)


class Attendance(TenantBaseModel):
    __tablename__ = "hr_attendance"
    __table_args__ = (
        CheckConstraint(f"status IN ({ATTENDANCE_STATUSES})", name="ck_hr_attendance_status"),
        UniqueConstraint(
            "tenant_id", "employee_id", "work_date", name="uq_hr_attendance_tenant_employee_date"
        ),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    check_in: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    check_out: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    worked_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overtime_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    early_exit_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="present", index=True)
    shift_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    first_punch_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_punch_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    exception_flags: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    regularization_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    regularized_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    regularized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class LeaveRequest(TenantBaseModel):
    __tablename__ = "hr_leave_requests"
    __table_args__ = (
        CheckConstraint(f"status IN ({LEAVE_STATUSES})", name="ck_hr_leave_requests_status"),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_leave_policies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    leave_type: Mapped[str] = mapped_column(String(40), default="casual")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=1)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    is_half_day: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    half_day_part: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    attachment_document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    balance_after: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class StatutoryRuleSet(TenantBaseModel):
    __tablename__ = "hr_statutory_rule_sets"
    __table_args__ = (
        CheckConstraint(f"status IN ({RULE_SET_STATUSES})", name="ck_hr_statutory_rule_sets_status"),
        UniqueConstraint(
            "tenant_id", "code", "financial_year", "state_code", name="uq_hr_rule_sets_tenant_code_fy_state"
        ),
    )

    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    financial_year: Mapped[str] = mapped_column(String(9), nullable=False, index=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    state_code: Mapped[str] = mapped_column(String(10), default="IN", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    source_urls_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    compliance_reviewer: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class PayrollRun(TenantBaseModel):
    __tablename__ = "hr_payroll_runs"
    __table_args__ = (
        CheckConstraint(f"status IN ({PAYROLL_RUN_STATUSES})", name="ck_hr_payroll_runs_status"),
        UniqueConstraint("tenant_id", "period", name="uq_hr_payroll_runs_tenant_period"),
        UniqueConstraint("tenant_id", "number", name="uq_hr_payroll_runs_tenant_number"),
    )

    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    rule_set_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_statutory_rule_sets.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    cut_off_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    attendance_applied: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    employee_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_gross: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    total_deductions: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    total_net: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    total_employer_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    component_totals_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finalized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    journal_entry_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("finance_journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )
    payment_batch_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    validation_errors_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Payslip(TenantBaseModel):
    __tablename__ = "hr_payslips"
    __table_args__ = (
        CheckConstraint(f"status IN ({PAYSLIP_STATUSES})", name="ck_hr_payslips_status"),
        UniqueConstraint("tenant_id", "payslip_number", name="uq_hr_payslips_tenant_number"),
        UniqueConstraint("tenant_id", "number", name="uq_hr_payslips_tenant_canonical_number"),
        Index(
            "uq_hr_payslips_tenant_run_employee_active",
            "tenant_id",
            "payroll_run_id",
            "employee_id",
            unique=True,
            sqlite_where=text("status != 'void'"),
            postgresql_where=text("status != 'void'"),
        ),
    )

    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    payslip_number: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    payroll_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_snapshot_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_statutory_rule_sets.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    salary_structure_snapshot_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_salary_structures.id", ondelete="RESTRICT"), nullable=True
    )
    rule_snapshot_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="generated", index=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    cost_center_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    earnings_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    employee_deductions_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    employer_contributions_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    gross: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    pf: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    esi: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    tds: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    other_deductions: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    total_employee_deductions: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    net_payable: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    employer_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    net: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    replaces_payslip_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_payslips.id", ondelete="RESTRICT"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class SalaryComponent(TenantBaseModel):
    __tablename__ = "hr_salary_components"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hr_salary_components_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    statutory_flag: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    taxable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class SalaryStructure(TenantBaseModel):
    __tablename__ = "hr_salary_structures"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "employee_id", "effective_from", name="uq_hr_salary_structures_tenant_employee_from"
        ),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    component_amounts_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    gross_monthly: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class TaxDeclaration(TenantBaseModel):
    __tablename__ = "hr_tax_declarations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "employee_id", "financial_year", name="uq_hr_tax_declarations_tenant_employee_fy"
        ),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    financial_year: Mapped[str] = mapped_column(String(9), nullable=False, index=True)
    regime: Mapped[str] = mapped_column(String(20), default="not_declared", nullable=False)
    declaration_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    proof_document_ids: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    submitted_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verification_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class EmployeeDocument(TenantBaseModel):
    __tablename__ = "hr_employee_documents"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    document_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    valid_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    valid_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    verified_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class Shift(TenantBaseModel):
    __tablename__ = "hr_shifts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hr_shifts_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    timezone: Mapped[str] = mapped_column(String(60), default="Asia/Kolkata", nullable=False)
    unpaid_break_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    late_grace_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Holiday(TenantBaseModel):
    __tablename__ = "hr_holidays"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "holiday_date", "location", name="uq_hr_holidays_tenant_date_location"
        ),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    location: Mapped[str] = mapped_column(String(120), default="ALL", nullable=False)
    is_optional: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class EmployeeRoster(TenantBaseModel):
    __tablename__ = "hr_employee_rosters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "employee_id", "work_date", name="uq_hr_rosters_tenant_employee_date"),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    shift_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_shifts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_week_off: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_holiday: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    location: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CompOffCredit(TenantBaseModel):
    __tablename__ = "hr_comp_off_credits"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    worked_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    overtime_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    days: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    expires_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="approved", index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class AttendancePunch(TenantBaseModel):
    __tablename__ = "hr_attendance_punches"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source", "external_id", name="uq_hr_punches_tenant_source_external"),
        Index("ix_hr_punches_tenant_employee_punch", "tenant_id", "employee_id", "punch_at"),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    punch_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    punch_type: Mapped[str] = mapped_column(String(20), default="in", nullable=False)
    device_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    external_id: Mapped[str] = mapped_column(String(120), nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    raw_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)


class AttendanceException(TenantBaseModel):
    __tablename__ = "hr_attendance_exceptions"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    attendance_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_attendance.id", ondelete="SET NULL"), nullable=True
    )
    exception_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    resolution_status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AttendanceImportBatch(TenantBaseModel):
    __tablename__ = "hr_attendance_import_batches"

    source: Mapped[str] = mapped_column(String(30), default="essl", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False, index=True)
    start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    device_base_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    csv_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    rows_received: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    punches_created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    punches_existing: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summaries_reconciled: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    errors_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class LeavePolicy(TenantBaseModel):
    __tablename__ = "hr_leave_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hr_leave_policies_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    leave_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    applicable_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    locations_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    employment_types_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    accrual_method: Mapped[str] = mapped_column(String(40), default="monthly", nullable=False)
    accrual_rate: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    max_days: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    carry_forward_limit: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    carry_forward_expiry_months: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    encashment_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    include_holidays: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pro_rate_joining: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class LeaveBalance(TenantBaseModel):
    __tablename__ = "hr_leave_balances"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "employee_id", "leave_type", "financial_year", name="uq_hr_leave_balances_tenant_scope"
        ),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    leave_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    financial_year: Mapped[str] = mapped_column(String(9), nullable=False, index=True)
    opening: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    accrued: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    used: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    pending: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    adjustment: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    available: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class LeaveLedger(TenantBaseModel):
    __tablename__ = "hr_leave_ledger"

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    leave_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    financial_year: Mapped[str] = mapped_column(String(9), nullable=False, index=True)
    transaction_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    days: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    reference_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    reference_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True, index=True)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class StatutoryRule(TenantBaseModel):
    __tablename__ = "hr_statutory_rules"

    rule_set_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_statutory_rule_sets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_key: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    rule_value_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class PayrollAdjustment(TenantBaseModel):
    __tablename__ = "hr_payroll_adjustments"

    payroll_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    component_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reference_document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class StatutoryChallan(TenantBaseModel):
    __tablename__ = "hr_statutory_challans"
    __table_args__ = (
        UniqueConstraint("journal_entry_id", name="uq_hr_statutory_challans_journal_entry"),
    )

    rule_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    period: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    number: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    challan_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    report_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_compliance_reports.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    journal_entry_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("finance_journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class ComplianceReport(TenantBaseModel):
    __tablename__ = "hr_compliance_reports"
    __table_args__ = (
        CheckConstraint(f"status IN ({COMPLIANCE_STATUSES})", name="ck_hr_compliance_reports_status"),
    )

    report_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    period: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    rule_set_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_statutory_rule_sets.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    file_document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledgement_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    payload_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)


class Requisition(TenantBaseModel):
    __tablename__ = "hr_requisitions"
    __table_args__ = (
        CheckConstraint(f"status IN ({REQUISITION_STATUSES})", name="ck_hr_requisitions_status"),
        UniqueConstraint("tenant_id", "number", name="uq_hr_requisitions_tenant_number"),
    )

    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_departments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    role_title: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    headcount: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    job_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    budget_min: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    budget_max: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    hiring_manager_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class JobPosting(TenantBaseModel):
    __tablename__ = "hr_job_postings"

    requisition_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_requisitions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    slug: Mapped[Optional[str]] = mapped_column(String(180), nullable=True, index=True)
    location: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    job_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    channels_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closes_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class Candidate(TenantBaseModel):
    __tablename__ = "hr_candidates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_hr_candidates_tenant_email"),
    )

    first_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    last_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, index=True)
    resume_document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    source: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    consent_status: Mapped[str] = mapped_column(String(20), default="not_captured", nullable=False, index=True)
    consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    dpdp_notice_version: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    whatsapp_opt_in: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    talent_pool: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    skills_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="sourced", index=True)
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class PipelineStage(TenantBaseModel):
    __tablename__ = "hr_pipeline_stages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hr_pipeline_stages_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    stage_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    requisition_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_requisitions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    sla_hours: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)


class Application(TenantBaseModel):
    __tablename__ = "hr_applications"
    __table_args__ = (
        CheckConstraint(f"status IN ({APPLICATION_STATUSES})", name="ck_hr_applications_status"),
        UniqueConstraint(
            "tenant_id", "candidate_id", "requisition_id", name="uq_hr_applications_tenant_candidate_req"
        ),
    )

    candidate_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requisition_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_requisitions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_pipeline_stages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="sourced", index=True)
    rating: Mapped[Optional[Decimal]] = mapped_column(Numeric(3, 2), nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Interview(TenantBaseModel):
    __tablename__ = "hr_interviews"

    application_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    interviewer_ids: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    mode: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    location_or_link: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    timezone: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reschedule_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)
    feedback_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    scorecard_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)


class Offer(TenantBaseModel):
    __tablename__ = "hr_offers"
    __table_args__ = (
        CheckConstraint(f"status IN ({OFFER_STATUSES})", name="ck_hr_offers_status"),
        UniqueConstraint("tenant_id", "number", name="uq_hr_offers_tenant_number"),
    )

    application_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    salary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    effective_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    declined_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    esignature_reference: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    esign_provider: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    esign_status: Mapped[str] = mapped_column(String(20), default="not_requested", nullable=False, index=True)
    esign_sign_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    esign_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    esign_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    esign_declined_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    employee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class RecruitmentActivity(TenantBaseModel):
    __tablename__ = "hr_recruitment_activities"

    candidate_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    application_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    channel: Mapped[str] = mapped_column(String(30), default="email", nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(10), default="outbound", nullable=False)
    template_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    message_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True, index=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class AiSignal(TenantBaseModel):
    __tablename__ = "hr_ai_signals"

    subject_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    subject_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    signal_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    score: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 3), nullable=True)
    features_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    model_version: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    reviewed_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    on_behalf_of_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    reversal_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    proposed_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)


class HrOutboxEvent(TenantBaseModel):
    __tablename__ = "hr_outbox_events"
    __table_args__ = (
        CheckConstraint(f"status IN ({OUTBOX_STATUSES})", name="ck_hr_outbox_events_status"),
        UniqueConstraint(
            "tenant_id", "event_name", "idempotency_key", name="uq_hr_outbox_tenant_event_idempotency"
        ),
        Index("ix_hr_outbox_dispatch", "status", "next_attempt_at"),
    )

    event_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(60), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


GOAL_STATUSES = "'draft','active','completed','cancelled'"
REVIEW_CYCLE_STATUSES = "'draft','active','calibration','closed'"
PERFORMANCE_REVIEW_STATUSES = "'draft','self_submitted','manager_submitted','completed'"
FEEDBACK_STATUSES = "'requested','submitted','acknowledged'"
BENEFIT_PLAN_STATUSES = "'draft','active','retired'"
BENEFIT_ENROLLMENT_STATUSES = "'pending','active','rejected','terminated'"
REIMBURSEMENT_STATUSES = "'draft','submitted','approved','rejected','paid'"
LOAN_STATUSES = "'requested','approved','rejected','active','closed'"
COURSE_STATUSES = "'draft','published','archived'"
COURSE_ASSIGNMENT_STATUSES = "'assigned','in_progress','completed','cancelled'"
CASE_STATUSES = "'open','investigating','resolved','closed'"
HEADCOUNT_PLAN_STATUSES = "'draft','approved','active','closed'"
SUCCESSION_PLAN_STATUSES = "'draft','active','closed'"
BENCHMARK_STATUSES = "'draft','active','expired'"


class ReviewCycle(TenantBaseModel):
    __tablename__ = "hr_review_cycles"
    __table_args__ = (
        CheckConstraint(f"status IN ({REVIEW_CYCLE_STATUSES})", name="ck_hr_review_cycles_status"),
        UniqueConstraint("tenant_id", "name", name="uq_hr_review_cycles_tenant_name"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    cycle_type: Mapped[str] = mapped_column(String(40), default="annual", nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    self_review_deadline: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    manager_review_deadline: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Goal(TenantBaseModel):
    __tablename__ = "hr_goals"
    __table_args__ = (
        CheckConstraint(f"status IN ({GOAL_STATUSES})", name="ck_hr_goals_status"),
        CheckConstraint("progress >= 0 AND progress <= 100", name="ck_hr_goals_progress"),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    review_cycle_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_review_cycles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    parent_goal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_goals.id", ondelete="SET NULL", use_alter=True, name="fk_hr_goals_parent"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    goal_type: Mapped[str] = mapped_column(String(30), default="goal", nullable=False, index=True)
    category: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    weight: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)
    start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    key_results_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    aligned_position_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class PerformanceReview(TenantBaseModel):
    __tablename__ = "hr_performance_reviews"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({PERFORMANCE_REVIEW_STATUSES})", name="ck_hr_performance_reviews_status"
        ),
        UniqueConstraint(
            "tenant_id", "review_cycle_id", "employee_id", name="uq_hr_performance_reviews_cycle_employee"
        ),
    )

    review_cycle_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_review_cycles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    overall_rating: Mapped[Optional[Decimal]] = mapped_column(Numeric(3, 2), nullable=True)
    ratings_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    self_comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    manager_comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    development_plan: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    self_submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    manager_submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class FeedbackEntry(TenantBaseModel):
    __tablename__ = "hr_feedback_entries"
    __table_args__ = (
        CheckConstraint(f"status IN ({FEEDBACK_STATUSES})", name="ck_hr_feedback_entries_status"),
    )

    review_cycle_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_review_cycles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subject_employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_employee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    relationship: Mapped[str] = mapped_column(String(40), default="peer", nullable=False)
    rating: Mapped[Optional[Decimal]] = mapped_column(Numeric(3, 2), nullable=True)
    comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_anonymous: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="requested", nullable=False, index=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class BenefitPlan(TenantBaseModel):
    __tablename__ = "hr_benefit_plans"
    __table_args__ = (
        CheckConstraint(f"status IN ({BENEFIT_PLAN_STATUSES})", name="ck_hr_benefit_plans_status"),
        UniqueConstraint("tenant_id", "code", name="uq_hr_benefit_plans_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(50), default="health_insurance", nullable=False, index=True)
    provider: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    coverage_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    employer_contribution: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    employee_contribution: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    eligibility_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    effective_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class BenefitEnrollment(TenantBaseModel):
    __tablename__ = "hr_benefit_enrollments"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({BENEFIT_ENROLLMENT_STATUSES})", name="ck_hr_benefit_enrollments_status"
        ),
    )

    plan_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_benefit_plans.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    coverage_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    coverage_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    dependents_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    employee_contribution: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    employer_contribution: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    terminated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class ReimbursementClaim(TenantBaseModel):
    __tablename__ = "hr_reimbursement_claims"
    __table_args__ = (
        CheckConstraint(f"status IN ({REIMBURSEMENT_STATUSES})", name="ck_hr_reimbursement_claims_status"),
        UniqueConstraint("tenant_id", "number", name="uq_hr_reimbursement_claims_tenant_number"),
    )

    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    claim_type: Mapped[str] = mapped_column(String(50), default="other", nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    receipt_document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class EmployeeLoan(TenantBaseModel):
    __tablename__ = "hr_employee_loans"
    __table_args__ = (
        CheckConstraint(f"status IN ({LOAN_STATUSES})", name="ck_hr_employee_loans_status"),
    )

    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    loan_type: Mapped[str] = mapped_column(String(40), default="advance", nullable=False, index=True)
    principal: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    installment_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    installment_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    repaid_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    purpose: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="requested", nullable=False, index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    disbursed_at: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Course(TenantBaseModel):
    __tablename__ = "hr_courses"
    __table_args__ = (
        CheckConstraint(f"status IN ({COURSE_STATUSES})", name="ck_hr_courses_status"),
        UniqueConstraint("tenant_id", "code", name="uq_hr_courses_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    course_type: Mapped[str] = mapped_column(String(40), default="self_paced", nullable=False, index=True)
    category: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    duration_hours: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    validity_months: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    content_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CourseAssignment(TenantBaseModel):
    __tablename__ = "hr_course_assignments"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({COURSE_ASSIGNMENT_STATUSES})", name="ck_hr_course_assignments_status"
        ),
        CheckConstraint("progress >= 0 AND progress <= 100", name="ck_hr_course_assignments_progress"),
    )

    course_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assigned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="assigned", nullable=False, index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    score: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    certificate_reference: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    certified_until: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class EmployeeCase(TenantBaseModel):
    __tablename__ = "hr_employee_cases"
    __table_args__ = (
        CheckConstraint(f"status IN ({CASE_STATUSES})", name="ck_hr_employee_cases_status"),
        UniqueConstraint("tenant_id", "number", name="uq_hr_employee_cases_tenant_number"),
    )

    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    case_type: Mapped[str] = mapped_column(String(40), default="grievance", nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    complainant_employee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subject_employee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    filed_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_to_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    confidentiality: Mapped[str] = mapped_column(String(20), default="standard", nullable=False, index=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False, index=True)
    filed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    findings: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CaseAction(TenantBaseModel):
    __tablename__ = "hr_case_actions"

    case_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employee_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    action_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    actor_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    document_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    outcome: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HeadcountPlan(TenantBaseModel):
    __tablename__ = "hr_headcount_plans"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({HEADCOUNT_PLAN_STATUSES})", name="ck_hr_headcount_plans_status"
        ),
    )

    title: Mapped[str] = mapped_column(String(180), nullable=False)
    department_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_departments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    position_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    financial_year: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    planned_headcount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_headcount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    budget_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class SuccessionPlan(TenantBaseModel):
    __tablename__ = "hr_succession_plans"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({SUCCESSION_PLAN_STATUSES})", name="ck_hr_succession_plans_status"
        ),
    )

    position_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_positions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    position_code: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    incumbent_employee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    criticality: Mapped[str] = mapped_column(String(20), default="medium", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class SuccessionCandidate(TenantBaseModel):
    __tablename__ = "hr_succession_candidates"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "plan_id", "employee_id", name="uq_hr_succession_candidates_plan_employee"
        ),
    )

    plan_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_succession_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    readiness: Mapped[str] = mapped_column(String(20), default="1_year", nullable=False, index=True)
    rating: Mapped[Optional[Decimal]] = mapped_column(Numeric(3, 2), nullable=True)
    development_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CompensationBenchmark(TenantBaseModel):
    __tablename__ = "hr_compensation_benchmarks"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({BENCHMARK_STATUSES})", name="ck_hr_compensation_benchmarks_status"
        ),
    )

    job_family: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    grade: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    location: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    source: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="INR", nullable=False)
    p25: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    p50: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    p75: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    p90: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    effective_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

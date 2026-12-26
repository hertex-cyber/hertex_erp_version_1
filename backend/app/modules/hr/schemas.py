import sqlalchemy as sa
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import ConfigDict, Field, create_model, field_validator, model_validator

from app.core.schemas import ORMModel

PROTECTED_WRITE_FIELDS = frozenset(
    {
        "id",
        "tenant_id",
        "created_by_id",
        "created_at",
        "updated_at",
        "version",
        "is_active",
    }
)


class HRRecordBase(ORMModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")


class HRRecordCreate(HRRecordBase):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class HRRecordUpdate(HRRecordBase):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class HRRecordRead(HRRecordBase):
    model_config = ConfigDict(from_attributes=True, extra="allow")
    id: UUID
    number: Optional[str] = None
    status: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _collect_orm_fields(cls, value: Any) -> Any:
        if hasattr(value, "__table__"):
            data: dict[str, Any] = {}
            for column in value.__table__.columns:
                if column.name in ("tenant_id", "created_by_id"):
                    continue
                data[column.name] = getattr(value, column.name, None)
            mapper = getattr(value, "__mapper__", None)
            if mapper is not None:
                for relationship in mapper.relationships:
                    if relationship.key in getattr(value, "__dict__", {}):
                        data[relationship.key] = getattr(value, relationship.key)
            return data
        return value


def _python_type(column: Any) -> Any:
    column_type = column.type
    if isinstance(column_type, sa.JSON):
        return Any
    try:
        return column_type.python_type
    except (AttributeError, NotImplementedError):
        return Any


def strict_model_schema(
    model: type[Any],
    *,
    exclude: tuple[str, ...] = (),
    name: str | None = None,
    partial: bool = True,
) -> type[Any]:
    """Build a strict write schema from model columns, never exposing workflow/audit fields."""
    excluded = set(PROTECTED_WRITE_FIELDS) | set(exclude)
    fields: dict[str, tuple[Any, Any]] = {}
    table = model.__table__  # type: ignore[attr-defined]
    for column in table.columns:
        if column.name in excluded:
            continue
        annotation = _python_type(column)
        auto_default = column.default is not None or column.server_default is not None
        if partial or column.nullable or column.primary_key or auto_default:
            fields[column.name] = (Optional[annotation], None)
        else:
            fields[column.name] = (annotation, ...)
    schema_name = name or f"{model.__name__}Strict{'Update' if partial else 'Create'}"
    return create_model(
        schema_name,
        __config__=ConfigDict(extra="forbid", from_attributes=True),
        **fields,
    )


class DepartmentBase(ORMModel):
    name: str = Field(min_length=1, max_length=150)
    description: Optional[str] = None
    code: Optional[str] = None
    parent_department_id: Optional[UUID] = None
    manager_employee_id: Optional[UUID] = None
    cost_center_code: Optional[str] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None


class DepartmentCreate(DepartmentBase):
    pass


class DepartmentUpdate(ORMModel):
    name: Optional[str] = None
    description: Optional[str] = None
    code: Optional[str] = None
    parent_department_id: Optional[UUID] = None
    manager_employee_id: Optional[UUID] = None
    cost_center_code: Optional[str] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    is_active: Optional[bool] = None


class DepartmentRead(ORMModel):
    id: UUID
    name: str
    description: Optional[str] = None
    code: Optional[str] = None
    parent_department_id: Optional[UUID] = None
    manager_employee_id: Optional[UUID] = None
    is_active: bool
    cost_center_code: Optional[str] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    version: int = 1
    created_at: datetime


class PositionCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=160)
    description: Optional[str] = None
    department_id: Optional[UUID] = None
    reports_to_position_id: Optional[UUID] = None
    grade: Optional[str] = Field(default=None, max_length=40)
    job_family: Optional[str] = Field(default=None, max_length=80)
    employment_category: Optional[str] = Field(default=None, max_length=60)
    work_location: Optional[str] = Field(default=None, max_length=160)
    legal_entity: Optional[str] = Field(default=None, max_length=160)
    min_salary: Optional[Decimal] = Field(default=None, ge=0)
    max_salary: Optional[Decimal] = Field(default=None, ge=0)


class PositionUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=160)
    description: Optional[str] = None
    department_id: Optional[UUID] = None
    reports_to_position_id: Optional[UUID] = None
    grade: Optional[str] = Field(default=None, max_length=40)
    job_family: Optional[str] = Field(default=None, max_length=80)
    employment_category: Optional[str] = Field(default=None, max_length=60)
    work_location: Optional[str] = Field(default=None, max_length=160)
    legal_entity: Optional[str] = Field(default=None, max_length=160)
    min_salary: Optional[Decimal] = Field(default=None, ge=0)
    max_salary: Optional[Decimal] = Field(default=None, ge=0)
    is_active: Optional[bool] = None


class EmployeeAssignmentRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    effective_date: Optional[date] = None
    department_id: Optional[UUID] = None
    position_code: Optional[str] = Field(default=None, max_length=60)
    designation: Optional[str] = Field(default=None, max_length=150)
    grade: Optional[str] = Field(default=None, max_length=40)
    reporting_manager_id: Optional[UUID] = None
    work_location: Optional[str] = Field(default=None, max_length=160)
    legal_entity: Optional[str] = Field(default=None, max_length=160)
    cost_center_code: Optional[str] = Field(default=None, max_length=60)
    reason: Optional[str] = None
    notes: Optional[str] = None
    record_movement: bool = True


class EmployeeBase(ORMModel):
    model_config = ConfigDict(extra="forbid")

    employee_code: str = Field(min_length=1, max_length=50)
    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = ""
    middle_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    designation: Optional[str] = None
    department_id: Optional[UUID] = None
    date_of_joining: Optional[date] = None
    date_of_birth: Optional[date] = None
    date_of_exit: Optional[date] = None
    employment_type: str = "full_time"
    gender: Optional[str] = None
    marital_status: Optional[str] = None
    blood_group: Optional[str] = None
    nationality: Optional[str] = None
    resident_status: Optional[str] = None
    age_band: Optional[str] = None
    salary: Decimal = Decimal("0")
    bank_account: Optional[str] = None
    pan_number: Optional[str] = None
    uan_number: Optional[str] = None
    pf_number: Optional[str] = None
    esic_number: Optional[str] = None
    aadhaar_last4: Optional[str] = None
    address: Optional[str] = None
    status: Literal["draft", "active"] = "draft"
    tax_regime: str = "not_declared"
    pf_eligible: bool = True
    esi_eligible: bool = True
    pf_state: Optional[str] = None
    pt_state: Optional[str] = None
    pt_registration_number: Optional[str] = None
    reporting_manager_id: Optional[UUID] = None
    position_code: Optional[str] = None
    grade: Optional[str] = None
    work_location: Optional[str] = None
    legal_entity: Optional[str] = None
    cost_center_code: Optional[str] = None
    probation_end_date: Optional[date] = None
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None


class EmployeeCreate(EmployeeBase):
    pass


class EmployeeUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    employee_code: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    middle_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    designation: Optional[str] = None
    department_id: Optional[UUID] = None
    date_of_joining: Optional[date] = None
    date_of_birth: Optional[date] = None
    date_of_exit: Optional[date] = None
    employment_type: Optional[str] = None
    gender: Optional[str] = None
    marital_status: Optional[str] = None
    blood_group: Optional[str] = None
    nationality: Optional[str] = None
    resident_status: Optional[str] = None
    age_band: Optional[str] = None
    bank_account: Optional[str] = None
    pan_number: Optional[str] = None
    uan_number: Optional[str] = None
    pf_number: Optional[str] = None
    esic_number: Optional[str] = None
    aadhaar_last4: Optional[str] = None
    address: Optional[str] = None
    tax_regime: Optional[str] = None
    pf_eligible: Optional[bool] = None
    esi_eligible: Optional[bool] = None
    pf_state: Optional[str] = None
    pt_state: Optional[str] = None
    pt_registration_number: Optional[str] = None
    exit_reason: Optional[str] = None
    exit_type: Optional[str] = None
    rehire_eligible: Optional[bool] = None
    notice_period_days: Optional[int] = None
    reporting_manager_id: Optional[UUID] = None
    position_code: Optional[str] = None
    grade: Optional[str] = None
    work_location: Optional[str] = None
    legal_entity: Optional[str] = None
    cost_center_code: Optional[str] = None
    probation_end_date: Optional[date] = None
    confirmation_date: Optional[date] = None
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None


class EmployeeExitRequest(ORMModel):
    date_of_exit: date
    exit_reason: Optional[str] = None
    exit_type: Optional[str] = None
    rehire_eligible: Optional[bool] = None


class EmployeeLifecycleRequest(ORMModel):
    effective_date: Optional[date] = None
    reason: Optional[str] = None
    notes: Optional[str] = None


class EmployeeCompensationRequest(ORMModel):
    effective_from: date
    gross_monthly: Decimal = Field(ge=0)
    component_amounts_json: dict[str, Any] = Field(default_factory=dict)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    reason: Optional[str] = None


class EmployeeStatutoryIdsUpdate(ORMModel):
    bank_account: Optional[str] = None
    pan_number: Optional[str] = None
    aadhaar_last4: Optional[str] = None
    uan_number: Optional[str] = None
    pf_number: Optional[str] = None
    esic_number: Optional[str] = None
    pf_eligible: Optional[bool] = None
    esi_eligible: Optional[bool] = None
    pf_state: Optional[str] = None
    pt_state: Optional[str] = None
    pt_registration_number: Optional[str] = None
    tax_regime: Optional[str] = None


class EmployeeRead(ORMModel):
    id: UUID
    employee_code: str
    first_name: str
    last_name: str
    middle_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    designation: Optional[str] = None
    department_id: Optional[UUID] = None
    date_of_joining: Optional[date] = None
    date_of_birth: Optional[date] = None
    date_of_exit: Optional[date] = None
    employment_type: str
    gender: Optional[str] = None
    marital_status: Optional[str] = None
    blood_group: Optional[str] = None
    nationality: Optional[str] = None
    address: Optional[str] = None
    exit_reason: Optional[str] = None
    exit_type: Optional[str] = None
    pt_registration_number: Optional[str] = None
    salary: Optional[Decimal] = None
    status: str
    is_active: bool
    tax_regime: Optional[str] = None
    resident_status: Optional[str] = None
    age_band: Optional[str] = None
    pf_eligible: Optional[bool] = None
    esi_eligible: Optional[bool] = None
    pf_state: Optional[str] = None
    pt_state: Optional[str] = None
    aadhaar_last4: Optional[str] = None
    bank_account: Optional[str] = None
    pan_number: Optional[str] = None
    uan_number: Optional[str] = None
    pf_number: Optional[str] = None
    esic_number: Optional[str] = None
    reporting_manager_id: Optional[UUID] = None
    position_code: Optional[str] = None
    grade: Optional[str] = None
    work_location: Optional[str] = None
    legal_entity: Optional[str] = None
    cost_center_code: Optional[str] = None
    probation_end_date: Optional[date] = None
    confirmation_date: Optional[date] = None
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    notice_period_days: Optional[int] = None
    rehire_eligible: Optional[bool] = None
    user_id: Optional[UUID] = None
    version: Optional[int] = None
    created_at: datetime
    department: Optional[DepartmentRead] = None


class AttendanceBase(ORMModel):
    employee_id: UUID
    work_date: date
    check_in: Optional[time] = None
    check_out: Optional[time] = None
    worked_minutes: int = 0
    overtime_minutes: int = 0
    late_minutes: int = 0
    early_exit_minutes: int = 0
    status: str = "present"
    shift_code: Optional[str] = None
    source: str = "manual"
    exception_flags: Optional[dict[str, Any]] = None
    notes: Optional[str] = None


class AttendanceCreate(AttendanceBase):
    pass


class AttendanceUpdate(ORMModel):
    check_in: Optional[time] = None
    check_out: Optional[time] = None
    worked_minutes: Optional[int] = None
    overtime_minutes: Optional[int] = None
    late_minutes: Optional[int] = None
    early_exit_minutes: Optional[int] = None
    status: Optional[str] = None
    shift_code: Optional[str] = None
    source: Optional[str] = None
    exception_flags: Optional[dict[str, Any]] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class AttendanceRead(ORMModel):
    id: UUID
    employee_id: UUID
    work_date: date
    check_in: Optional[time] = None
    check_out: Optional[time] = None
    worked_minutes: int
    overtime_minutes: int
    late_minutes: int
    early_exit_minutes: int
    status: str
    shift_code: Optional[str] = None
    source: str
    exception_flags: Optional[dict[str, Any]] = None
    notes: Optional[str] = None
    version: int
    created_at: datetime


class PunchCreate(ORMModel):
    employee_id: UUID
    punch_at: datetime
    punch_type: str = "in"
    device_id: Optional[str] = None
    external_id: str = Field(min_length=1, max_length=120)
    source: str = "manual"
    work_date: Optional[date] = None
    raw_payload: Optional[dict[str, Any]] = None


class EsslImportRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date
    device_base_url: Optional[str] = None
    app_key: Optional[str] = None
    retries: int = Field(default=2, ge=0, le=5)
    timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    reconcile: bool = True
    async_processing: bool = False


class AttendanceCsvImportRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    csv_text: str = Field(min_length=1)
    source: str = Field(default="csv", min_length=1, max_length=30)
    reconcile: bool = True
    async_processing: bool = False


class AttendanceReconcileRequest(ORMModel):
    employee_id: UUID
    start_date: date
    end_date: date
    shift_code: Optional[str] = None
    source: str = "manual"


class AttendanceExceptionResolveRequest(ORMModel):
    resolution_notes: Optional[str] = None
    status: Optional[str] = None


class LeaveBase(ORMModel):
    model_config = ConfigDict(extra="forbid")

    employee_id: UUID
    leave_type: str = "casual"
    start_date: date
    end_date: date
    days: Optional[Decimal] = None
    reason: Optional[str] = None
    status: Literal["draft", "pending"] = "draft"
    policy_id: Optional[UUID] = None
    is_half_day: bool = False
    half_day_part: Optional[Literal["first_half", "second_half"]] = None
    attachment_document_id: Optional[UUID] = None


class LeaveCreate(LeaveBase):
    pass


class LeaveUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    leave_type: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    reason: Optional[str] = None
    policy_id: Optional[UUID] = None
    is_half_day: Optional[bool] = None
    half_day_part: Optional[Literal["first_half", "second_half"]] = None
    attachment_document_id: Optional[UUID] = None


class LeaveRead(ORMModel):
    id: UUID
    employee_id: UUID
    leave_type: str
    start_date: date
    end_date: date
    days: Decimal
    reason: Optional[str] = None
    status: str
    policy_id: Optional[UUID] = None
    is_half_day: bool
    balance_after: Optional[Decimal] = None
    rejection_reason: Optional[str] = None
    approved_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    version: int
    created_at: datetime


class LeaveDecisionRequest(ORMModel):
    reason: Optional[str] = None


class LeaveBalanceAdjustRequest(ORMModel):
    employee_id: UUID
    leave_type: str
    financial_year: str
    days: Decimal
    notes: Optional[str] = None


class EmployeeRehireRequest(ORMModel):
    reason: Optional[str] = None
    effective_date: Optional[date] = None
    designation: Optional[str] = None
    department_id: Optional[UUID] = None


class EmployeeMovementCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    movement_type: Literal["transfer", "promotion", "confirmation", "salary_revision", "rehire"]
    effective_date: date
    to_department_id: Optional[UUID] = None
    to_designation: Optional[str] = None
    to_grade: Optional[str] = None
    to_manager_id: Optional[UUID] = None
    new_salary: Optional[Decimal] = Field(default=None, ge=0)
    reason: Optional[str] = None
    notes: Optional[str] = None
    apply_immediately: bool = True


class EmployeeDocumentCreate(ORMModel):
    document_type: str = Field(min_length=1, max_length=60)
    document_id: UUID
    valid_from: Optional[date] = None
    valid_to: Optional[date] = None


class EmployeeDocumentVerifyRequest(ORMModel):
    status: Literal["verified", "rejected"] = "verified"
    notes: Optional[str] = None


class TaxDeclarationSaveRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    regime: Literal["old", "new", "not_declared"] = "new"
    declaration_json: dict[str, Any] = Field(default_factory=dict)
    proof_document_ids: Optional[dict[str, Any]] = None


class TaxDeclarationVerifyRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    verified_declaration_json: Optional[dict[str, Any]] = None
    proof_status: Optional[dict[str, Any]] = None
    notes: Optional[str] = None


class TaxDeclarationRejectRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)
    proof_status: Optional[dict[str, Any]] = None
    notes: Optional[str] = None


class EmployeeExitSettlementCreate(ORMModel):
    date_of_exit: date
    notice_period_days: Optional[int] = Field(default=None, ge=0)
    leave_encashment_days: Optional[Decimal] = Field(default=None, ge=0)
    other_recoveries: Decimal = Decimal("0")
    other_payments: Decimal = Decimal("0")
    clearance_json: Optional[dict[str, Any]] = None
    notes: Optional[str] = None


class EmployeeExitSettlementActionRequest(ORMModel):
    payment_reference: Optional[str] = None
    notes: Optional[str] = None


class EmployeeProvisionUserRequest(ORMModel):
    role_id: Optional[UUID] = None
    email: Optional[str] = None
    menu_keys: list[str] = []


class ShiftCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    start_time: time
    end_time: time
    timezone: str = "Asia/Kolkata"
    unpaid_break_minutes: int = Field(default=0, ge=0)
    late_grace_minutes: int = Field(default=15, ge=0)
    active: bool = True


class ShiftUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    timezone: Optional[str] = None
    unpaid_break_minutes: Optional[int] = Field(default=None, ge=0)
    late_grace_minutes: Optional[int] = Field(default=None, ge=0)
    active: Optional[bool] = None


class HolidayCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    holiday_date: date
    location: str = "ALL"
    is_optional: bool = False
    active: bool = True


class HolidayUpdate(ORMModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    holiday_date: Optional[date] = None
    location: Optional[str] = None
    is_optional: Optional[bool] = None
    active: Optional[bool] = None


class EssProfileUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    phone: Optional[str] = Field(default=None, max_length=30)
    address: Optional[str] = None
    emergency_contact_name: Optional[str] = Field(default=None, max_length=160)
    emergency_contact_phone: Optional[str] = Field(default=None, max_length=30)
    marital_status: Optional[str] = Field(default=None, max_length=30)
    blood_group: Optional[str] = Field(default=None, max_length=10)
    nationality: Optional[str] = Field(default=None, max_length=80)


class RosterEntryCreate(ORMModel):
    employee_id: UUID
    work_date: date
    shift_id: Optional[UUID] = None
    is_week_off: bool = False
    is_holiday: bool = False
    location: Optional[str] = None
    notes: Optional[str] = None


class CompOffCreditCreate(ORMModel):
    employee_id: UUID
    worked_date: date
    overtime_minutes: int = Field(gt=0)
    expires_on: Optional[date] = None
    notes: Optional[str] = None


class LeaveEncashmentRequest(ORMModel):
    employee_id: UUID
    leave_type: str
    financial_year: str
    days: Decimal = Field(gt=0)
    notes: Optional[str] = None


class LeaveCarryForwardRequest(ORMModel):
    employee_id: UUID
    leave_type: str
    from_financial_year: str
    to_financial_year: str
    days: Optional[Decimal] = Field(default=None, ge=0)
    notes: Optional[str] = None


class AttendanceRegularizeRequest(ORMModel):
    exception_id: UUID
    status: Literal["present", "half_day", "leave", "holiday", "absent", "resolved"] = "present"
    reason: str = Field(min_length=1)
    check_in: Optional[time] = None
    check_out: Optional[time] = None


class PayrollRunBase(ORMModel):
    model_config = ConfigDict(extra="forbid")

    period: str = Field(pattern=r"^\d{4}-\d{2}$")
    rule_set_id: Optional[UUID] = None
    cut_off_date: Optional[date] = None

    @field_validator("period")
    @classmethod
    def validate_period(cls, value: str) -> str:
        year, month = (int(part) for part in value.split("-"))
        if year < 1 or not 1 <= month <= 12:
            raise ValueError("Payroll period must be a valid YYYY-MM month")
        return value


class PayrollRunCreate(PayrollRunBase):
    pass


class PayrollRunUpdate(ORMModel):
    model_config = ConfigDict(extra="ignore")

    rule_set_id: Optional[UUID] = None
    cut_off_date: Optional[date] = None


class PayrollRunRead(ORMModel):
    id: UUID
    number: Optional[str] = None
    period: str
    status: str
    rule_set_id: Optional[UUID] = None
    employee_count: int
    total_gross: Decimal
    total_deductions: Decimal
    total_net: Decimal
    total_employer_cost: Decimal
    component_totals_json: Optional[dict[str, Any]] = None
    validation_errors_json: Optional[dict[str, Any]] = None
    generated_at: Optional[datetime] = None
    finalized_at: Optional[datetime] = None
    processed_at: Optional[datetime] = None
    journal_entry_id: Optional[UUID] = None
    payment_batch_id: Optional[str] = None
    locked: bool
    version: int
    created_at: datetime


class PayslipCreate(ORMModel):
    payroll_run_id: UUID
    employee_id: UUID
    gross: Decimal = Decimal("0")
    pf: Decimal = Decimal("0")
    esi: Decimal = Decimal("0")
    tds: Decimal = Decimal("0")
    other_deductions: Decimal = Decimal("0")
    net: Decimal = Decimal("0")
    notes: Optional[str] = None


class PayslipRead(ORMModel):
    id: UUID
    number: Optional[str] = None
    payslip_number: str
    payroll_run_id: UUID
    employee_id: UUID
    status: str
    currency: str
    gross: Decimal
    pf: Decimal
    esi: Decimal
    tds: Decimal
    other_deductions: Decimal
    total_employee_deductions: Decimal
    net_payable: Decimal
    employer_cost: Decimal
    net: Decimal
    earnings_json: Optional[dict[str, Any]] = None
    employee_deductions_json: Optional[dict[str, Any]] = None
    employer_contributions_json: Optional[dict[str, Any]] = None
    rule_snapshot_json: Optional[dict[str, Any]] = None
    paid_at: Optional[datetime] = None
    payment_reference: Optional[str] = None
    cost_center_code: Optional[str] = None
    replaces_payslip_id: Optional[UUID] = None
    notes: Optional[str] = None
    version: int
    created_at: datetime


class PayslipUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")


class PayslipPayRequest(ORMModel):
    payment_reference: str = Field(min_length=1, max_length=120)
    paid_at: Optional[datetime] = None


class PayslipAdjustRequest(ORMModel):
    component_code: str = Field(min_length=1, max_length=40)
    amount: Decimal
    reason: str = Field(min_length=1)


class PayslipVoidRequest(ORMModel):
    reason: str = Field(min_length=1)


class SalaryStructureCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    effective_from: date
    effective_to: Optional[date] = None
    currency: str = Field(default="INR", min_length=3, max_length=3)
    component_amounts_json: dict[str, Any] = Field(default_factory=dict)
    gross_monthly: Decimal = Field(default=Decimal("0"), ge=0)


class SalaryStructureUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    currency: Optional[str] = None
    component_amounts_json: Optional[dict[str, Any]] = None
    gross_monthly: Optional[Decimal] = None


class ComplianceGenerateRequest(ORMModel):
    report_type: str
    period: str
    rule_set_id: Optional[UUID] = None


class ComplianceSubmitRequest(ORMModel):
    acknowledgement_reference: Optional[str] = None
    external_reference: Optional[str] = None


class RequisitionDecisionRequest(ORMModel):
    reason: Optional[str] = None


class ApplicationStageRequest(ORMModel):
    stage_id: UUID
    rating: Optional[Decimal] = None
    rejection_reason: Optional[str] = None


class InterviewScorecardRequest(ORMModel):
    scorecard_json: dict[str, Any]


class OfferDecisionRequest(ORMModel):
    reason: Optional[str] = None


class OfferAcceptRequest(ORMModel):
    employee_code: Optional[str] = None
    date_of_joining: Optional[date] = None


class OfferEsignRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(default="manual", min_length=1, max_length=60)
    sign_url: Optional[str] = Field(default=None, max_length=1000)
    notify_candidate: bool = True


class OfferEsignCallbackRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    reference: str = Field(min_length=1, max_length=160)
    event: Literal["signed", "declined"]
    signer_name: Optional[str] = Field(default=None, max_length=160)
    reason: Optional[str] = Field(default=None, max_length=500)


class HrNotificationRequest(ORMModel):
    channel: str = "whatsapp"
    to: str
    body: str
    template: Optional[str] = None
    purpose: str = "hr"
    candidate_id: Optional[UUID] = None
    application_id: Optional[UUID] = None


class AiSignalReviewRequest(ORMModel):
    review_status: str
    notes: Optional[str] = None


class PayrollAdjustmentCreate(ORMModel):
    employee_id: UUID
    component_code: str = Field(min_length=1, max_length=40)
    amount: Decimal
    reason: str = Field(min_length=1)


class RequisitionCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    role_title: str = Field(min_length=1, max_length=160)
    department_id: Optional[UUID] = None
    headcount: int = Field(default=1, ge=1)
    job_type: Optional[str] = None
    location: Optional[str] = None
    budget_min: Optional[Decimal] = None
    budget_max: Optional[Decimal] = None
    hiring_manager_id: Optional[UUID] = None
    status: Literal["draft"] = "draft"


class RequisitionUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    role_title: Optional[str] = None
    department_id: Optional[UUID] = None
    headcount: Optional[int] = Field(default=None, ge=1)
    job_type: Optional[str] = None
    location: Optional[str] = None
    budget_min: Optional[Decimal] = None
    budget_max: Optional[Decimal] = None
    hiring_manager_id: Optional[UUID] = None


class CandidateCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = ""
    email: Optional[str] = None
    phone: Optional[str] = None
    resume_document_id: Optional[UUID] = None
    source: Optional[str] = None
    consent_status: Literal["not_captured", "granted", "withdrawn"] = "not_captured"
    consent_at: Optional[datetime] = None
    consent_text: Optional[str] = None
    dpdp_notice_version: Optional[str] = None
    whatsapp_opt_in: bool = False
    talent_pool: bool = False
    skills_json: Optional[dict[str, Any]] = None


class CandidateConsentUpdate(ORMModel):
    consent_status: Literal["granted", "withdrawn"]
    consent_text: Optional[str] = None
    dpdp_notice_version: Optional[str] = None
    whatsapp_opt_in: Optional[bool] = None
    reason: Optional[str] = None


class CandidateTalentPoolRequest(ORMModel):
    talent_pool: bool = True
    skills_json: Optional[dict[str, Any]] = None
    notes: Optional[str] = None


class ApplicationCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    requisition_id: UUID
    stage_id: Optional[UUID] = None
    source: Optional[str] = None
    status: Literal["sourced", "applied", "screening", "interview"] = "sourced"


class InterviewCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    scheduled_at: datetime
    duration_minutes: int = Field(default=30, ge=15, le=480)
    interviewer_ids: Optional[dict[str, Any]] = None
    mode: Optional[str] = None
    location_or_link: Optional[str] = None
    timezone: Optional[str] = None


class InterviewRescheduleRequest(ORMModel):
    scheduled_at: datetime
    duration_minutes: Optional[int] = Field(default=None, ge=15, le=480)
    interviewer_ids: Optional[dict[str, Any]] = None
    mode: Optional[str] = None
    location_or_link: Optional[str] = None
    reason: Optional[str] = None


class InterviewCancelRequest(ORMModel):
    reason: str = Field(min_length=1)


class JobPostingCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    requisition_id: UUID
    title: str = Field(min_length=1, max_length=160)
    description: Optional[str] = None
    channels_json: Optional[dict[str, Any]] = None
    closes_at: Optional[datetime] = None
    slug: Optional[str] = None
    location: Optional[str] = None
    job_type: Optional[str] = None
    is_public: bool = True


class JobPostingPublishRequest(ORMModel):
    channels_json: Optional[dict[str, Any]] = None
    closes_at: Optional[datetime] = None
    slug: Optional[str] = None


class OfferCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    salary_json: dict[str, Any]
    effective_date: Optional[date] = None
    expires_at: Optional[datetime] = None
    esignature_reference: Optional[str] = None
    document_id: Optional[UUID] = None


class PublicApplicationRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = Field(default="", max_length=120)
    email: str = Field(min_length=3, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=30)
    resume_document_id: Optional[UUID] = None
    consent_status: Literal["granted"] = "granted"
    consent_text: Optional[str] = None
    dpdp_notice_version: Optional[str] = None
    whatsapp_opt_in: bool = False


class InterviewConflictQuery(ORMModel):
    scheduled_at: datetime
    duration_minutes: int = Field(default=30, ge=15, le=480)
    interviewer_ids: Optional[dict[str, Any]] = None


class StatutoryRuleSetCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=60)
    financial_year: str = Field(pattern=r"^\d{4}-\d{2}$")
    effective_from: date
    effective_to: Optional[date] = None
    state_code: str = "IN"
    source_urls_json: Optional[dict[str, Any]] = None
    compliance_reviewer: Optional[str] = None


class StatutoryRuleSetUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    effective_to: Optional[date] = None
    source_urls_json: Optional[dict[str, Any]] = None
    compliance_reviewer: Optional[str] = None


class StatutoryRuleCreate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    rule_set_id: UUID
    rule_key: str = Field(min_length=1, max_length=60)
    rule_value_json: dict[str, Any]
    effective_from: date
    effective_to: Optional[date] = None
    priority: int = 100
    notes: Optional[str] = None


class StatutoryRuleUpdate(ORMModel):
    model_config = ConfigDict(extra="forbid")

    rule_value_json: Optional[dict[str, Any]] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    priority: Optional[int] = None
    notes: Optional[str] = None


class StatutoryChallanCreate(ORMModel):
    rule_type: str
    period: str
    amount: Optional[Decimal] = None
    report_id: Optional[UUID] = None


class ComplianceAcknowledgeRequest(ORMModel):
    acknowledgement_reference: str = Field(min_length=1, max_length=120)


class OutboxDispatchRequest(ORMModel):
    limit: int = Field(default=50, ge=1, le=200)


# ---------------------------------------------------------------------------
# P2 enterprise HCM expansion
# ---------------------------------------------------------------------------


class ReviewCycleDecisionRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["activate", "calibrate", "close"]
    notes: Optional[str] = None


class ReviewCycleLaunchRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    employee_ids: Optional[list[UUID]] = None
    reviewer_id: Optional[UUID] = None


class GoalCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    employee_id: UUID
    review_cycle_id: Optional[UUID] = None
    parent_goal_id: Optional[UUID] = None
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    goal_type: Literal["goal", "okr", "kra", "development"] = "goal"
    category: Optional[str] = Field(default=None, max_length=80)
    weight: Optional[Decimal] = Field(default=None, ge=0, le=100)
    start_date: Optional[date] = None
    due_date: Optional[date] = None
    key_results_json: Optional[dict[str, Any]] = None
    aligned_position_code: Optional[str] = Field(default=None, max_length=60)


class GoalUpdateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    category: Optional[str] = Field(default=None, max_length=80)
    weight: Optional[Decimal] = Field(default=None, ge=0, le=100)
    start_date: Optional[date] = None
    due_date: Optional[date] = None
    key_results_json: Optional[dict[str, Any]] = None
    aligned_position_code: Optional[str] = Field(default=None, max_length=60)


class GoalProgressRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    progress: int = Field(ge=0, le=100)
    note: Optional[str] = None


class PerformanceReviewCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    review_cycle_id: UUID
    employee_id: UUID
    reviewer_id: Optional[UUID] = None


class PerformanceSelfReviewRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    self_comments: Optional[str] = None
    ratings_json: Optional[dict[str, Any]] = None
    overall_rating: Optional[Decimal] = Field(default=None, ge=0, le=5)


class PerformanceManagerReviewRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    reviewer_id: Optional[UUID] = None
    manager_comments: Optional[str] = None
    ratings_json: Optional[dict[str, Any]] = None
    overall_rating: Optional[Decimal] = Field(default=None, ge=0, le=5)
    development_plan: Optional[str] = None


class FeedbackCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    subject_employee_id: UUID
    review_cycle_id: Optional[UUID] = None
    reviewer_employee_id: Optional[UUID] = None
    relationship: Literal["self", "manager", "peer", "direct_report", "customer"] = "peer"
    is_anonymous: bool = False


class FeedbackSubmitRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    rating: Optional[Decimal] = Field(default=None, ge=0, le=5)
    comments: str = Field(min_length=1)


class BenefitEnrollmentCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: UUID
    employee_id: UUID
    coverage_start: Optional[date] = None
    coverage_end: Optional[date] = None
    dependents_json: Optional[dict[str, Any]] = None
    notes: Optional[str] = None


class BenefitEnrollmentDecisionRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "terminate"]
    notes: Optional[str] = None


class ReimbursementClaimCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    employee_id: Optional[UUID] = None
    claim_type: str = Field(min_length=1, max_length=50)
    amount: Decimal = Field(gt=0)
    expense_date: date
    description: Optional[str] = None
    receipt_document_id: Optional[UUID] = None
    submit: bool = False


class ReimbursementDecisionRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject"]
    reason: Optional[str] = None


class ReimbursementPayRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    payment_reference: str = Field(min_length=1, max_length=120)


class EmployeeLoanCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    employee_id: UUID
    loan_type: Literal["loan", "advance", "salary_advance"] = "advance"
    principal: Decimal = Field(gt=0)
    installment_count: int = Field(default=1, ge=1, le=120)
    purpose: Optional[str] = None


class EmployeeLoanDecisionRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "disburse", "close"]
    notes: Optional[str] = None


class EmployeeLoanRepaymentRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    amount: Decimal = Field(gt=0)
    payment_reference: Optional[str] = Field(default=None, max_length=120)


class CourseAssignmentCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    course_id: UUID
    employee_ids: list[UUID] = Field(min_length=1)
    due_date: Optional[date] = None
    notes: Optional[str] = None


class CourseProgressRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    progress: int = Field(ge=0, le=100)
    score: Optional[Decimal] = Field(default=None, ge=0, le=100)
    certificate_reference: Optional[str] = Field(default=None, max_length=160)
    certified_until: Optional[date] = None
    notes: Optional[str] = None
    complete: bool = False


class EmployeeCaseCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    case_type: Literal["grievance", "posh", "disciplinary", "investigation"] = "grievance"
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    complainant_employee_id: Optional[UUID] = None
    subject_employee_id: Optional[UUID] = None
    assigned_to_id: Optional[UUID] = None
    confidentiality: Literal["standard", "confidential", "restricted"] = "standard"
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    due_date: Optional[date] = None


class CaseActionCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action_type: str = Field(min_length=1, max_length=50)
    notes: str = Field(min_length=1)
    action_date: Optional[datetime] = None
    document_id: Optional[UUID] = None
    outcome: Optional[str] = None


class CaseCloseRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["resolved", "closed"]
    findings: Optional[str] = None
    resolution: Optional[str] = None


class CaseAssignRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    assigned_to_id: Optional[UUID] = None
    priority: Optional[Literal["low", "normal", "high", "critical"]] = None


class HeadcountPlanCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    department_id: Optional[UUID] = None
    position_code: Optional[str] = Field(default=None, max_length=60)
    financial_year: str = Field(min_length=4, max_length=12)
    planned_headcount: int = Field(default=0, ge=0)
    current_headcount: int = Field(default=0, ge=0)
    budget_amount: Optional[Decimal] = Field(default=None, ge=0)
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None


class HeadcountPlanUpdateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    title: Optional[str] = Field(default=None, min_length=1, max_length=180)
    department_id: Optional[UUID] = None
    position_code: Optional[str] = Field(default=None, max_length=60)
    financial_year: Optional[str] = Field(default=None, min_length=4, max_length=12)
    planned_headcount: Optional[int] = Field(default=None, ge=0)
    current_headcount: Optional[int] = Field(default=None, ge=0)
    budget_amount: Optional[Decimal] = Field(default=None, ge=0)
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None


class HeadcountPlanDecisionRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "activate", "close"]
    notes: Optional[str] = None


class SuccessionPlanCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    position_id: Optional[UUID] = None
    position_code: Optional[str] = Field(default=None, max_length=60)
    incumbent_employee_id: Optional[UUID] = None
    criticality: Literal["low", "medium", "high", "critical"] = "medium"
    notes: Optional[str] = None


class SuccessionPlanDecisionRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["activate", "close"]
    notes: Optional[str] = None


class SuccessionCandidateCreateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    employee_id: UUID
    readiness: Literal["ready_now", "1_year", "2_years"] = "1_year"
    rating: Optional[Decimal] = Field(default=None, ge=0, le=5)
    development_notes: Optional[str] = None


class SuccessionCandidateUpdateRequest(ORMModel):
    model_config = ConfigDict(extra="forbid")
    readiness: Optional[Literal["ready_now", "1_year", "2_years"]] = None
    rating: Optional[Decimal] = Field(default=None, ge=0, le=5)
    development_notes: Optional[str] = None
    status: Optional[Literal["active", "withdrawn"]] = None

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator

from app.core.schemas import ORMModel


class HRRecordBase(ORMModel):
    model_config = ConfigDict(from_attributes=True, extra="allow")


class HRRecordCreate(HRRecordBase):
    pass


class HRRecordUpdate(HRRecordBase):
    pass


class HRRecordRead(HRRecordBase):
    id: UUID
    number: Optional[str] = None
    status: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class DepartmentBase(ORMModel):
    name: str = Field(min_length=1, max_length=150)
    description: Optional[str] = None
    code: Optional[str] = None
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
    is_active: bool
    created_at: datetime


class EmployeeBase(ORMModel):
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
    salary: Decimal = Decimal("0")
    bank_account: Optional[str] = None
    pan_number: Optional[str] = None
    uan_number: Optional[str] = None
    pf_number: Optional[str] = None
    esic_number: Optional[str] = None
    aadhaar_last4: Optional[str] = None
    address: Optional[str] = None
    status: str = "active"
    tax_regime: str = "not_declared"
    pf_eligible: bool = True
    esi_eligible: bool = True
    pf_state: Optional[str] = None
    pt_state: Optional[str] = None
    pt_registration_number: Optional[str] = None


class EmployeeCreate(EmployeeBase):
    pass


class EmployeeUpdate(ORMModel):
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
    salary: Optional[Decimal] = None
    bank_account: Optional[str] = None
    pan_number: Optional[str] = None
    uan_number: Optional[str] = None
    pf_number: Optional[str] = None
    esic_number: Optional[str] = None
    aadhaar_last4: Optional[str] = None
    address: Optional[str] = None
    status: Optional[str] = None
    is_active: Optional[bool] = None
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


class EmployeeExitRequest(ORMModel):
    date_of_exit: date
    exit_reason: Optional[str] = None
    exit_type: Optional[str] = None
    rehire_eligible: Optional[bool] = None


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
    email: Optional[str] = None
    phone: Optional[str] = None
    designation: Optional[str] = None
    department_id: Optional[UUID] = None
    date_of_joining: Optional[date] = None
    date_of_exit: Optional[date] = None
    employment_type: str
    salary: Optional[Decimal] = None
    status: str
    is_active: bool
    tax_regime: Optional[str] = None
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
    start_date: date
    end_date: date
    device_base_url: Optional[str] = None
    app_key: Optional[str] = None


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
    employee_id: UUID
    leave_type: str = "casual"
    start_date: date
    end_date: date
    days: Decimal = Decimal("1")
    reason: Optional[str] = None
    status: str = "draft"
    policy_id: Optional[UUID] = None
    is_half_day: bool = False
    half_day_part: Optional[str] = None
    attachment_document_id: Optional[UUID] = None


class LeaveCreate(LeaveBase):
    pass


class LeaveUpdate(ORMModel):
    leave_type: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    days: Optional[Decimal] = None
    reason: Optional[str] = None
    status: Optional[str] = None
    policy_id: Optional[UUID] = None
    is_half_day: Optional[bool] = None
    half_day_part: Optional[str] = None
    attachment_document_id: Optional[UUID] = None
    is_active: Optional[bool] = None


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


class PayrollRunBase(ORMModel):
    period: str = Field(pattern=r"^\d{4}-\d{2}$")
    rule_set_id: Optional[UUID] = None
    cut_off_date: Optional[date] = None
    attendance_applied: bool = False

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
    rule_set_id: Optional[UUID] = None
    cut_off_date: Optional[date] = None
    attendance_applied: Optional[bool] = None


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
    replaces_payslip_id: Optional[UUID] = None
    notes: Optional[str] = None
    version: int
    created_at: datetime


class PayslipUpdate(ORMModel):
    other_deductions: Optional[Decimal] = None
    notes: Optional[str] = None


class PayslipPayRequest(ORMModel):
    payment_reference: str = Field(min_length=1, max_length=120)
    paid_at: Optional[datetime] = None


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


class OfferCreateRequest(ORMModel):
    salary_json: dict[str, Any]
    effective_date: Optional[date] = None


class PayrollAdjustmentCreate(ORMModel):
    employee_id: UUID
    component_code: str = Field(min_length=1, max_length=40)
    amount: Decimal
    reason: str = Field(min_length=1)


class StatutoryChallanCreate(ORMModel):
    rule_type: str
    period: str
    amount: Decimal


class ComplianceAcknowledgeRequest(ORMModel):
    acknowledgement_reference: str = Field(min_length=1, max_length=120)


class OutboxDispatchRequest(ORMModel):
    limit: int = Field(default=50, ge=1, le=200)

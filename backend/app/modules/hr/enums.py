from enum import Enum


class EmployeeStatus(str, Enum):
    draft = "draft"
    active = "active"
    on_leave = "on_leave"
    notice_period = "notice_period"
    exited = "exited"


class AttendanceStatus(str, Enum):
    missing = "missing"
    punched = "punched"
    present = "present"
    late = "late"
    half_day = "half_day"
    absent = "absent"
    leave = "leave"
    holiday = "holiday"
    exception = "exception"
    resolved = "resolved"


class LeaveStatus(str, Enum):
    draft = "draft"
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    cancelled = "cancelled"
    consumed = "consumed"


class PayrollRunStatus(str, Enum):
    draft = "draft"
    generating = "generating"
    review = "review"
    processed = "processed"
    paid = "paid"
    closed = "closed"
    failed = "failed"


class PayslipStatus(str, Enum):
    generated = "generated"
    reviewed = "reviewed"
    posted = "posted"
    paid = "paid"
    void = "void"


class StatutoryRuleSetStatus(str, Enum):
    draft = "draft"
    active = "active"
    expired = "expired"
    rejected = "rejected"


class ComplianceReportStatus(str, Enum):
    draft = "draft"
    generated = "generated"
    reviewed = "reviewed"
    submitted = "submitted"
    acknowledged = "acknowledged"
    failed = "failed"


class RequisitionStatus(str, Enum):
    draft = "draft"
    approval_pending = "approval_pending"
    approved = "approved"
    rejected = "rejected"
    published = "published"
    closed = "closed"
    on_hold = "on_hold"


class ApplicationStatus(str, Enum):
    sourced = "sourced"
    applied = "applied"
    screening = "screening"
    interview = "interview"
    offer = "offer"
    declined = "declined"
    expired = "expired"
    accepted = "accepted"
    rejected = "rejected"


class OfferStatus(str, Enum):
    draft = "draft"
    pending_approval = "pending_approval"
    approved = "approved"
    sent = "sent"
    declined = "declined"
    expired = "expired"
    accepted = "accepted"


class PunchType(str, Enum):
    in_time = "in"
    out_time = "out"
    break_start = "break_start"
    break_end = "break_end"


class LeaveTransactionType(str, Enum):
    opening = "opening"
    accrual = "accrual"
    reservation = "reservation"
    consumption = "consumption"
    release = "release"
    adjustment = "adjustment"
    expiry = "expiry"
    encashment = "encashment"


class SalaryComponentType(str, Enum):
    earning = "earning"
    employee_deduction = "employee_deduction"
    employer_contribution = "employer_contribution"


class TaxRegime(str, Enum):
    old = "old"
    new = "new"
    not_declared = "not_declared"


class SalaryStructureStatus(str, Enum):
    draft = "draft"
    active = "active"
    expired = "expired"


class LeavePolicyStatus(str, Enum):
    draft = "draft"
    active = "active"
    expired = "expired"


class JobPostingStatus(str, Enum):
    draft = "draft"
    published = "published"
    closed = "closed"
    on_hold = "on_hold"


class InterviewStatus(str, Enum):
    scheduled = "scheduled"
    completed = "completed"
    cancelled = "cancelled"


class ReviewStatus(str, Enum):
    pending = "pending"
    reviewed = "reviewed"
    dismissed = "dismissed"


class OutboxStatus(str, Enum):
    pending = "pending"
    published = "published"
    failed = "failed"
    dead_letter = "dead_letter"

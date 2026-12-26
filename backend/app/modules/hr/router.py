import math
import secrets
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import record_audit
from app.core.crud import build_crud_router, coerce_identifier
from app.core.deps import require_permissions
from app.core.menu_catalog import normalize_menu_keys
from app.core.events import publish
from app.core.security import hash_password, validate_password_policy
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.schemas import Page
from app.db.session import get_db
from app.modules.hr import (
    ai as ai_service,
)
from app.modules.hr import (
    attendance as attendance_service,
)
from app.modules.hr import (
    compliance as compliance_service,
)
from app.modules.hr import (
    leave as leave_service,
)
from app.modules.hr import (
    payroll as payroll_service,
)
from app.modules.hr import (
    positions as positions_service,
)
from app.modules.hr import (
    recruitment as recruitment_service,
)
from app.modules.hr import (
    tax as tax_service,
)
from app.modules.hr.field_policy import encrypt_employee_write, serialize_employee
from app.modules.hr.models import (
    AiSignal,
    Application,
    Attendance,
    AttendanceException,
    AttendanceImportBatch,
    AttendancePunch,
    BenefitEnrollment,
    BenefitPlan,
    Candidate,
    CaseAction,
    CompOffCredit,
    CompensationBenchmark,
    Course,
    CourseAssignment,
    ComplianceReport,
    Department,
    Employee,
    EmployeeCase,
    EmployeeDocument,
    EmployeeLoan,
    EmployeeExitSettlement,
    EmployeeMovement,
    EmployeeRoster,
    EmployeeStatusHistory,
    FeedbackEntry,
    Goal,
    HeadcountPlan,
    Holiday,
    HrOutboxEvent,
    Interview,
    JobPosting,
    LeaveBalance,
    LeaveLedger,
    LeavePolicy,
    LeaveRequest,
    Offer,
    PayrollAdjustment,
    PerformanceReview,
    ReimbursementClaim,
    PayrollRun,
    Payslip,
    PipelineStage,
    Position,
    RecruitmentActivity,
    Requisition,
    ReviewCycle,
    SalaryComponent,
    SalaryStructure,
    Shift,
    StatutoryChallan,
    StatutoryRule,
    StatutoryRuleSet,
    SuccessionCandidate,
    SuccessionPlan,
    TaxDeclaration,
)
from app.modules.hr.outbox import (
    dispatch_outbox,
    enqueue_event,
    idempotency_lookup,
    idempotency_store,
)
from app.modules.hr.schemas import (
    AiSignalReviewRequest,
    ApplicationCreate,
    ApplicationStageRequest,
    AttendanceCreate,
    AttendanceExceptionResolveRequest,
    AttendanceRead,
    AttendanceCsvImportRequest,
    AttendanceReconcileRequest,
    AttendanceUpdate,
    ComplianceAcknowledgeRequest,
    ComplianceGenerateRequest,
    ComplianceSubmitRequest,
    DepartmentCreate,
    DepartmentRead,
    DepartmentUpdate,
    CandidateCreate,
    CandidateConsentUpdate,
    CandidateTalentPoolRequest,
    CompOffCreditCreate,
    EmployeeAssignmentRequest,
    EmployeeCompensationRequest,
    EmployeeDocumentCreate,
    EmployeeDocumentVerifyRequest,
    EmployeeExitSettlementActionRequest,
    EmployeeExitSettlementCreate,
    EmployeeMovementCreate,
    EmployeeProvisionUserRequest,
    EmployeeRehireRequest,
    EmployeeCreate,
    EmployeeExitRequest,
    EmployeeLifecycleRequest,
    EmployeeRead,
    EmployeeStatutoryIdsUpdate,
    EmployeeUpdate,
    EssProfileUpdate,
    EsslImportRequest,
    HolidayUpdate,
    HrNotificationRequest,
    HRRecordCreate,
    HRRecordRead,
    HRRecordUpdate,
    InterviewCancelRequest,
    InterviewConflictQuery,
    InterviewCreate,
    InterviewRescheduleRequest,
    InterviewScorecardRequest,
    JobPostingCreate,
    JobPostingPublishRequest,
    LeaveBalanceAdjustRequest,
    LeaveCarryForwardRequest,
    LeaveCreate,
    LeaveEncashmentRequest,
    LeaveDecisionRequest,
    LeaveRead,
    LeaveUpdate,
    OfferAcceptRequest,
    OfferCreateRequest,
    OfferDecisionRequest,
    OfferEsignCallbackRequest,
    OfferEsignRequest,
    OutboxDispatchRequest,
    PayrollAdjustmentCreate,
    PublicApplicationRequest,
    PayrollRunCreate,
    PayrollRunRead,
    PayrollRunUpdate,
    PayslipAdjustRequest,
    PayslipCreate,
    PayslipPayRequest,
    PayslipRead,
    PayslipUpdate,
    PayslipVoidRequest,
    PositionCreate,
    PositionUpdate,
    PunchCreate,
    RosterEntryCreate,
    RequisitionCreate,
    RequisitionDecisionRequest,
    RequisitionUpdate,
    SalaryStructureCreate,
    SalaryStructureUpdate,
    ShiftCreate,
    ShiftUpdate,
    StatutoryChallanCreate,
    StatutoryRuleCreate,
    StatutoryRuleSetCreate,
    HolidayCreate,
    AttendanceRegularizeRequest,
    StatutoryRuleSetUpdate,
    StatutoryRuleUpdate,
    TaxDeclarationRejectRequest,
    TaxDeclarationSaveRequest,
    TaxDeclarationVerifyRequest,
    strict_model_schema,
)
from app.modules.hr.statutory import missing_rule_keys, money, unverified_rule_keys
from app.modules.hr.security import (
    assert_period_open,
    assert_references_in_tenant,
    assert_rule_set_scope,
    validate_payslip_immutable_change,
)
from app.modules.hr.state_machines import can_transition, next_state
from app.modules.identity.models import Role, User

router = APIRouter(prefix="/hr")


def _include(**kwargs):
    child, _ = build_crud_router(
        module="hr",
        idempotency_hooks=(idempotency_lookup, idempotency_store),
        **kwargs,
    )
    router.include_router(child)


def _scoped(stmt, user: User, column):
    if not user.is_superuser and user.tenant_id is not None:
        return stmt.where(column == user.tenant_id)
    return stmt


async def _get(db: AsyncSession, model, item_id: Any, user: User):
    obj = await db.get(model, item_id)
    if obj is None or (not user.is_superuser and user.tenant_id and obj.tenant_id != user.tenant_id):
        raise NotFoundError(f"{model.__name__} not found")
    return obj


async def _record_status_history(
    db: AsyncSession,
    user: User,
    employee: Employee,
    *,
    from_status: str | None,
    reason: str | None = None,
    notes: str | None = None,
    effective_date: date | None = None,
) -> None:
    db.add(
        EmployeeStatusHistory(
            tenant_id=employee.tenant_id,
            created_by_id=user.id,
            employee_id=employee.id,
            from_status=from_status,
            to_status=employee.status,
            effective_date=effective_date or date.today(),
            reason=reason,
            notes=notes,
            changed_by_id=user.id,
        )
    )
    await db.flush()


async def _audit(
    db: AsyncSession,
    user: User,
    request: Request,
    action: str,
    entity: str,
    entity_id: Any,
    changes: dict[str, Any] | None = None,
) -> None:
    await record_audit(
        db,
        user=user,
        action=action,
        module="hr",
        entity=entity,
        entity_id=entity_id,
        changes=jsonable_encoder(changes or {}),
        request=request,
    )


async def _idempotent(request: Request, db: AsyncSession, user: User, scope: str):
    key = request.headers.get("idempotency-key")
    if not key:
        return None, None
    cached = await idempotency_lookup(db, user, scope, key)
    return key, cached["response"] if cached else None


async def _store_idempotent(
    request: Request,
    db: AsyncSession,
    user: User,
    scope: str,
    key: str | None,
    response: Any,
    status_code: int = 200,
) -> None:
    if key:
        await idempotency_store(db, user, scope, key, response, status_code)


require_employee_read = require_permissions("hr.employee.read")
require_employee_write = require_permissions("hr.employee.update")
require_sensitive_read = require_permissions("hr.employee.sensitive.read")
require_attendance_read = require_permissions("hr.attendance.read")
require_attendance_write = require_permissions("hr.attendance.update")
require_attendance_import = require_permissions("hr.attendance.import")
require_attendance_reconcile = require_permissions("hr.attendance.reconcile")
require_leave_balance_read = require_permissions("hr.leavebalance.read")
require_leave_write = require_permissions("hr.leaverequest.update")
require_payroll_generate = require_permissions("hr.payroll.generate")
require_payroll_finalize = require_permissions("hr.payroll.finalize")
require_payroll_pay = require_permissions("hr.payroll.pay")
require_payroll_read = require_permissions("hr.payroll.read")
require_payslip_read = require_permissions("hr.payslip.read")
require_statutory_manage = require_permissions("hr.statutory.manage")
require_compliance_read = require_permissions("hr.compliance.read")
require_compliance_submit = require_permissions("hr.compliance.submit")
require_recruitment_read = require_permissions("hr.recruitment.read")
require_recruitment_write = require_permissions("hr.recruitment.update")
require_recruitment_approve = require_permissions("hr.recruitment.approve")
require_ai_signal_read = require_permissions("hr.ai.signal.read")
require_ai_review = require_permissions("hr.ai.signal.review")
require_outbox_dispatch = require_permissions("hr.outbox.dispatch")


def _page(items: list[Any], total: int, page: int, size: int) -> dict[str, Any]:
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


@router.post("/employees/{employee_id}/statutory-ids", response_model=EmployeeRead, tags=["HR · Employees"])
@router.patch("/employees/{employee_id}/statutory-ids", response_model=EmployeeRead, tags=["HR · Employees"])
async def update_statutory_ids(
    employee_id: UUID,
    payload: EmployeeStatutoryIdsUpdate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    data = encrypt_employee_write(payload.model_dump(exclude_unset=True))
    for field, value in data.items():
        setattr(employee, field, value)
    employee.version += 1
    await _audit(db, user, request, "update_sensitive", "Employee", employee.id, data)
    await db.commit()
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.get("/employees/{employee_id}/salary-structures", response_model=Page[HRRecordRead], tags=["HR · Employees"])
async def list_employee_salary_structures(
    employee_id: UUID,
    page: int = 1,
    size: int = 20,
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    await _get(db, Employee, employee_id, user)
    count_stmt = select(func.count()).select_from(SalaryStructure).where(
        SalaryStructure.employee_id == employee_id,
        SalaryStructure.is_active.is_(True),
    )
    total = int((await db.scalar(_scoped(count_stmt, user, SalaryStructure.tenant_id))) or 0)
    stmt = (
        select(SalaryStructure)
        .where(
            SalaryStructure.employee_id == employee_id,
            SalaryStructure.is_active.is_(True),
        )
        .order_by(SalaryStructure.effective_from.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, SalaryStructure.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/employees/{employee_id}/salary-structures", response_model=HRRecordRead, status_code=201, tags=["HR · Employees"])
async def create_employee_salary_structure(
    employee_id: UUID,
    payload: SalaryStructureCreate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    await assert_period_open(db, employee.tenant_id, payload.effective_from)
    if payload.effective_to and payload.effective_to < payload.effective_from:
        raise ValidationError("effective_to must not precede effective_from")
    data = payload.model_dump()
    components = dict(data.get("component_amounts_json") or {})
    gross = data.get("gross_monthly") or Decimal("0")
    if gross <= 0:
        gross = sum((Decimal(str(value)) for value in components.values()), Decimal("0"))
    structure = SalaryStructure(
        tenant_id=employee.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        effective_from=data["effective_from"],
        effective_to=data.get("effective_to"),
        currency=data.get("currency") or "INR",
        component_amounts_json={**components, "gross_monthly": str(gross)},
        gross_monthly=gross,
        status="draft",
    )
    db.add(structure)
    await _audit(db, user, request, "create_salary_structure", "Employee", employee.id, data)
    await db.commit()
    await db.refresh(structure)
    return structure


@router.patch("/employees/{employee_id}/salary-structures/{structure_id}", response_model=HRRecordRead, tags=["HR · Employees"])
async def update_employee_salary_structure(
    employee_id: UUID,
    structure_id: UUID,
    payload: SalaryStructureUpdate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    structure = await _get(db, SalaryStructure, structure_id, user)
    if structure.employee_id != employee.id:
        raise NotFoundError("Salary structure not found for employee")
    if structure.status in ("active", "approved"):
        raise ConflictError("Approved salary structures are immutable; create a new effective structure")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("effective_from"):
        await assert_period_open(db, employee.tenant_id, changes["effective_from"])
    for field, value in changes.items():
        setattr(structure, field, value)
    components = dict(structure.component_amounts_json or {})
    if changes.get("component_amounts_json") is not None:
        components = changes["component_amounts_json"]
    if changes.get("gross_monthly") is not None:
        components["gross_monthly"] = str(changes["gross_monthly"])
    structure.component_amounts_json = components
    structure.version += 1
    await _audit(db, user, request, "update_salary_structure", "SalaryStructure", structure.id, changes)
    await db.commit()
    await db.refresh(structure)
    return structure


@router.post("/employees/{employee_id}/compensation", response_model=HRRecordRead, status_code=201, tags=["HR · Employees"])
async def set_employee_compensation(
    employee_id: UUID,
    payload: EmployeeCompensationRequest,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    await assert_period_open(db, employee.tenant_id, payload.effective_from)
    components = dict(payload.component_amounts_json or {})
    components["gross_monthly"] = str(payload.gross_monthly)
    structure = SalaryStructure(
        tenant_id=employee.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        effective_from=payload.effective_from,
        currency=payload.currency,
        component_amounts_json=components,
        gross_monthly=payload.gross_monthly,
        status="draft",
    )
    db.add(structure)
    employee.salary = payload.gross_monthly
    employee.version += 1
    await _audit(
        db,
        user,
        request,
        "compensation",
        "Employee",
        employee.id,
        payload.model_dump(),
    )
    await db.commit()
    await db.refresh(structure)
    return structure


@router.post("/employees/{employee_id}/activate", response_model=EmployeeRead, tags=["HR · Employees"])
async def activate_employee(
    employee_id: UUID,
    request: Request,
    payload: Optional[EmployeeLifecycleRequest] = None,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    if employee.status == "active":
        return serialize_employee(employee, user)
    if employee.status not in ("draft", "inactive"):
        raise ConflictError("Only draft or inactive employees can be activated")
    previous_status = employee.status
    employee.status = "active"
    employee.is_active = True
    employee.version += 1
    await _record_status_history(
        db,
        user,
        employee,
        from_status=previous_status,
        reason=payload.reason if payload else None,
        notes=payload.notes if payload else None,
        effective_date=payload.effective_date if payload and payload.effective_date else None,
    )
    await _audit(db, user, request, "activate", "Employee", employee.id, payload.model_dump() if payload else {})
    await db.commit()
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.post("/employees/{employee_id}/deactivate", response_model=EmployeeRead, tags=["HR · Employees"])
async def deactivate_employee(
    employee_id: UUID,
    request: Request,
    payload: Optional[EmployeeLifecycleRequest] = None,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    if employee.status == "exited":
        raise ConflictError("Exited employees cannot be deactivated")
    previous_status = employee.status
    employee.status = "inactive"
    employee.version += 1
    await _record_status_history(
        db,
        user,
        employee,
        from_status=previous_status,
        reason=payload.reason if payload else None,
        notes=payload.notes if payload else None,
        effective_date=payload.effective_date if payload and payload.effective_date else None,
    )
    await _audit(db, user, request, "deactivate", "Employee", employee.id, payload.model_dump() if payload else {})
    await db.commit()
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.post("/employees/{employee_id}/exit", response_model=EmployeeRead, tags=["HR · Employees"])
async def exit_employee(
    employee_id: UUID,
    payload: EmployeeExitRequest,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    await assert_period_open(db, employee.tenant_id, payload.date_of_exit)
    changes = payload.model_dump(exclude_unset=True)
    previous_status = employee.status
    employee.date_of_exit = payload.date_of_exit
    employee.status = "exited"
    employee.is_active = False
    if payload.exit_reason is not None:
        employee.exit_reason = payload.exit_reason
    if payload.exit_type is not None:
        employee.exit_type = payload.exit_type
    if payload.rehire_eligible is not None:
        employee.rehire_eligible = payload.rehire_eligible
    employee.version += 1
    await _record_status_history(
        db,
        user,
        employee,
        from_status=previous_status,
        reason=payload.exit_reason,
        notes="Employee exit",
        effective_date=payload.date_of_exit,
    )
    await _audit(db, user, request, "exit", "Employee", employee.id, changes)
    await enqueue_event(
        db,
        user,
        "employee.exited",
        "Employee",
        employee.id,
        {
            "tenant_id": str(employee.tenant_id) if employee.tenant_id else None,
            "employee_id": str(employee.id),
            "date_of_exit": payload.date_of_exit.isoformat(),
            "status": "exited",
        },
        correlation_id=employee.employee_code,
        immediate=True,
    )
    await db.commit()
    await publish(
        "employee.exited",
        {
            "tenant_id": str(employee.tenant_id) if employee.tenant_id else None,
            "employee_id": str(employee.id),
            "date_of_exit": payload.date_of_exit.isoformat(),
            "status": "exited",
        },
    )
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.post("/attendance/punches", response_model=HRRecordRead, status_code=201, tags=["HR · Attendance"])
async def create_punch_endpoint(
    payload: PunchCreate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    punch, _ = await attendance_service.create_punch(db, user, payload)
    await _audit(db, user, request, "create", "AttendancePunch", punch.id, payload.model_dump())
    await db.commit()
    await db.refresh(punch)
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, punch, 201)
    await db.commit()
    return punch


@router.post("/attendance/import", tags=["HR · Attendance"])
@router.post("/attendance/import/essl", tags=["HR · Attendance"])
async def import_attendance(
    payload: EsslImportRequest,
    request: Request,
    user: User = Depends(require_attendance_import),
    db: AsyncSession = Depends(get_db),
):
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    try:
        result = await attendance_service.import_essl(db, user, payload)
    except ValidationError:
        await db.commit()
        raise
    await _audit(db, user, request, "import", "Attendance", user.id, result)
    await db.commit()
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, result)
    await db.commit()
    return result


@router.post("/attendance/import/csv", tags=["HR · Attendance"])
async def import_attendance_csv(
    payload: AttendanceCsvImportRequest,
    request: Request,
    user: User = Depends(require_attendance_import),
    db: AsyncSession = Depends(get_db),
):
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    try:
        result = await attendance_service.import_csv(db, user, payload)
    except ValidationError:
        await db.commit()
        raise
    await _audit(db, user, request, "import_csv", "Attendance", user.id, result)
    await db.commit()
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, result)
    await db.commit()
    return result


@router.get("/attendance/import/batches", tags=["HR · Attendance"])
async def list_attendance_import_batches(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    status: Optional[str] = Query(default=None),
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    rows, total = await attendance_service.list_import_batches(
        db, user, page=page, size=size, status=status
    )
    return _page(
        [attendance_service.batch_payload(row) for row in rows],
        total,
        page,
        size,
    )


@router.get("/attendance/import/batches/{batch_id}", tags=["HR · Attendance"])
async def get_attendance_import_batch(
    batch_id: UUID,
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    batch = await attendance_service.get_import_batch(db, user, batch_id)
    return attendance_service.batch_payload(batch)


@router.post("/attendance/import/batches/{batch_id}/retry", tags=["HR · Attendance"])
async def retry_attendance_import_batch(
    batch_id: UUID,
    request: Request,
    user: User = Depends(require_attendance_import),
    db: AsyncSession = Depends(get_db),
):
    batch = await attendance_service.retry_import_batch(db, user, batch_id)
    await _audit(
        db,
        user,
        request,
        "retry_import",
        "AttendanceImportBatch",
        batch.id,
        {"status": batch.status, "attempts": batch.attempts},
    )
    await db.commit()
    await db.refresh(batch)
    return attendance_service.batch_payload(batch)


@router.post("/attendance/reconcile", tags=["HR · Attendance"])
async def reconcile_attendance(
    payload: AttendanceReconcileRequest,
    request: Request,
    user: User = Depends(require_attendance_reconcile),
    db: AsyncSession = Depends(get_db),
):
    summaries = await attendance_service.reconcile_attendance(db, user, payload)
    await _audit(db, user, request, "reconcile", "Attendance", payload.employee_id, payload.model_dump())
    await db.commit()
    return [attendance_service.attendance_payload(item) for item in summaries]


@router.get("/attendance/exceptions", response_model=Page[HRRecordRead], tags=["HR · Attendance"])
async def list_attendance_exceptions(
    page: int = 1,
    size: int = 20,
    employee_id: Optional[UUID] = Query(default=None),
    resolution_status: Optional[str] = Query(default=None),
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    conditions = []
    if employee_id is not None:
        conditions.append(AttendanceException.employee_id == employee_id)
    if resolution_status:
        conditions.append(AttendanceException.resolution_status == resolution_status)
    count_stmt = select(func.count()).select_from(AttendanceException).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, AttendanceException.tenant_id))) or 0)
    stmt = (
        select(AttendanceException)
        .where(*conditions)
        .order_by(AttendanceException.work_date.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, AttendanceException.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/attendance/exceptions/{exception_id}/resolve", response_model=HRRecordRead, tags=["HR · Attendance"])
async def resolve_attendance_exception(
    exception_id: UUID,
    payload: AttendanceExceptionResolveRequest,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    exception = await attendance_service.resolve_exception(
        db, user, exception_id, payload.status, payload.resolution_notes
    )
    await _audit(db, user, request, "resolve", "AttendanceException", exception.id, payload.model_dump())
    await db.commit()
    await db.refresh(exception)
    return exception


@router.post("/leave-requests", response_model=LeaveRead, status_code=201, tags=["HR · Leave"])
async def create_leave_request(
    payload: LeaveCreate,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    leave = await leave_service.create_leave_request(db, user, payload.model_dump())
    await _audit(db, user, request, "create", "LeaveRequest", leave.id, payload.model_dump())
    await db.commit()
    await db.refresh(leave)
    return leave


@router.patch("/leave-requests/{leave_id}", response_model=LeaveRead, tags=["HR · Leave"])
async def update_leave_request(
    leave_id: UUID,
    payload: LeaveUpdate,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    leave = await _get(db, LeaveRequest, leave_id, user)
    changes = payload.model_dump(exclude_unset=True)
    leave = await leave_service.update_leave_request(db, user, leave, changes)
    await _audit(db, user, request, "update", "LeaveRequest", leave.id, changes)
    await db.commit()
    await db.refresh(leave)
    return leave


@router.post("/leave-requests/{leave_id}/submit", response_model=LeaveRead, tags=["HR · Leave"])
async def submit_leave(
    leave_id: UUID,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    leave = await _get(db, LeaveRequest, leave_id, user)
    leave = await leave_service.submit_leave(db, user, leave)
    await _audit(db, user, request, "submit", "LeaveRequest", leave.id, {"status": leave.status})
    await db.commit()
    await db.refresh(leave)
    return leave


@router.post("/leave-requests/{leave_id}/approve", response_model=LeaveRead, tags=["HR · Leave"])
async def approve_leave(
    leave_id: UUID,
    payload: LeaveDecisionRequest,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    leave = await _get(db, LeaveRequest, leave_id, user)
    leave = await leave_service.approve_leave(db, user, leave, reason=payload.reason)
    await _audit(db, user, request, "approve", "LeaveRequest", leave.id, {"status": leave.status})
    await db.commit()
    await publish(
        "leave.approved",
        {
            "tenant_id": str(leave.tenant_id) if leave.tenant_id else None,
            "employee_id": str(leave.employee_id),
            "start_date": leave.start_date.isoformat(),
            "end_date": leave.end_date.isoformat(),
            "hours": str(leave.days * 8),
        },
    )
    await db.refresh(leave)
    return leave


@router.post("/leave-requests/{leave_id}/reject", response_model=LeaveRead, tags=["HR · Leave"])
async def reject_leave(
    leave_id: UUID,
    payload: LeaveDecisionRequest,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    leave = await _get(db, LeaveRequest, leave_id, user)
    leave = await leave_service.reject_leave(db, user, leave, reason=payload.reason)
    await _audit(db, user, request, "reject", "LeaveRequest", leave.id, {"status": leave.status})
    await db.commit()
    await db.refresh(leave)
    return leave


@router.post("/leave-requests/{leave_id}/cancel", response_model=LeaveRead, tags=["HR · Leave"])
async def cancel_leave(
    leave_id: UUID,
    payload: LeaveDecisionRequest,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    leave = await _get(db, LeaveRequest, leave_id, user)
    leave = await leave_service.cancel_leave(db, user, leave, reason=payload.reason)
    await _audit(db, user, request, "cancel", "LeaveRequest", leave.id, {"status": leave.status})
    await db.commit()
    await db.refresh(leave)
    return leave


@router.get("/leave-balances/{employee_id}", response_model=Page[HRRecordRead], tags=["HR · Leave"])
async def list_employee_leave_balances(
    employee_id: UUID,
    page: int = 1,
    size: int = 20,
    financial_year: Optional[str] = Query(default=None),
    user: User = Depends(require_leave_balance_read),
    db: AsyncSession = Depends(get_db),
):
    await _get(db, Employee, employee_id, user)
    conditions = [LeaveBalance.employee_id == employee_id]
    if financial_year:
        conditions.append(LeaveBalance.financial_year == financial_year)
    count_stmt = select(func.count()).select_from(LeaveBalance).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, LeaveBalance.tenant_id))) or 0)
    stmt = (
        select(LeaveBalance)
        .where(*conditions)
        .order_by(LeaveBalance.financial_year.desc(), LeaveBalance.leave_type)
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, LeaveBalance.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/leave-balances/adjust", response_model=HRRecordRead, tags=["HR · Leave"])
async def adjust_leave_balance(
    payload: LeaveBalanceAdjustRequest,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    body = payload.model_dump()
    employee_id = body.pop("employee_id", None)
    leave_type = body.pop("leave_type", None)
    financial_year = body.pop("financial_year", None)
    if not employee_id or not leave_type or not financial_year:
        raise ConflictError("employee_id, leave_type and financial_year are required")
    balance = await leave_service.adjust_balance(
        db,
        user,
        tenant_id=user.tenant_id,
        employee_id=employee_id,
        leave_type=leave_type,
        fy=financial_year,
        days=payload.days,
        notes=payload.notes,
    )
    await _audit(db, user, request, "adjust", "LeaveBalance", balance.id, payload.model_dump())
    await db.commit()
    await db.refresh(balance)
    return balance


@router.post("/leave-policies/{policy_id}/accrue", tags=["HR · Leave"])
async def accrue_leave_policy(
    policy_id: UUID,
    request: Request,
    fy: str,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    policy = await _get(db, LeavePolicy, policy_id, user)
    result = await leave_service.accrue_policy(db, user, policy, fy=fy)
    await _audit(db, user, request, "accrue", "LeavePolicy", policy.id, result)
    await db.commit()
    return result


@router.post("/payroll-runs/{run_id}/generate", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def generate_payroll(
    run_id: UUID,
    request: Request,
    user: User = Depends(require_payroll_generate),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    await db.refresh(run, with_for_update=True)
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    run = await payroll_service.generate_payroll(db, user, run, request=request)
    await _audit(db, user, request, "generate", "PayrollRun", run.id, {"period": run.period})
    await db.commit()
    await db.refresh(run)
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, run)
    await db.commit()
    return run


@router.post("/payroll-runs/{run_id}/review", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def review_payroll(
    run_id: UUID,
    request: Request,
    user: User = Depends(require_payroll_generate),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    run = await payroll_service.review_payroll(db, user, run)
    await _audit(db, user, request, "review", "PayrollRun", run.id, {"status": run.status})
    await db.commit()
    await db.refresh(run)
    return run


@router.post("/payroll-runs/{run_id}/revert", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def revert_payroll(
    run_id: UUID,
    request: Request,
    user: User = Depends(require_payroll_generate),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    run = await payroll_service.revert_payroll(db, user, run)
    await _audit(db, user, request, "revert", "PayrollRun", run.id, {"status": run.status})
    await db.commit()
    await db.refresh(run)
    return run


@router.post("/payroll-runs/{run_id}/finalize", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def finalize_payroll(
    run_id: UUID,
    request: Request,
    user: User = Depends(require_payroll_finalize),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    await db.refresh(run, with_for_update=True)
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    run = await payroll_service.finalize_payroll(db, user, run, request=request)
    await _audit(db, user, request, "finalize", "PayrollRun", run.id, {"status": run.status})
    await db.commit()
    await db.refresh(run)
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, run)
    await db.commit()
    return run


@router.post("/payroll-runs/{run_id}/pay", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def pay_payroll(
    run_id: UUID,
    payload: PayslipPayRequest,
    request: Request,
    user: User = Depends(require_payroll_pay),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    await db.refresh(run, with_for_update=True)
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    run = await payroll_service.pay_payroll(db, user, run, payload)
    await _audit(db, user, request, "pay", "PayrollRun", run.id, payload.model_dump())
    await db.commit()
    await db.refresh(run)
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, run)
    await db.commit()
    return run


@router.post("/payroll-runs/{run_id}/close", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def close_payroll(
    run_id: UUID,
    request: Request,
    user: User = Depends(require_payroll_finalize),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    run = await payroll_service.close_payroll(db, user, run)
    await _audit(db, user, request, "close", "PayrollRun", run.id, {"status": run.status})
    await db.commit()
    await db.refresh(run)
    return run


@router.get("/payroll-runs/{run_id}/variance", tags=["HR · Payroll"])
async def payroll_variance(
    run_id: UUID,
    user: User = Depends(require_payroll_read),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    return await payroll_service.variance_report(db, user, run)


@router.post("/payroll-runs/{run_id}/adjustments", response_model=HRRecordRead, status_code=201, tags=["HR · Payroll"])
async def create_payroll_adjustment(
    run_id: UUID,
    payload: PayrollAdjustmentCreate,
    request: Request,
    user: User = Depends(require_payroll_finalize),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    adjustment = await payroll_service.create_payroll_adjustment(db, user, run, payload)
    await _audit(db, user, request, "create", "PayrollAdjustment", adjustment.id, payload.model_dump())
    await db.commit()
    await db.refresh(adjustment)
    return adjustment


@router.post("/payroll-runs/{run_id}/process", response_model=PayrollRunRead, tags=["HR · Payroll"])
async def process_payroll(
    run_id: UUID,
    request: Request,
    user: User = Depends(require_payroll_finalize),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    await db.refresh(run, with_for_update=True)
    if run.status == "processed":
        return run
    run = await payroll_service.generate_payroll(db, user, run, request=request)
    run = await payroll_service.review_payroll(db, user, run)
    run = await payroll_service.finalize_payroll(db, user, run, request=request)
    await _audit(db, user, request, "process", "PayrollRun", run.id, {"period": run.period})
    await db.commit()
    await db.refresh(run)
    return run


@router.get("/payslips", response_model=Page[PayslipRead], tags=["HR · Payroll"])
async def list_payslips(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    payroll_run_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    user: User = Depends(require_permissions("hr.payslip.read")),
    db: AsyncSession = Depends(get_db),
):
    stmt = _scoped(select(Payslip), user, Payslip.tenant_id)
    count_stmt = _scoped(select(func.count()).select_from(Payslip), user, Payslip.tenant_id)
    if payroll_run_id:
        value = UUID(payroll_run_id)
        stmt = stmt.where(Payslip.payroll_run_id == value)
        count_stmt = count_stmt.where(Payslip.payroll_run_id == value)
    if employee_id:
        value = UUID(employee_id)
        stmt = stmt.where(Payslip.employee_id == value)
        count_stmt = count_stmt.where(Payslip.employee_id == value)
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (
            await db.scalars(
                stmt.order_by(Payslip.created_at.desc()).offset((page - 1) * size).limit(size)
            )
        ).all()
    )
    return _page(items, total, page, size)


@router.get("/payslips/{payslip_id}", response_model=PayslipRead, tags=["HR · Payroll"])
async def get_payslip(
    payslip_id: UUID,
    user: User = Depends(require_payslip_read),
    db: AsyncSession = Depends(get_db),
):
    return await _get(db, Payslip, payslip_id, user)


@router.post("/payslips/{payslip_id}/pay", response_model=PayslipRead, tags=["HR · Payroll"])
async def pay_payslip(
    payslip_id: UUID,
    payload: PayslipPayRequest,
    request: Request,
    user: User = Depends(require_payroll_pay),
    db: AsyncSession = Depends(get_db),
):
    payslip = await _get(db, Payslip, payslip_id, user)
    key, cached = await _idempotent(request, db, user, f"{request.method}:{request.url.path}")
    if cached is not None:
        return cached
    if payslip.status == "paid":
        return payslip
    if payslip.status != "posted":
        raise ConflictError("Only posted payslips can be paid")
    paid_at = payload.paid_at or datetime.now(timezone.utc)
    if paid_at.tzinfo is None:
        paid_at = paid_at.replace(tzinfo=timezone.utc)
    payslip.status = next_state("Payslip", payslip.status, "pay")
    payslip.paid_at = paid_at
    payslip.payment_reference = payload.payment_reference
    payslip.net = payslip.net_payable
    payslip.version = (payslip.version or 0) + 1
    await enqueue_event(
        db,
        user,
        "payslip.paid",
        "Payslip",
        payslip.id,
        {
            "payslip_id": str(payslip.id),
            "employee_id": str(payslip.employee_id),
            "payment_reference": payload.payment_reference,
            "amount": str(payslip.net_payable),
        },
        idempotency_key=f"payslip.paid:{payslip.id}:{payload.payment_reference}",
        correlation_id=payslip.payslip_number,
    )
    await _audit(db, user, request, "pay", "Payslip", payslip.id, payload.model_dump())
    await db.commit()
    await db.refresh(payslip)
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, payslip)
    await db.commit()
    return payslip


@router.post("/payslips", response_model=PayslipRead, status_code=201, tags=["HR · Payroll"])
async def create_payslip(
    payload: PayslipCreate,
    request: Request,
    user: User = Depends(require_permissions("hr.payslip.create")),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, payload.payroll_run_id, user)
    employee = await _get(db, Employee, payload.employee_id, user)
    tenant_id = run.tenant_id or user.tenant_id
    if tenant_id is None:
        raise ConflictError("Payslip must belong to a tenant")
    number = await payroll_service.document_number(
        db,
        key="payslip",
        tenant_id=tenant_id,
        user=user,
        on_date=payroll_service.payroll_date(run.period),
        document_type="Payslip",
        idempotency_key=f"payslip:{run.id}:{employee.id}",
    )
    payslip = Payslip(
        tenant_id=tenant_id,
        created_by_id=user.id,
        number=number,
        payslip_number=number,
        payroll_run_id=run.id,
        employee_id=employee.id,
        gross=payload.gross,
        pf=payload.pf,
        esi=payload.esi,
        tds=payload.tds,
        other_deductions=payload.other_deductions,
        total_employee_deductions=payload.pf + payload.esi + payload.tds + payload.other_deductions,
        net_payable=payload.net,
        net=payload.net,
        notes=payload.notes,
    )
    db.add(payslip)
    await _audit(db, user, request, "create", "Payslip", payslip.id, payload.model_dump())
    await db.commit()
    await db.refresh(payslip)
    return payslip


@router.patch("/payslips/{payslip_id}", response_model=PayslipRead, tags=["HR · Payroll"])
async def update_payslip(
    payslip_id: UUID,
    payload: PayslipUpdate,
    request: Request,
    user: User = Depends(require_permissions("hr.payslip.update")),
    db: AsyncSession = Depends(get_db),
):
    payslip = await _get(db, Payslip, payslip_id, user)
    validate_payslip_immutable_change(payload.model_dump(exclude_unset=True))
    return payslip


@router.post("/payslips/{payslip_id}/adjust", response_model=PayslipRead, status_code=201, tags=["HR · Payroll"])
async def adjust_payslip(
    payslip_id: UUID,
    payload: PayslipAdjustRequest,
    request: Request,
    user: User = Depends(require_payroll_finalize),
    db: AsyncSession = Depends(get_db),
):
    payslip = await _get(db, Payslip, payslip_id, user)
    replacement = await payroll_service.correct_payslip(db, user, payslip, payload)
    await _audit(
        db,
        user,
        request,
        "adjust",
        "Payslip",
        payslip.id,
        {"replacement_payslip_id": str(replacement.id), **payload.model_dump()},
    )
    await db.commit()
    await db.refresh(replacement)
    return replacement


@router.post("/payslips/{payslip_id}/void", response_model=PayslipRead, tags=["HR · Payroll"])
async def void_payslip(
    payslip_id: UUID,
    payload: PayslipVoidRequest,
    request: Request,
    user: User = Depends(require_payroll_finalize),
    db: AsyncSession = Depends(get_db),
):
    payslip = await _get(db, Payslip, payslip_id, user)
    payslip = await payroll_service.void_payslip(db, user, payslip, payload.reason)
    await _audit(db, user, request, "void", "Payslip", payslip.id, payload.model_dump())
    await db.commit()
    await db.refresh(payslip)
    return payslip


@router.get("/compliance/{report_type}/{period}", response_model=Page[HRRecordRead], tags=["HR · Compliance"])
async def get_compliance_report(
    report_type: str,
    period: str,
    page: int = 1,
    size: int = 20,
    user: User = Depends(require_compliance_read),
    db: AsyncSession = Depends(get_db),
):
    conditions = [ComplianceReport.report_type == report_type, ComplianceReport.period == period]
    count_stmt = select(func.count()).select_from(ComplianceReport).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, ComplianceReport.tenant_id))) or 0)
    stmt = (
        select(ComplianceReport)
        .where(*conditions)
        .order_by(ComplianceReport.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, ComplianceReport.tenant_id))).all())
    return _page(items, total, page, size)


@router.get("/compliance/calendar", tags=["HR · Compliance"])
async def get_compliance_calendar(
    start_date: date = Query(alias="from"),
    end_date: date = Query(alias="to"),
    user: User = Depends(require_compliance_read),
    db: AsyncSession = Depends(get_db),
):
    return await compliance_service.compliance_calendar(
        db, user, start_date=start_date, end_date=end_date
    )


@router.get("/compliance/reports/{report_id}/file", tags=["HR · Compliance"])
async def download_compliance_report(
    report_id: UUID,
    user: User = Depends(require_compliance_read),
    db: AsyncSession = Depends(get_db),
):
    report = await _get(db, ComplianceReport, report_id, user)
    content = compliance_service.report_csv(report)
    filename = f"{report.report_type}_{report.period}.csv"
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/compliance/reports/generate", response_model=HRRecordRead, status_code=201, tags=["HR · Compliance"])
async def generate_compliance_report(
    payload: ComplianceGenerateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.compliancereport.create")),
    db: AsyncSession = Depends(get_db),
):
    report = await compliance_service.generate_report(db, user, payload)
    await _audit(db, user, request, "generate", "ComplianceReport", report.id, payload.model_dump())
    await db.commit()
    await db.refresh(report)
    return report


@router.post("/compliance/reports/{report_id}/review", response_model=HRRecordRead, tags=["HR · Compliance"])
async def review_compliance_report(
    report_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("hr.compliancereport.update")),
    db: AsyncSession = Depends(get_db),
):
    report = await _get(db, ComplianceReport, report_id, user)
    report = await compliance_service.review_report(db, user, report)
    await _audit(db, user, request, "review", "ComplianceReport", report.id, {"status": report.status})
    await db.commit()
    await db.refresh(report)
    return report


@router.post("/compliance/reports/{report_id}/submit", response_model=HRRecordRead, tags=["HR · Compliance"])
@router.post("/compliance/{report_id}/submit", response_model=HRRecordRead, tags=["HR · Compliance"])
async def submit_compliance_report(
    report_id: UUID,
    payload: ComplianceSubmitRequest,
    request: Request,
    user: User = Depends(require_compliance_submit),
    db: AsyncSession = Depends(get_db),
):
    report = await _get(db, ComplianceReport, report_id, user)
    report = await compliance_service.submit_report(db, user, report, payload)
    await _audit(db, user, request, "submit", "ComplianceReport", report.id, payload.model_dump())
    await db.commit()
    await db.refresh(report)
    return report


@router.post("/compliance/reports/{report_id}/acknowledge", response_model=HRRecordRead, tags=["HR · Compliance"])
async def acknowledge_compliance_report(
    report_id: UUID,
    payload: ComplianceAcknowledgeRequest,
    request: Request,
    user: User = Depends(require_compliance_read),
    db: AsyncSession = Depends(get_db),
):
    report = await _get(db, ComplianceReport, report_id, user)
    report = await compliance_service.acknowledge_report(db, user, report, payload.acknowledgement_reference)
    await _audit(db, user, request, "acknowledge", "ComplianceReport", report.id, payload.model_dump())
    await db.commit()
    await db.refresh(report)
    return report


@router.post("/compliance/challans", response_model=HRRecordRead, status_code=201, tags=["HR · Compliance"])
async def create_challan(
    payload: StatutoryChallanCreate,
    request: Request,
    user: User = Depends(require_statutory_manage),
    db: AsyncSession = Depends(get_db),
):
    challan = await compliance_service.generate_challan(
        db,
        user,
        rule_type=payload.rule_type,
        period=payload.period,
        amount=payload.amount,
        report_id=payload.report_id,
    )
    await _audit(db, user, request, "create", "StatutoryChallan", challan.id, payload.model_dump())
    await db.commit()
    await db.refresh(challan)
    return challan


@router.post("/compliance/challans/{challan_id}/pay", response_model=HRRecordRead, tags=["HR · Compliance"])
async def pay_challan(
    challan_id: UUID,
    payload: ComplianceSubmitRequest,
    request: Request,
    user: User = Depends(require_statutory_manage),
    db: AsyncSession = Depends(get_db),
):
    challan = await _get(db, StatutoryChallan, challan_id, user)
    reference = payload.external_reference or payload.acknowledgement_reference
    if not reference:
        raise ConflictError("payment_reference is required")
    challan = await compliance_service.mark_challan_paid(db, user, challan, reference)
    await _audit(db, user, request, "pay", "StatutoryChallan", challan.id, {"reference": reference})
    await db.commit()
    await db.refresh(challan)
    return challan


@router.post("/statutory-rule-sets/{rule_set_id}/activate", response_model=HRRecordRead, tags=["HR · Payroll"])
async def activate_rule_set(
    rule_set_id: UUID,
    request: Request,
    user: User = Depends(require_statutory_manage),
    db: AsyncSession = Depends(get_db),
):
    rule_set = await _get(db, StatutoryRuleSet, rule_set_id, user)
    if rule_set.status != "draft":
        raise ConflictError("Only draft statutory rule sets can be activated")
    rules = list(
        (
            await db.scalars(
                select(StatutoryRule).where(
                    StatutoryRule.tenant_id == rule_set.tenant_id,
                    StatutoryRule.rule_set_id == rule_set.id,
                )
            )
        ).all()
    )
    active_rules = {
        rule.rule_key: rule.rule_value_json or {}
        for rule in rules
        if (rule.rule_value_json or {}).get("verification") == "VERIFIED"
    }
    missing = missing_rule_keys(active_rules)
    unverified = unverified_rule_keys(active_rules)
    if missing:
        raise ConflictError(f"Missing statutory rules: {', '.join(missing)}")
    if unverified:
        raise ConflictError(f"Unverified statutory rules: {', '.join(unverified)}")
    rule_set.status = "active"
    rule_set.approved_by_id = user.id
    rule_set.approved_at = datetime.now(timezone.utc)
    rule_set.version += 1
    for rule in rules:
        rule.status = "active"
    await _audit(db, user, request, "activate", "StatutoryRuleSet", rule_set.id, {"status": "active"})
    await db.commit()
    await db.refresh(rule_set)
    return rule_set


@router.post("/requisitions", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def create_requisition(
    payload: RequisitionCreate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    data = payload.model_dump()
    if (
        data.get("budget_min") is not None
        and data.get("budget_max") is not None
        and data["budget_min"] > data["budget_max"]
    ):
        raise ValidationError("budget_min must not exceed budget_max")
    data["status"] = "draft"
    await assert_references_in_tenant(db, user.tenant_id, data)
    requisition = Requisition(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        **data,
    )
    db.add(requisition)
    await _audit(db, user, request, "create", "Requisition", requisition.id, data)
    await db.commit()
    await db.refresh(requisition)
    return requisition


@router.patch("/requisitions/{requisition_id}", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def update_requisition(
    requisition_id: UUID,
    payload: RequisitionUpdate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    requisition = await _get(db, Requisition, requisition_id, user)
    if requisition.status != "draft":
        raise ConflictError("Only draft requisitions can be edited")
    changes = payload.model_dump(exclude_unset=True)
    await assert_references_in_tenant(db, user.tenant_id, changes)
    merged_min = changes.get("budget_min", requisition.budget_min)
    merged_max = changes.get("budget_max", requisition.budget_max)
    if merged_min is not None and merged_max is not None and merged_min > merged_max:
        raise ValidationError("budget_min must not exceed budget_max")
    for field, value in changes.items():
        setattr(requisition, field, value)
    requisition.version += 1
    await _audit(db, user, request, "update", "Requisition", requisition.id, changes)
    await db.commit()
    await db.refresh(requisition)
    return requisition


@router.post("/candidates", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def create_candidate(
    payload: CandidateCreate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    candidate = await recruitment_service.create_candidate(db, user, payload)
    await _audit(db, user, request, "create", "Candidate", candidate.id, payload.model_dump())
    await db.commit()
    await db.refresh(candidate)
    return candidate


@router.post("/applications", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def create_application(
    payload: ApplicationCreate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    application = await recruitment_service.create_application(db, user, payload)
    await _audit(db, user, request, "create", "Application", application.id, payload.model_dump())
    await db.commit()
    await db.refresh(application)
    return application


@router.post("/interviews", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def create_interview(
    payload: InterviewCreate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    interview = await recruitment_service.schedule_interview(db, user, payload)
    await _audit(db, user, request, "create", "Interview", interview.id, payload.model_dump())
    await db.commit()
    await db.refresh(interview)
    return interview


@router.post("/job-postings", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def create_job_posting(
    payload: JobPostingCreate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    data = payload.model_dump()
    await assert_references_in_tenant(db, user.tenant_id, data)
    posting = JobPosting(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        **data,
    )
    db.add(posting)
    await _audit(db, user, request, "create", "JobPosting", posting.id, data)
    await db.commit()
    await db.refresh(posting)
    return posting


@router.post("/applications/{application_id}/reject", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def reject_application(
    application_id: UUID,
    payload: RequisitionDecisionRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    application = await _get(db, Application, application_id, user)
    application = await recruitment_service.reject_application(
        db, user, application, reason=payload.reason
    )
    await _audit(db, user, request, "reject", "Application", application.id, payload.model_dump())
    await db.commit()
    await db.refresh(application)
    return application


@router.post("/offers/{offer_id}/decline", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def decline_offer(
    offer_id: UUID,
    payload: RequisitionDecisionRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    offer = await recruitment_service.decline_offer(db, user, offer, reason=payload.reason)
    await _audit(db, user, request, "decline", "Offer", offer.id, payload.model_dump())
    await db.commit()
    await db.refresh(offer)
    return offer


@router.post("/requisitions/{requisition_id}/submit", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def submit_requisition(
    requisition_id: UUID,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    requisition = await _get(db, Requisition, requisition_id, user)
    requisition = await recruitment_service.submit_requisition(db, user, requisition)
    await _audit(db, user, request, "submit", "Requisition", requisition.id, {"status": requisition.status})
    await db.commit()
    await db.refresh(requisition)
    return requisition


@router.post("/requisitions/{requisition_id}/decision", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def decide_requisition(
    requisition_id: UUID,
    payload: RequisitionDecisionRequest,
    approve: bool,
    request: Request,
    user: User = Depends(require_recruitment_approve),
    db: AsyncSession = Depends(get_db),
):
    requisition = await _get(db, Requisition, requisition_id, user)
    requisition = await recruitment_service.decide_requisition(
        db, user, requisition, approve=approve, reason=payload.reason
    )
    await _audit(db, user, request, "decision", "Requisition", requisition.id, {"approve": approve})
    await db.commit()
    await db.refresh(requisition)
    return requisition


@router.post("/requisitions/{requisition_id}/publish", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def publish_requisition(
    requisition_id: UUID,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    requisition = await _get(db, Requisition, requisition_id, user)
    requisition = await recruitment_service.publish_requisition(db, user, requisition)
    await _audit(db, user, request, "publish", "Requisition", requisition.id, {"status": requisition.status})
    await db.commit()
    await db.refresh(requisition)
    return requisition


@router.post("/applications/{application_id}/stage", response_model=HRRecordRead, tags=["HR · Recruitment"])
@router.post("/recruitment/applications/{application_id}/stage", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def application_stage(
    application_id: UUID,
    payload: ApplicationStageRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    application = await _get(db, Application, application_id, user)
    application = await recruitment_service.assign_application_stage(db, user, application, payload)
    await _audit(db, user, request, "stage", "Application", application.id, payload.model_dump())
    await db.commit()
    await db.refresh(application)
    return application


@router.post("/interviews/{interview_id}/scorecard", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def interview_scorecard(
    interview_id: UUID,
    payload: InterviewScorecardRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    interview = await _get(db, Interview, interview_id, user)
    interview = await recruitment_service.score_interview(db, user, interview, payload)
    await _audit(db, user, request, "scorecard", "Interview", interview.id, payload.model_dump())
    await db.commit()
    await db.refresh(interview)
    return interview


@router.post("/applications/{application_id}/offers", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def create_offer(
    application_id: UUID,
    payload: OfferCreateRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    application = await _get(db, Application, application_id, user)
    offer = await recruitment_service.create_offer(db, user, application, payload)
    await _audit(db, user, request, "create", "Offer", offer.id, payload.model_dump())
    await db.commit()
    await db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/submit", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def submit_offer(
    offer_id: UUID,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    offer.status = next_state("Offer", offer.status, "submit")
    offer.version += 1
    await _audit(db, user, request, "submit", "Offer", offer.id, {"status": offer.status})
    await db.commit()
    await db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/decision", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def decide_offer(
    offer_id: UUID,
    payload: OfferDecisionRequest,
    approve: bool,
    request: Request,
    user: User = Depends(require_recruitment_approve),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    offer = await recruitment_service.decide_offer(
        db, user, offer, approve=approve, reason=payload.reason
    )
    await _audit(db, user, request, "decision", "Offer", offer.id, {"approve": approve})
    await db.commit()
    await db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/send", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def send_offer(
    offer_id: UUID,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    offer = await recruitment_service.send_offer(db, user, offer)
    await _audit(db, user, request, "send", "Offer", offer.id, {"status": offer.status})
    await db.commit()
    await db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/esign/request", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def request_offer_esign(
    offer_id: UUID,
    payload: OfferEsignRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    offer = await recruitment_service.request_esign(db, user, offer, payload)
    await _audit(
        db,
        user,
        request,
        "request_esign",
        "Offer",
        offer.id,
        {"provider": offer.esign_provider, "reference": offer.esignature_reference},
    )
    await db.commit()
    await db.refresh(offer)
    return offer


@router.post("/recruitment/esign/callback", tags=["HR · Recruitment"])
async def offer_esign_callback(
    payload: OfferEsignCallbackRequest,
    db: AsyncSession = Depends(get_db),
):
    offer = await recruitment_service.handle_esign_callback(db, payload)
    await db.commit()
    await db.refresh(offer)
    return {
        "offer_id": str(offer.id),
        "offer_number": offer.number,
        "reference": offer.esignature_reference,
        "offer_status": offer.status,
        "esign_status": offer.esign_status,
        "esign_completed_at": (
            offer.esign_completed_at.isoformat() if offer.esign_completed_at else None
        ),
        "esign_declined_reason": offer.esign_declined_reason,
    }


@router.post("/offers/{offer_id}/accept", response_model=EmployeeRead, tags=["HR · Recruitment"])
@router.post("/recruitment/offers/{offer_id}/accept", response_model=EmployeeRead, tags=["HR · Recruitment"])
async def accept_offer(
    offer_id: UUID,
    payload: OfferAcceptRequest,
    request: Request,
    user: User = Depends(require_recruitment_approve),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    offer, employee = await recruitment_service.accept_offer(
        db,
        user,
        offer,
        employee_code=payload.employee_code,
        date_of_joining=payload.date_of_joining,
    )
    await leave_service.initialize_balances(db, user, employee)
    await _audit(db, user, request, "accept", "Offer", offer.id, {"employee_id": str(employee.id)})
    await db.commit()
    await publish(
        "employee.onboarded",
        {
            "tenant_id": str(employee.tenant_id) if employee.tenant_id else None,
            "employee_id": str(employee.id),
            "offer_id": str(offer.id),
            "user_id": str(user.id),
            "status": employee.status,
        },
    )
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.post("/notifications", response_model=HRRecordRead, status_code=201, tags=["HR · Recruitment"])
async def send_notification(
    payload: HrNotificationRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    activity = await recruitment_service.record_notification(db, user, payload)
    await _audit(db, user, request, "send", "RecruitmentActivity", activity.id, payload.model_dump())
    await db.commit()
    await db.refresh(activity)
    return activity


@router.get("/ai/signals", response_model=Page[HRRecordRead], tags=["HR · AI"])
async def list_ai_signals(
    page: int = 1,
    size: int = 20,
    review_status: Optional[str] = Query(default=None),
    user: User = Depends(require_ai_signal_read),
    db: AsyncSession = Depends(get_db),
):
    conditions = []
    if review_status:
        conditions.append(AiSignal.review_status == review_status)
    count_stmt = select(func.count()).select_from(AiSignal).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, AiSignal.tenant_id))) or 0)
    stmt = (
        select(AiSignal)
        .where(*conditions)
        .order_by(AiSignal.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, AiSignal.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/ai/signals/generate", tags=["HR · AI"])
async def generate_ai_signals(
    request: Request,
    period: Optional[str] = None,
    signal_type: Optional[str] = None,
    user: User = Depends(require_permissions("hr.ai.signal.read")),
    db: AsyncSession = Depends(get_db),
):
    signals = await ai_service.generate_signals(db, user, period=period, signal_type=signal_type)
    await _audit(db, user, request, "generate", "AiSignal", user.id, {"count": len(signals)})
    await db.commit()
    return [
        {
            "id": str(item.id),
            "subject_type": item.subject_type,
            "subject_id": str(item.subject_id),
            "signal_type": item.signal_type,
            "score": str(item.score) if item.score is not None else None,
            "explanation": item.explanation,
            "review_status": item.review_status,
        }
        for item in signals
    ]


@router.post("/ai/signals/{signal_id}/review", response_model=HRRecordRead, tags=["HR · AI"])
async def review_ai_signal(
    signal_id: UUID,
    payload: AiSignalReviewRequest,
    request: Request,
    user: User = Depends(require_ai_review),
    db: AsyncSession = Depends(get_db),
):
    signal = await _get(db, AiSignal, signal_id, user)
    signal = await ai_service.review_signal(
        db, user, signal, review_status=payload.review_status, notes=payload.notes
    )
    await _audit(db, user, request, "review", "AiSignal", signal.id, payload.model_dump())
    await db.commit()
    await db.refresh(signal)
    return signal


@router.post("/outbox/dispatch", tags=["HR · Integrations"])
async def dispatch_hr_outbox(
    payload: OutboxDispatchRequest,
    user: User = Depends(require_outbox_dispatch),
    db: AsyncSession = Depends(get_db),
):
    result = await dispatch_outbox(
        db,
        limit=payload.limit,
        tenant_id=user.tenant_id if not user.is_superuser else None,
    )
    await db.commit()
    return result


@router.post("/outbox/{event_id}/retry", response_model=HRRecordRead, tags=["HR · Integrations"])
async def retry_hr_outbox_event(
    event_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("hr.outbox.retry")),
    db: AsyncSession = Depends(get_db),
):
    event = await _get(db, HrOutboxEvent, event_id, user)
    if event.status not in ("failed", "dead_letter"):
        raise ConflictError("Only failed or dead-letter HR outbox events can be retried")
    event.status = "pending"
    event.attempts = 0
    event.next_attempt_at = datetime.now(timezone.utc)
    event.last_error = None
    await db.flush()
    await _audit(db, user, request, "retry", "HrOutboxEvent", event.id, {"event_name": event.event_name})
    await db.commit()
    await db.refresh(event)
    return event


require_ess = require_permissions("hr.ess.use")
require_mss = require_permissions("hr.mss.use")


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return '"' + text.replace('"', '""') + '"'


def _csv_response(filename: str, headers: list[str], rows: list[list[Any]]) -> Response:
    lines = [",".join(_csv_cell(item) for item in headers)]
    lines.extend(",".join(_csv_cell(item) for item in row) for row in rows)
    return Response(
        content="\n".join(lines),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


async def _self_employee_optional(db: AsyncSession, user: User) -> Optional[Employee]:
    return await db.scalar(
        select(Employee).where(
            Employee.tenant_id == user.tenant_id,
            Employee.user_id == user.id,
        )
    )


async def _self_employee(db: AsyncSession, user: User) -> Employee:
    employee = await _self_employee_optional(db, user)
    if employee is None:
        raise NotFoundError("No employee profile linked to the current user")
    return employee


async def _manager_team_employees(db: AsyncSession, user: User) -> list[Employee]:
    manager = await _self_employee_optional(db, user)
    if manager is None:
        return []
    return list(
        (
            await db.scalars(
                select(Employee).where(
                    Employee.tenant_id == user.tenant_id,
                    Employee.reporting_manager_id == manager.id,
                )
            )
        ).all()
    )


async def _employee_document_payload(db: AsyncSession, employee_id: UUID, document_id: UUID) -> dict[str, Any]:
    doc = await db.scalar(
        select(EmployeeDocument).where(
            EmployeeDocument.id == document_id,
            EmployeeDocument.employee_id == employee_id,
        )
    )
    if doc is None:
        return {}
    return {
        "document_type": doc.document_type,
        "document_id": str(doc.document_id),
        "status": doc.status,
        "valid_from": doc.valid_from.isoformat() if doc.valid_from else None,
        "valid_to": doc.valid_to.isoformat() if doc.valid_to else None,
    }


async def _create_object_event(
    db: AsyncSession, user: User, event_name: str, entity: str, entity_id: Any, payload: dict[str, Any]
) -> None:
    await enqueue_event(
        db,
        user,
        event_name,
        entity,
        entity_id,
        payload,
        idempotency_key=f"{event_name}:{entity_id}:{secrets.token_hex(4)}",
    )


@router.get("/employees/{employee_id}/movements", response_model=Page[HRRecordRead], tags=["HR · Employees"])
async def list_employee_movements(
    employee_id: UUID,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    await _get(db, Employee, employee_id, user)
    count_stmt = select(func.count()).select_from(EmployeeMovement).where(
        EmployeeMovement.employee_id == employee_id
    )
    total = int((await db.scalar(_scoped(count_stmt, user, EmployeeMovement.tenant_id))) or 0)
    stmt = (
        select(EmployeeMovement)
        .where(EmployeeMovement.employee_id == employee_id)
        .order_by(EmployeeMovement.effective_date.desc(), EmployeeMovement.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, EmployeeMovement.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/employees/{employee_id}/movements", response_model=HRRecordRead, status_code=201, tags=["HR · Employees"])
async def create_employee_movement(
    employee_id: UUID,
    payload: EmployeeMovementCreate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    await assert_period_open(db, employee.tenant_id, payload.effective_date)
    data = payload.model_dump()
    await assert_references_in_tenant(
        db,
        employee.tenant_id,
        {
            "department_id": data.get("to_department_id"),
            "manager_id": data.get("to_manager_id"),
        },
    )
    if payload.to_manager_id == employee.id:
        raise ValidationError("An employee cannot report to themselves")
    if payload.movement_type == "rehire" and employee.status != "exited":
        raise ConflictError("Only exited employees can be rehired")
    movement = EmployeeMovement(
        tenant_id=employee.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        movement_type=payload.movement_type,
        effective_date=payload.effective_date,
        from_department_id=employee.department_id,
        to_department_id=payload.to_department_id,
        from_designation=employee.designation,
        to_designation=payload.to_designation,
        from_grade=employee.grade,
        to_grade=payload.to_grade,
        from_manager_id=employee.reporting_manager_id,
        to_manager_id=payload.to_manager_id,
        old_salary=employee.salary,
        new_salary=payload.new_salary,
        reason=payload.reason,
        notes=payload.notes,
        status="applied" if payload.apply_immediately else "pending",
        approved_by_id=user.id if payload.apply_immediately else None,
    )
    db.add(movement)
    if payload.apply_immediately:
        if payload.movement_type == "rehire":
            previous_status = employee.status
            employee.status = next_state("Employee", employee.status, "rehire")
            employee.date_of_exit = None
            employee.exit_reason = None
            employee.exit_type = None
            await _record_status_history(
                db,
                user,
                employee,
                from_status=previous_status,
                reason=payload.reason or "Rehire",
                effective_date=payload.effective_date,
            )
        if payload.to_department_id is not None:
            employee.department_id = payload.to_department_id
        if payload.to_designation is not None:
            employee.designation = payload.to_designation
        if payload.to_grade is not None:
            employee.grade = payload.to_grade
        if payload.to_manager_id is not None:
            employee.reporting_manager_id = payload.to_manager_id
        if payload.movement_type == "confirmation":
            employee.confirmation_date = payload.effective_date
        if payload.new_salary is not None:
            components = {"BASIC": str(payload.new_salary), "gross_monthly": str(payload.new_salary)}
            structure = SalaryStructure(
                tenant_id=employee.tenant_id,
                created_by_id=user.id,
                employee_id=employee.id,
                effective_from=payload.effective_date,
                currency="INR",
                component_amounts_json=components,
                gross_monthly=payload.new_salary,
                status="draft",
            )
            db.add(structure)
            employee.salary = payload.new_salary
        employee.version += 1
    await _audit(db, user, request, "movement", "Employee", employee.id, data)
    await db.commit()
    await db.refresh(movement)
    return movement


@router.post("/employees/{employee_id}/rehire", response_model=EmployeeRead, tags=["HR · Employees"])
async def rehire_employee(
    employee_id: UUID,
    payload: EmployeeRehireRequest,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    if employee.status != "exited":
        raise ConflictError("Only exited employees can be rehired")
    effective_date = payload.effective_date or date.today()
    await assert_period_open(db, employee.tenant_id, effective_date)
    if payload.department_id is not None:
        await assert_references_in_tenant(db, employee.tenant_id, {"department_id": payload.department_id})
    previous_status = employee.status
    employee.status = next_state("Employee", employee.status, "rehire")
    employee.is_active = True
    employee.date_of_exit = None
    employee.exit_reason = None
    employee.exit_type = None
    if payload.department_id is not None:
        employee.department_id = payload.department_id
    if payload.designation is not None:
        employee.designation = payload.designation
    employee.version += 1
    await _record_status_history(
        db,
        user,
        employee,
        from_status=previous_status,
        reason=payload.reason or "Rehire",
        effective_date=effective_date,
    )
    db.add(
        EmployeeMovement(
            tenant_id=employee.tenant_id,
            created_by_id=user.id,
            employee_id=employee.id,
            movement_type="rehire",
            effective_date=effective_date,
            from_designation=employee.designation,
            to_designation=employee.designation,
            reason=payload.reason,
            status="applied",
            approved_by_id=user.id,
        )
    )
    await _audit(db, user, request, "rehire", "Employee", employee.id, payload.model_dump())
    await _create_object_event(
        db,
        user,
        "employee.rehired",
        "Employee",
        employee.id,
        {"employee_id": str(employee.id), "effective_date": effective_date.isoformat()},
    )
    await db.commit()
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.get("/employees/{employee_id}/documents", response_model=Page[HRRecordRead], tags=["HR · Employees"])
async def list_employee_documents(
    employee_id: UUID,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    await _get(db, Employee, employee_id, user)
    count_stmt = select(func.count()).select_from(EmployeeDocument).where(
        EmployeeDocument.employee_id == employee_id
    )
    total = int((await db.scalar(_scoped(count_stmt, user, EmployeeDocument.tenant_id))) or 0)
    stmt = (
        select(EmployeeDocument)
        .where(EmployeeDocument.employee_id == employee_id)
        .order_by(EmployeeDocument.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, EmployeeDocument.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/employees/{employee_id}/documents", response_model=HRRecordRead, status_code=201, tags=["HR · Employees"])
async def create_employee_document(
    employee_id: UUID,
    payload: EmployeeDocumentCreate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    doc = EmployeeDocument(
        tenant_id=employee.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        document_type=payload.document_type,
        document_id=payload.document_id,
        valid_from=payload.valid_from,
        valid_to=payload.valid_to,
        status="pending",
    )
    db.add(doc)
    await _audit(db, user, request, "create", "EmployeeDocument", employee.id, payload.model_dump())
    await db.commit()
    await db.refresh(doc)
    return doc


@router.post("/employee-documents/{document_id}/verify", response_model=HRRecordRead, tags=["HR · Employees"])
async def verify_employee_document(
    document_id: UUID,
    payload: EmployeeDocumentVerifyRequest,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    doc = await _get(db, EmployeeDocument, document_id, user)
    if doc.status == "rejected":
        raise ConflictError("Rejected documents cannot be re-verified")
    doc.status = payload.status
    doc.verified_by_id = user.id
    await _audit(db, user, request, "verify", "EmployeeDocument", doc.id, payload.model_dump())
    await db.commit()
    await db.refresh(doc)
    return doc


@router.get("/employees/{employee_id}/exit-settlements", response_model=Page[HRRecordRead], tags=["HR · Employees"])
async def list_exit_settlements(
    employee_id: UUID,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    await _get(db, Employee, employee_id, user)
    count_stmt = select(func.count()).select_from(EmployeeExitSettlement).where(
        EmployeeExitSettlement.employee_id == employee_id
    )
    total = int((await db.scalar(_scoped(count_stmt, user, EmployeeExitSettlement.tenant_id))) or 0)
    stmt = (
        select(EmployeeExitSettlement)
        .where(EmployeeExitSettlement.employee_id == employee_id)
        .order_by(EmployeeExitSettlement.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, EmployeeExitSettlement.tenant_id))).all())
    return _page(items, total, page, size)


@router.post("/employees/{employee_id}/exit-settlements", response_model=HRRecordRead, status_code=201, tags=["HR · Employees"])
async def create_exit_settlement(
    employee_id: UUID,
    payload: EmployeeExitSettlementCreate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    if employee.status != "exited":
        raise ConflictError("Exit settlements require an exited employee")
    monthly = Decimal(str(employee.salary or 0))
    days = payload.leave_encashment_days or Decimal("0")
    encashment = (monthly / Decimal("30") * days).quantize(Decimal("0.01"))
    service_days = 0
    if employee.date_of_joining:
        service_days = max((payload.date_of_exit - employee.date_of_joining).days, 0)
    gratuity = Decimal("0")
    if service_days >= 5 * 365:
        years = Decimal(service_days) / Decimal("365")
        gratuity = (monthly * Decimal("15") / Decimal("26") * years).quantize(Decimal("0.01"))
    notice_days = payload.notice_period_days
    if notice_days is None:
        notice_days = employee.notice_period_days
    net = (
        encashment
        + gratuity
        + payload.other_payments
        - payload.other_recoveries
    ).quantize(Decimal("0.01"))
    settlement = EmployeeExitSettlement(
        tenant_id=employee.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        date_of_exit=payload.date_of_exit,
        notice_period_days=notice_days,
        leave_encashment_days=days,
        leave_encashment_amount=encashment,
        gratuity_amount=gratuity,
        notice_recovery=Decimal("0"),
        other_recoveries=payload.other_recoveries,
        other_payments=payload.other_payments,
        net_settlement=net,
        clearance_json=payload.clearance_json,
        notes=payload.notes,
        status="draft",
    )
    db.add(settlement)
    await _audit(db, user, request, "create_settlement", "Employee", employee.id, payload.model_dump())
    await db.commit()
    await db.refresh(settlement)
    return settlement


@router.post("/exit-settlements/{settlement_id}/approve", response_model=HRRecordRead, tags=["HR · Employees"])
async def approve_exit_settlement(
    settlement_id: UUID,
    request: Request,
    payload: Optional[EmployeeExitSettlementActionRequest] = None,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    settlement = await _get(db, EmployeeExitSettlement, settlement_id, user)
    if settlement.status != "draft":
        raise ConflictError("Only draft exit settlements can be approved")
    settlement.status = "approved"
    settlement.approved_by_id = user.id
    settlement.approved_at = datetime.now(timezone.utc)
    if payload and payload.notes:
        settlement.notes = payload.notes
    await _audit(db, user, request, "approve", "EmployeeExitSettlement", settlement.id, {})
    await db.commit()
    await db.refresh(settlement)
    return settlement


@router.post("/exit-settlements/{settlement_id}/pay", response_model=HRRecordRead, tags=["HR · Employees"])
async def pay_exit_settlement(
    settlement_id: UUID,
    request: Request,
    payload: Optional[EmployeeExitSettlementActionRequest] = None,
    user: User = Depends(require_payroll_pay),
    db: AsyncSession = Depends(get_db),
):
    settlement = await _get(db, EmployeeExitSettlement, settlement_id, user)
    if settlement.status != "approved":
        raise ConflictError("Only approved exit settlements can be paid")
    if payload is None or not payload.payment_reference:
        raise ValidationError("payment_reference is required")
    settlement.status = "paid"
    settlement.paid_at = datetime.now(timezone.utc)
    settlement.payment_reference = payload.payment_reference
    await _audit(db, user, request, "pay", "EmployeeExitSettlement", settlement.id, payload.model_dump())
    await db.commit()
    await db.refresh(settlement)
    return settlement


_PROVISION_BLOCKED_ROLE_SLUGS = {"superadmin", "tenant_admin"}


def _provisionable_roles_stmt(user: User):
    from sqlalchemy import or_

    return (
        select(Role)
        .where(
            Role.is_active.is_(True),
            Role.slug.notin_(_PROVISION_BLOCKED_ROLE_SLUGS),
            or_(Role.tenant_id.is_(None), Role.tenant_id == user.tenant_id),
        )
        .order_by(Role.name)
    )


async def _resolve_provision_role(
    db: AsyncSession, user: User, role_id: Optional[UUID], employee: Employee
) -> Role:
    if role_id is not None:
        role = await db.get(Role, role_id)
        if (
            role is None
            or not role.is_active
            or role.tenant_id not in (None, employee.tenant_id)
        ):
            raise ValidationError("role_id does not belong to this tenant")
        if role.slug in _PROVISION_BLOCKED_ROLE_SLUGS and not user.is_superuser:
            raise ForbiddenError("This role cannot be assigned during employee provisioning")
        return role
    role = await db.scalar(
        select(Role).where(
            Role.slug == "team_member",
            Role.tenant_id.is_(None),
            Role.is_active.is_(True),
        )
    )
    if role is None:
        raise ValidationError("Default team_member role is not configured")
    return role


@router.get("/provisionable-roles", tags=["HR · Employees"])
async def list_provisionable_roles(
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    roles = list((await db.scalars(_provisionable_roles_stmt(user))).all())
    return [
        {
            "id": str(role.id),
            "name": role.name,
            "slug": role.slug,
            "description": role.description,
        }
        for role in roles
    ]


@router.post("/employees/{employee_id}/provision-user", tags=["HR · Employees"])
async def provision_employee_user(
    employee_id: UUID,
    request: Request,
    payload: EmployeeProvisionUserRequest,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    if employee.user_id is not None:
        raise ConflictError("Employee already has a linked user")
    email = (payload.email or employee.email or "").strip().lower()
    if not email:
        raise ValidationError("Employee email is required for provisioning")
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise ConflictError("A user with this email already exists")
    role = await _resolve_provision_role(db, user, payload.role_id, employee)
    full_name = f"{employee.first_name} {employee.last_name}".strip()
    for _ in range(5):
        temporary_password = f"Ht{secrets.token_urlsafe(12)}!9aA"
        try:
            validate_password_policy(temporary_password, email=email, full_name=full_name)
            break
        except ValidationError:
            continue
    else:
        raise ValidationError("Could not generate a compliant temporary password")
    provisioned = User(
        tenant_id=employee.tenant_id,
        email=email,
        full_name=full_name,
        phone=employee.phone,
        hashed_password=hash_password(temporary_password),
        is_active=True,
        is_verified=True,
        menu_keys=normalize_menu_keys(payload.menu_keys),
    )
    provisioned.roles = [role]
    db.add(provisioned)
    await db.flush()
    employee.user_id = provisioned.id
    employee.version += 1
    await _audit(
        db,
        user,
        request,
        "provision_user",
        "Employee",
        employee.id,
        {"user_id": str(provisioned.id), "email": email, "role_slug": role.slug, "menu_keys": provisioned.menu_keys},
    )
    await db.commit()
    return {
        "employee_id": str(employee.id),
        "user_id": str(provisioned.id),
        "email": provisioned.email,
        "role_id": str(role.id),
        "role_slug": role.slug,
        "role_name": role.name,
        "menu_keys": provisioned.menu_keys,
        "temporary_password": temporary_password,
        "status": "provisioned",
    }


@router.get("/shifts", response_model=Page[HRRecordRead], tags=["HR · Attendance"])
async def list_shifts(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    count_stmt = _scoped(select(func.count()).select_from(Shift), user, Shift.tenant_id)
    total = int((await db.scalar(count_stmt)) or 0)
    stmt = (
        _scoped(select(Shift), user, Shift.tenant_id)
        .order_by(Shift.code)
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.post("/shifts", response_model=HRRecordRead, status_code=201, tags=["HR · Attendance"])
async def create_shift(
    payload: ShiftCreate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    existing = await db.scalar(
        select(Shift).where(Shift.tenant_id == user.tenant_id, Shift.code == payload.code)
    )
    if existing is not None:
        raise ConflictError("Shift code already exists")
    shift = Shift(tenant_id=user.tenant_id, created_by_id=user.id, **payload.model_dump())
    db.add(shift)
    await _audit(db, user, request, "create", "Shift", shift.id, payload.model_dump())
    await db.commit()
    await db.refresh(shift)
    return shift


@router.patch("/shifts/{shift_id}", response_model=HRRecordRead, tags=["HR · Attendance"])
async def update_shift(
    shift_id: UUID,
    payload: ShiftUpdate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    shift = await _get(db, Shift, shift_id, user)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(shift, field, value)
    if shift.start_time == shift.end_time:
        raise ValidationError("Shift start_time and end_time must differ")
    shift.version += 1
    await _audit(db, user, request, "update", "Shift", shift.id, changes)
    await db.commit()
    await db.refresh(shift)
    return shift


@router.get("/holidays", response_model=Page[HRRecordRead], tags=["HR · Attendance"])
async def list_holidays(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    year: Optional[int] = Query(default=None, ge=2000, le=2200),
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Holiday)
    count_stmt = select(func.count()).select_from(Holiday)
    if year is not None:
        stmt = stmt.where(func.extract("year", Holiday.holiday_date) == year)
        count_stmt = count_stmt.where(func.extract("year", Holiday.holiday_date) == year)
    total = int((await db.scalar(_scoped(count_stmt, user, Holiday.tenant_id))) or 0)
    stmt = (
        _scoped(stmt, user, Holiday.tenant_id)
        .order_by(Holiday.holiday_date)
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.post("/holidays", response_model=HRRecordRead, status_code=201, tags=["HR · Attendance"])
async def create_holiday(
    payload: HolidayCreate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    existing = await db.scalar(
        select(Holiday).where(
            Holiday.tenant_id == user.tenant_id,
            Holiday.holiday_date == payload.holiday_date,
            Holiday.location == payload.location,
        )
    )
    if existing is not None:
        raise ConflictError("Holiday already exists for this date and location")
    holiday = Holiday(tenant_id=user.tenant_id, created_by_id=user.id, **payload.model_dump())
    db.add(holiday)
    await _audit(db, user, request, "create", "Holiday", holiday.id, payload.model_dump())
    await db.commit()
    await db.refresh(holiday)
    return holiday


@router.patch("/holidays/{holiday_id}", response_model=HRRecordRead, tags=["HR · Attendance"])
async def update_holiday(
    holiday_id: UUID,
    payload: HolidayUpdate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    holiday = await _get(db, Holiday, holiday_id, user)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(holiday, field, value)
    await _audit(db, user, request, "update", "Holiday", holiday.id, changes)
    await db.commit()
    await db.refresh(holiday)
    return holiday


@router.get("/attendance/rosters", response_model=Page[HRRecordRead], tags=["HR · Attendance"])
async def list_rosters(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=500),
    employee_id: Optional[UUID] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    conditions = []
    if employee_id:
        conditions.append(EmployeeRoster.employee_id == employee_id)
    if start_date:
        conditions.append(EmployeeRoster.work_date >= start_date)
    if end_date:
        conditions.append(EmployeeRoster.work_date <= end_date)
    count_stmt = select(func.count()).select_from(EmployeeRoster).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, EmployeeRoster.tenant_id))) or 0)
    stmt = (
        _scoped(select(EmployeeRoster).where(*conditions), user, EmployeeRoster.tenant_id)
        .order_by(EmployeeRoster.work_date)
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.post("/attendance/rosters", response_model=HRRecordRead, status_code=201, tags=["HR · Attendance"])
async def upsert_roster_entry(
    payload: RosterEntryCreate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    await assert_references_in_tenant(
        db,
        user.tenant_id,
        {"employee_id": payload.employee_id},
    )
    if payload.shift_id is not None:
        shift = await db.scalar(
            select(Shift).where(Shift.id == payload.shift_id, Shift.tenant_id == user.tenant_id)
        )
        if shift is None:
            raise ValidationError("shift_id does not belong to this tenant")
    await assert_period_open(db, user.tenant_id, payload.work_date)
    existing = await db.scalar(
        select(EmployeeRoster).where(
            EmployeeRoster.tenant_id == user.tenant_id,
            EmployeeRoster.employee_id == payload.employee_id,
            EmployeeRoster.work_date == payload.work_date,
        )
    )
    data = payload.model_dump()
    if existing is None:
        existing = EmployeeRoster(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            **data,
        )
        db.add(existing)
    else:
        for field, value in data.items():
            setattr(existing, field, value)
    await _audit(db, user, request, "roster", "EmployeeRoster", existing.id, data)
    await db.commit()
    await db.refresh(existing)
    return existing


@router.get("/attendance/comp-off-credits", response_model=Page[HRRecordRead], tags=["HR · Attendance"])
async def list_comp_off_credits(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    employee_id: Optional[UUID] = None,
    user: User = Depends(require_attendance_read),
    db: AsyncSession = Depends(get_db),
):
    conditions = []
    if employee_id:
        conditions.append(CompOffCredit.employee_id == employee_id)
    count_stmt = select(func.count()).select_from(CompOffCredit).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, CompOffCredit.tenant_id))) or 0)
    stmt = (
        _scoped(select(CompOffCredit).where(*conditions), user, CompOffCredit.tenant_id)
        .order_by(CompOffCredit.worked_date.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.post("/attendance/comp-off-credits", response_model=HRRecordRead, status_code=201, tags=["HR · Attendance"])
async def create_comp_off_credit(
    payload: CompOffCreditCreate,
    request: Request,
    user: User = Depends(require_attendance_write),
    db: AsyncSession = Depends(get_db),
):
    await assert_references_in_tenant(db, user.tenant_id, {"employee_id": payload.employee_id})
    existing = await db.scalar(
        select(CompOffCredit).where(
            CompOffCredit.tenant_id == user.tenant_id,
            CompOffCredit.employee_id == payload.employee_id,
            CompOffCredit.worked_date == payload.worked_date,
            CompOffCredit.status == "approved",
        )
    )
    if existing is not None:
        raise ConflictError("Comp-off credit already exists for this work date")
    days = (Decimal(payload.overtime_minutes) / Decimal("480")).quantize(Decimal("0.01"))
    credit = CompOffCredit(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        employee_id=payload.employee_id,
        worked_date=payload.worked_date,
        overtime_minutes=payload.overtime_minutes,
        days=days,
        expires_on=payload.expires_on,
        status="approved",
        notes=payload.notes,
        approved_by_id=user.id,
    )
    db.add(credit)
    fy = leave_service.financial_year(payload.worked_date)
    await leave_service.add_ledger(
        db,
        user.tenant_id,
        payload.employee_id,
        "comp_off",
        fy,
        "adjustment",
        days,
        reference_type="CompOffCredit",
        notes=f"Comp-off for {payload.worked_date.isoformat()}",
    )
    await _audit(db, user, request, "create", "CompOffCredit", credit.id, payload.model_dump())
    await db.commit()
    await db.refresh(credit)
    return credit


@router.post("/attendance/regularize", response_model=HRRecordRead, tags=["HR · Attendance"])
async def regularize_attendance(
    payload: AttendanceRegularizeRequest,
    request: Request,
    user: User = Depends(require_attendance_reconcile),
    db: AsyncSession = Depends(get_db),
):
    exception = await _get(db, AttendanceException, payload.exception_id, user)
    if exception.resolution_status != "open":
        raise ConflictError("Attendance exception is already resolved")
    await assert_period_open(db, exception.tenant_id, exception.work_date)
    summary = None
    if exception.attendance_id is not None:
        summary = await db.get(Attendance, exception.attendance_id)
    if summary is None:
        summary = await db.scalar(
            select(Attendance).where(
                Attendance.tenant_id == exception.tenant_id,
                Attendance.employee_id == exception.employee_id,
                Attendance.work_date == exception.work_date,
            )
        )
    if summary is None:
        summary = Attendance(
            tenant_id=exception.tenant_id,
            created_by_id=user.id,
            employee_id=exception.employee_id,
            work_date=exception.work_date,
            source="regularization",
        )
        db.add(summary)
        await db.flush()
    summary.status = payload.status
    summary.check_in = payload.check_in or summary.check_in
    summary.check_out = payload.check_out or summary.check_out
    summary.regularization_reason = payload.reason
    summary.regularized_by_id = user.id
    summary.regularized_at = datetime.now(timezone.utc)
    summary.version = (summary.version or 0) + 1
    exception.resolution_status = "resolved"
    exception.resolution_notes = payload.reason
    exception.resolved_by_id = user.id
    exception.resolved_at = datetime.now(timezone.utc)
    await _audit(db, user, request, "regularize", "Attendance", summary.id, payload.model_dump())
    await db.commit()
    await db.refresh(summary)
    return summary


@router.get("/leave-calendar", tags=["HR · Leave"])
async def leave_calendar(
    start_date: date,
    end_date: date,
    employee_id: Optional[UUID] = None,
    department_id: Optional[UUID] = None,
    user: User = Depends(require_leave_balance_read),
    db: AsyncSession = Depends(get_db),
):
    if end_date < start_date:
        raise ValidationError("end_date must not precede start_date")
    stmt = select(LeaveRequest).where(
        LeaveRequest.start_date <= end_date,
        LeaveRequest.end_date >= start_date,
        LeaveRequest.status.in_(("pending", "approved", "consumed")),
    )
    if employee_id:
        stmt = stmt.where(LeaveRequest.employee_id == employee_id)
    if department_id:
        stmt = stmt.join(Employee, Employee.id == LeaveRequest.employee_id).where(
            Employee.department_id == department_id
        )
    rows = list((await db.scalars(_scoped(stmt, user, LeaveRequest.tenant_id))).all())
    employees = {
        row.id: row
        for row in (
            await db.scalars(
                select(Employee).where(
                    Employee.id.in_({row.employee_id for row in rows} or {UUID(int=0)})
                )
            )
        ).all()
    }
    leaves = [
        {
            "id": str(row.id),
            "employee_id": str(row.employee_id),
            "employee_name": f"{employees[row.employee_id].first_name} {employees[row.employee_id].last_name}".strip()
            if row.employee_id in employees
            else None,
            "leave_type": row.leave_type,
            "start_date": row.start_date.isoformat(),
            "end_date": row.end_date.isoformat(),
            "days": str(row.days),
            "status": row.status,
            "is_half_day": row.is_half_day,
        }
        for row in rows
    ]
    holiday_stmt = select(Holiday).where(
        Holiday.holiday_date >= start_date,
        Holiday.holiday_date <= end_date,
        Holiday.active.is_(True),
    )
    holidays = [
        {
            "id": str(row.id),
            "name": row.name,
            "holiday_date": row.holiday_date.isoformat(),
            "location": row.location,
            "is_optional": row.is_optional,
        }
        for row in (await db.scalars(_scoped(holiday_stmt, user, Holiday.tenant_id))).all()
    ]
    return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(), "leaves": leaves, "holidays": holidays}


@router.post("/leave-encashments", response_model=HRRecordRead, status_code=201, tags=["HR · Leave"])
async def create_leave_encashment(
    payload: LeaveEncashmentRequest,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, payload.employee_id, user)
    policies = list(
        (
            await db.scalars(
                select(LeavePolicy)
                .where(
                    LeavePolicy.tenant_id == employee.tenant_id,
                    LeavePolicy.leave_type == payload.leave_type,
                    LeavePolicy.status == "active",
                )
                .order_by(LeavePolicy.created_at.desc())
            )
        ).all()
    )
    policy = next((row for row in policies if row.encashment_allowed), None)
    if not policies:
        raise ValidationError("No active leave policy for this leave type")
    if policy is None:
        raise ConflictError("Encashment is not allowed for this leave policy")
    balance = await leave_service.get_balance(
        db, employee.tenant_id, employee.id, payload.leave_type, payload.financial_year
    )
    if payload.days > balance.available:
        raise ConflictError("Insufficient leave balance for encashment")
    await leave_service.add_ledger(
        db,
        employee.tenant_id,
        employee.id,
        payload.leave_type,
        payload.financial_year,
        "encashment",
        payload.days,
        reference_type="LeaveEncashment",
        notes=payload.notes or "Leave encashment",
    )
    await _audit(db, user, request, "encashment", "LeaveBalance", balance.id, payload.model_dump())
    await db.commit()
    await db.refresh(balance)
    return balance


@router.post("/leave-carry-forward", response_model=HRRecordRead, tags=["HR · Leave"])
async def carry_forward_leave(
    payload: LeaveCarryForwardRequest,
    request: Request,
    user: User = Depends(require_leave_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, payload.employee_id, user)
    policy = await db.scalar(
        select(LeavePolicy)
        .where(
            LeavePolicy.tenant_id == employee.tenant_id,
            LeavePolicy.leave_type == payload.leave_type,
            LeavePolicy.status == "active",
        )
        .order_by(LeavePolicy.created_at.desc())
    )
    if policy is None:
        raise ValidationError("No active leave policy for this leave type")
    source = await leave_service.get_balance(
        db, employee.tenant_id, employee.id, payload.leave_type, payload.from_financial_year
    )
    limit = Decimal(str(policy.carry_forward_limit or 0))
    eligible = min(source.available, limit)
    days = payload.days if payload.days is not None else eligible
    if days <= 0:
        raise ValidationError("No eligible leave balance to carry forward")
    if days > eligible:
        raise ConflictError("Carry-forward days exceed available or policy limit")
    await leave_service.add_ledger(
        db,
        employee.tenant_id,
        employee.id,
        payload.leave_type,
        payload.from_financial_year,
        "adjustment",
        -days,
        reference_type="LeaveCarryForward",
        notes=payload.notes or f"Carry forward to {payload.to_financial_year}",
    )
    await leave_service.add_ledger(
        db,
        employee.tenant_id,
        employee.id,
        payload.leave_type,
        payload.to_financial_year,
        "adjustment",
        days,
        reference_type="LeaveCarryForward",
        notes=payload.notes or f"Carry forward from {payload.from_financial_year}",
    )
    target = await leave_service.get_balance(
        db, employee.tenant_id, employee.id, payload.leave_type, payload.to_financial_year
    )
    await _audit(db, user, request, "carry_forward", "LeaveBalance", source.id, payload.model_dump())
    await db.commit()
    await db.refresh(target)
    return target

async def _payslips_for_run(db: AsyncSession, run: PayrollRun) -> list[Payslip]:
    return list(
        (
            await db.scalars(
                select(Payslip)
                .where(Payslip.payroll_run_id == run.id, Payslip.status != "void")
                .order_by(Payslip.payslip_number)
            )
        ).all()
    )


async def _employees_by_id(db: AsyncSession, ids: set[UUID]) -> dict[UUID, Employee]:
    if not ids:
        return {}
    rows = list((await db.scalars(select(Employee).where(Employee.id.in_(ids)))).all())
    return {row.id: row for row in rows}


def _payslip_detail(payslip: Payslip, employee: Employee | None) -> dict[str, Any]:
    return {
        "id": str(payslip.id),
        "payslip_number": payslip.payslip_number,
        "payroll_run_id": str(payslip.payroll_run_id),
        "employee_id": str(payslip.employee_id),
        "employee": {
            "employee_code": employee.employee_code if employee else None,
            "name": f"{employee.first_name} {employee.last_name}".strip() if employee else None,
            "department_id": str(employee.department_id) if employee and employee.department_id else None,
            "designation": employee.designation if employee else None,
            "work_location": employee.work_location if employee else None,
            "legal_entity": employee.legal_entity if employee else None,
            "cost_center_code": employee.cost_center_code if employee else None,
        }
        if employee
        else None,
        "status": payslip.status,
        "currency": payslip.currency,
        "cost_center_code": payslip.cost_center_code,
        "gross": str(payslip.gross),
        "pf": str(payslip.pf),
        "esi": str(payslip.esi),
        "tds": str(payslip.tds),
        "other_deductions": str(payslip.other_deductions),
        "total_employee_deductions": str(payslip.total_employee_deductions),
        "net_payable": str(payslip.net_payable),
        "employer_cost": str(payslip.employer_cost),
        "earnings": payslip.earnings_json or {},
        "employee_deductions": payslip.employee_deductions_json or {},
        "employer_contributions": payslip.employer_contributions_json or {},
        "rule_snapshot": payslip.rule_snapshot_json or {},
        "paid_at": payslip.paid_at.isoformat() if payslip.paid_at else None,
        "payment_reference": payslip.payment_reference,
        "notes": payslip.notes,
    }


@router.get("/payroll-runs/{run_id}/bank-export", tags=["HR · Payroll"])
async def payroll_bank_export(
    run_id: UUID,
    user: User = Depends(require_payroll_read),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    payslips = await _payslips_for_run(db, run)
    employees = await _employees_by_id(db, {row.employee_id for row in payslips})
    rows: list[list[Any]] = []
    total = Decimal("0")
    for slip in payslips:
        employee = employees.get(slip.employee_id)
        serialized = serialize_employee(employee, user) if employee else {}
        amount = slip.net if slip.status == "paid" else slip.net_payable
        total += money(amount)
        rows.append(
            [
                employee.employee_code if employee else "",
                serialized.get("first_name", ""),
                serialized.get("last_name", ""),
                serialized.get("bank_account") or "",
                serialized.get("uan_number") or "",
                slip.payslip_number,
                slip.currency,
                str(money(amount)),
                slip.status,
                slip.payment_reference or "",
            ]
        )
    rows.append(["", "", "", "", "", "", "TOTAL", str(money(total)), "", ""])
    return _csv_response(
        f"payroll-{run.period}-bank-export.csv",
        [
            "employee_code",
            "first_name",
            "last_name",
            "bank_account",
            "uan_number",
            "payslip_number",
            "currency",
            "net_amount",
            "status",
            "payment_reference",
        ],
        rows,
    )


@router.get("/payroll-runs/{run_id}/remittance", tags=["HR · Payroll"])
async def payroll_remittance(
    run_id: UUID,
    user: User = Depends(require_payroll_read),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    payslips = await _payslips_for_run(db, run)
    remittance = {
        "pf_employee": Decimal("0"),
        "esi_employee": Decimal("0"),
        "professional_tax": Decimal("0"),
        "tds": Decimal("0"),
        "other_deductions": Decimal("0"),
        "pf_employer": Decimal("0"),
        "esi_employer": Decimal("0"),
        "total_employee_deductions": Decimal("0"),
        "net_payable": Decimal("0"),
        "employer_cost": Decimal("0"),
    }
    for slip in payslips:
        remittance["pf_employee"] += money(slip.pf)
        remittance["esi_employee"] += money(slip.esi)
        remittance["professional_tax"] += money(slip.other_deductions)
        remittance["tds"] += money(slip.tds)
        remittance["total_employee_deductions"] += money(slip.total_employee_deductions)
        remittance["net_payable"] += money(slip.net_payable)
        remittance["employer_cost"] += money(slip.employer_cost)
        contributions = slip.employer_contributions_json or {}
        remittance["pf_employer"] += money(
            contributions.get("pf_employer", contributions.get("employer_pf", 0))
        )
        remittance["esi_employer"] += money(
            contributions.get("esi_employer", contributions.get("employer_esi", 0))
        )
    return {
        "payroll_run_id": str(run.id),
        "period": run.period,
        "status": run.status,
        "employee_count": len(payslips),
        "currency": payslips[0].currency if payslips else "INR",
        "remittance": {key: str(money(value)) for key, value in remittance.items()},
    }


@router.get("/payroll-runs/{run_id}/cost-center-allocation", tags=["HR · Payroll"])
async def payroll_cost_center_allocation(
    run_id: UUID,
    user: User = Depends(require_payroll_read),
    db: AsyncSession = Depends(get_db),
):
    run = await _get(db, PayrollRun, run_id, user)
    payslips = await _payslips_for_run(db, run)
    employees = await _employees_by_id(db, {row.employee_id for row in payslips})
    buckets: dict[str, dict[str, Any]] = {}
    for slip in payslips:
        employee = employees.get(slip.employee_id)
        code = slip.cost_center_code or (employee.cost_center_code if employee else None) or "UNALLOCATED"
        bucket = buckets.setdefault(
            code,
            {
                "cost_center_code": code,
                "employee_count": 0,
                "gross": Decimal("0"),
                "deductions": Decimal("0"),
                "net_payable": Decimal("0"),
                "employer_cost": Decimal("0"),
            },
        )
        bucket["employee_count"] += 1
        bucket["gross"] += money(slip.gross)
        bucket["deductions"] += money(slip.total_employee_deductions)
        bucket["net_payable"] += money(slip.net_payable)
        bucket["employer_cost"] += money(slip.employer_cost)
    allocations = [
        {
            **bucket,
            "gross": str(money(bucket["gross"])),
            "deductions": str(money(bucket["deductions"])),
            "net_payable": str(money(bucket["net_payable"])),
            "employer_cost": str(money(bucket["employer_cost"])),
        }
        for _, bucket in sorted(buckets.items())
    ]
    return {
        "payroll_run_id": str(run.id),
        "period": run.period,
        "allocations": allocations,
        "total_net_payable": str(money(run.total_net or 0)),
    }


@router.get("/payslips/{payslip_id}/detail", tags=["HR · Payroll"])
async def payslip_detail(
    payslip_id: UUID,
    user: User = Depends(require_payslip_read),
    db: AsyncSession = Depends(get_db),
):
    payslip = await _get(db, Payslip, payslip_id, user)
    employee = await db.get(Employee, payslip.employee_id)
    run = await db.get(PayrollRun, payslip.payroll_run_id)
    return {
        "payslip": _payslip_detail(payslip, employee),
        "period": run.period if run else None,
        "run_status": run.status if run else None,
    }


def _payslip_csv(payslip: Payslip, employee: Employee | None) -> Response:
    detail = _payslip_detail(payslip, employee)
    rows: list[list[Any]] = [
        ["Payslip Number", payslip.payslip_number],
        ["Employee Code", detail["employee"]["employee_code"] if detail["employee"] else ""],
        ["Employee Name", detail["employee"]["name"] if detail["employee"] else ""],
        ["Status", payslip.status],
        ["Currency", payslip.currency],
        ["Cost Center", payslip.cost_center_code or ""],
        ["Gross", detail["gross"]],
        ["Total Deductions", detail["total_employee_deductions"]],
        ["Net Payable", detail["net_payable"]],
        ["Employer Cost", detail["employer_cost"]],
    ]
    for section in ("earnings", "employee_deductions", "employer_contributions"):
        for key, value in (detail.get(section) or {}).items():
            rows.append([f"{section}.{key}", value])
    return _csv_response(f"payslip-{payslip.payslip_number}.csv", ["field", "value"], rows)


@router.get("/payslips/{payslip_id}/export", tags=["HR · Payroll"])
async def export_payslip(
    payslip_id: UUID,
    user: User = Depends(require_payslip_read),
    db: AsyncSession = Depends(get_db),
):
    payslip = await _get(db, Payslip, payslip_id, user)
    employee = await db.get(Employee, payslip.employee_id)
    return _payslip_csv(payslip, employee)


@router.get("/statutory/registers/{register_type}", tags=["HR · Compliance"])
async def statutory_register(
    register_type: str,
    period: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    user: User = Depends(require_compliance_read),
    db: AsyncSession = Depends(get_db),
):
    if register_type not in ("pf", "esi", "pt", "tds"):
        raise ValidationError("Unsupported statutory register type")
    rows = list(
        (
            await db.scalars(
                _scoped(
                    select(Payslip)
                    .join(PayrollRun, PayrollRun.id == Payslip.payroll_run_id)
                    .where(
                        PayrollRun.period == period,
                        Payslip.status != "void",
                    ),
                    user,
                    Payslip.tenant_id,
                )
            )
        ).all()
    )
    employees = await _employees_by_id(db, {row.employee_id for row in rows})
    items: list[dict[str, Any]] = []
    total = Decimal("0")
    for slip in rows:
        employee = employees.get(slip.employee_id)
        if register_type == "pf":
            employee_amount = money(slip.pf)
            contributions = slip.employer_contributions_json or {}
            employer_amount = money(
                contributions.get("pf_employer", contributions.get("employer_pf", 0))
            )
        elif register_type == "esi":
            employee_amount = money(slip.esi)
            contributions = slip.employer_contributions_json or {}
            employer_amount = money(
                contributions.get("esi_employer", contributions.get("employer_esi", 0))
            )
        elif register_type == "pt":
            employee_amount = money(slip.other_deductions)
            employer_amount = Decimal("0")
        else:
            employee_amount = money(slip.tds)
            employer_amount = Decimal("0")
        total += employee_amount + employer_amount
        items.append(
            {
                "payslip_id": str(slip.id),
                "payslip_number": slip.payslip_number,
                "employee_id": str(slip.employee_id),
                "employee_code": employee.employee_code if employee else None,
                "employee_name": f"{employee.first_name} {employee.last_name}".strip()
                if employee
                else None,
                "gross": str(money(slip.gross)),
                "employee_amount": str(employee_amount),
                "employer_amount": str(employer_amount),
                "status": slip.status,
            }
        )
    return {
        "register_type": register_type,
        "period": period,
        "rows": items,
        "totals": {
            "employee_amount": str(
                money(sum(Decimal(item["employee_amount"]) for item in items))
            ),
            "employer_amount": str(
                money(sum(Decimal(item["employer_amount"]) for item in items))
            ),
            "total": str(money(total)),
        },
    }


def _fy_periods(financial_year: str) -> tuple[str, str]:
    try:
        start_year = int(financial_year.split("-")[0])
    except (ValueError, IndexError):
        raise ValidationError("financial_year must use format YYYY-YY")
    return f"{start_year}-04", f"{start_year + 1}-03"


async def _annual_payslips(
    db: AsyncSession, user: User, employee_id: UUID, financial_year: str
) -> list[Payslip]:
    start_period, end_period = _fy_periods(financial_year)
    return list(
        (
            await db.scalars(
                _scoped(
                    select(Payslip)
                    .join(PayrollRun, PayrollRun.id == Payslip.payroll_run_id)
                    .where(
                        Payslip.employee_id == employee_id,
                        Payslip.status != "void",
                        PayrollRun.period >= start_period,
                        PayrollRun.period <= end_period,
                    )
                    .order_by(PayrollRun.period),
                    user,
                    Payslip.tenant_id,
                )
            )
        ).all()
    )


@router.get("/compliance/form16/{employee_id}/{financial_year}", tags=["HR · Compliance"])
async def form16_summary(
    employee_id: UUID,
    financial_year: str,
    user: User = Depends(require_compliance_read),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    payslips = await _annual_payslips(db, user, employee.id, financial_year)
    gross = sum((money(row.gross) for row in payslips), Decimal("0"))
    tds = sum((money(row.tds) for row in payslips), Decimal("0"))
    pf = sum((money(row.pf) for row in payslips), Decimal("0"))
    esi = sum((money(row.esi) for row in payslips), Decimal("0"))
    net = sum((money(row.net_payable) for row in payslips), Decimal("0"))
    return {
        "employee_id": str(employee.id),
        "employee_code": employee.employee_code,
        "employee_name": f"{employee.first_name} {employee.last_name}".strip(),
        "pan_number": serialize_employee(employee, user).get("pan_number"),
        "financial_year": financial_year,
        "regime": employee.tax_regime,
        "payslip_count": len(payslips),
        "gross": str(money(gross)),
        "tds": str(money(tds)),
        "pf_employee": str(money(pf)),
        "esi_employee": str(money(esi)),
        "net_payable": str(money(net)),
        "payslips": [
            {
                "id": str(row.id),
                "payslip_number": row.payslip_number,
                "gross": str(money(row.gross)),
                "tds": str(money(row.tds)),
                "net_payable": str(money(row.net_payable)),
            }
            for row in payslips
        ],
    }


@router.get("/statutory/gratuity/{employee_id}", tags=["HR · Compliance"])
async def gratuity_summary(
    employee_id: UUID,
    as_of: Optional[date] = None,
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    on_date = as_of or date.today()
    joining = employee.date_of_joining
    service_days = max((on_date - joining).days, 0) if joining else 0
    years = Decimal(service_days) / Decimal("365")
    eligible = service_days >= 5 * 365
    monthly = Decimal(str(employee.salary or 0))
    amount = (
        (monthly * Decimal("15") / Decimal("26") * years).quantize(Decimal("0.01"))
        if eligible
        else Decimal("0")
    )
    return {
        "employee_id": str(employee.id),
        "employee_code": employee.employee_code,
        "as_of": on_date.isoformat(),
        "date_of_joining": joining.isoformat() if joining else None,
        "service_years": str(years.quantize(Decimal("0.01"))),
        "eligible": eligible,
        "monthly_salary": str(money(monthly)),
        "gratuity_amount": str(money(amount)),
    }


@router.post("/job-postings/{posting_id}/publish", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def publish_job_posting(
    posting_id: UUID,
    request: Request,
    payload: Optional[JobPostingPublishRequest] = None,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    posting = await _get(db, JobPosting, posting_id, user)
    if posting.status == "published":
        return posting
    if posting.status not in ("draft", "approved"):
        raise ConflictError("Only draft job postings can be published")
    requisition = await _get(db, Requisition, posting.requisition_id, user)
    if requisition.status == "approved":
        requisition.status = next_state("Requisition", requisition.status, "publish")
        requisition.version += 1
    elif requisition.status not in ("published", "on_hold"):
        raise ConflictError("Job postings require an approved requisition")
    data = payload.model_dump(exclude_unset=True) if payload else {}
    if data.get("channels_json") is not None:
        posting.channels_json = data["channels_json"]
    if data.get("closes_at") is not None:
        closing = data["closes_at"]
        if closing.tzinfo is None:
            closing = closing.replace(tzinfo=timezone.utc)
        if closing <= datetime.now(timezone.utc):
            raise ValidationError("closes_at must be in the future")
        posting.closes_at = closing
    if data.get("slug"):
        posting.slug = data["slug"]
    if not posting.slug:
        base = "".join(ch if ch.isalnum() else "-" for ch in posting.title.lower()).strip("-")
        posting.slug = f"{base or 'job'}-{str(posting.id)[:8]}"
    existing_slug = await db.scalar(
        select(JobPosting.id).where(
            JobPosting.tenant_id == posting.tenant_id,
            JobPosting.slug == posting.slug,
            JobPosting.id != posting.id,
        )
    )
    if existing_slug is not None:
        raise ConflictError("Job posting slug already exists")
    if posting.location is None:
        posting.location = requisition.location
    if posting.job_type is None:
        posting.job_type = requisition.job_type
    posting.status = "published"
    posting.published_at = datetime.now(timezone.utc)
    await _audit(db, user, request, "publish", "JobPosting", posting.id, {"slug": posting.slug})
    await db.commit()
    await db.refresh(posting)
    return posting


@router.get("/careers", tags=["HR · Recruitment"])
async def public_job_openings(
    location: Optional[str] = None,
    job_type: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    stmt = select(JobPosting).where(
        JobPosting.status == "published",
        JobPosting.is_public.is_(True),
    )
    if location:
        stmt = stmt.where(JobPosting.location == location)
    if job_type:
        stmt = stmt.where(JobPosting.job_type == job_type)
    rows = list((await db.scalars(stmt.order_by(JobPosting.published_at.desc()))).all())
    items = []
    for row in rows:
        if row.closes_at is not None:
            closes = row.closes_at
            if closes.tzinfo is None:
                closes = closes.replace(tzinfo=timezone.utc)
            if closes <= now:
                continue
        items.append(
            {
                "slug": row.slug,
                "title": row.title,
                "description": row.description,
                "location": row.location,
                "job_type": row.job_type,
                "published_at": row.published_at.isoformat() if row.published_at else None,
                "closes_at": row.closes_at.isoformat() if row.closes_at else None,
            }
        )
    return {"items": items, "total": len(items)}


@router.post("/careers/{slug}/apply", status_code=201, tags=["HR · Recruitment"])
async def apply_public_job(
    slug: str,
    payload: PublicApplicationRequest,
    db: AsyncSession = Depends(get_db),
):
    posting = await db.scalar(
        select(JobPosting).where(JobPosting.slug == slug, JobPosting.status == "published")
    )
    if posting is None or not posting.is_public:
        raise NotFoundError("Job posting not found")
    if posting.closes_at is not None:
        closes = posting.closes_at
        if closes.tzinfo is None:
            closes = closes.replace(tzinfo=timezone.utc)
        if closes <= datetime.now(timezone.utc):
            raise ConflictError("Job posting is closed")
    email = payload.email.strip().lower()
    candidate = await db.scalar(
        select(Candidate).where(Candidate.tenant_id == posting.tenant_id, Candidate.email == email)
    )
    if candidate is None:
        candidate = Candidate(
            tenant_id=posting.tenant_id,
            created_by_id=None,
            first_name=payload.first_name,
            last_name=payload.last_name,
            email=email,
            phone=payload.phone,
            resume_document_id=payload.resume_document_id,
            source="careers",
            consent_status="granted",
            consent_at=datetime.now(timezone.utc),
            consent_text=payload.consent_text or "Candidate consented to recruitment processing",
            dpdp_notice_version=payload.dpdp_notice_version or "1.0",
            whatsapp_opt_in=payload.whatsapp_opt_in,
            status="applied",
        )
        db.add(candidate)
        await db.flush()
    else:
        candidate.consent_status = "granted"
        candidate.consent_at = candidate.consent_at or datetime.now(timezone.utc)
        candidate.consent_text = payload.consent_text or candidate.consent_text
        candidate.dpdp_notice_version = payload.dpdp_notice_version or candidate.dpdp_notice_version
        candidate.whatsapp_opt_in = candidate.whatsapp_opt_in or payload.whatsapp_opt_in
        candidate.withdrawn_at = None
        candidate.version += 1
    existing = await db.scalar(
        select(Application).where(
            Application.tenant_id == posting.tenant_id,
            Application.candidate_id == candidate.id,
            Application.requisition_id == posting.requisition_id,
        )
    )
    if existing is not None:
        raise ConflictError("An application for this job already exists")
    now = datetime.now(timezone.utc)
    application = Application(
        tenant_id=posting.tenant_id,
        created_by_id=None,
        candidate_id=candidate.id,
        requisition_id=posting.requisition_id,
        source="careers",
        status="applied",
        applied_at=now,
        sla_due_at=now + timedelta(hours=48),
    )
    db.add(application)
    await db.flush()
    await db.commit()
    return {
        "candidate_id": str(candidate.id),
        "application_id": str(application.id),
        "status": application.status,
    }


@router.post("/candidates/{candidate_id}/consent", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def update_candidate_consent(
    candidate_id: UUID,
    payload: CandidateConsentUpdate,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get(db, Candidate, candidate_id, user)
    candidate.consent_status = payload.consent_status
    candidate.consent_text = payload.consent_text or candidate.consent_text
    candidate.dpdp_notice_version = payload.dpdp_notice_version or candidate.dpdp_notice_version
    if payload.whatsapp_opt_in is not None:
        candidate.whatsapp_opt_in = payload.whatsapp_opt_in
    if payload.consent_status == "granted":
        candidate.consent_at = candidate.consent_at or datetime.now(timezone.utc)
        candidate.withdrawn_at = None
    else:
        candidate.withdrawn_at = datetime.now(timezone.utc)
        candidate.whatsapp_opt_in = False
    candidate.version += 1
    await _audit(db, user, request, "consent", "Candidate", candidate.id, payload.model_dump())
    await db.commit()
    await db.refresh(candidate)
    return candidate


@router.post("/candidates/{candidate_id}/talent-pool", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def move_candidate_talent_pool(
    candidate_id: UUID,
    payload: CandidateTalentPoolRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get(db, Candidate, candidate_id, user)
    candidate.talent_pool = payload.talent_pool
    if payload.skills_json is not None:
        candidate.skills_json = payload.skills_json
    candidate.version += 1
    await _audit(db, user, request, "talent_pool", "Candidate", candidate.id, payload.model_dump())
    await db.commit()
    await db.refresh(candidate)
    return candidate


@router.get("/recruitment/candidates/duplicates", tags=["HR · Recruitment"])
async def candidate_duplicates(
    email: Optional[str] = None,
    phone: Optional[str] = None,
    user: User = Depends(require_recruitment_read),
    db: AsyncSession = Depends(get_db),
):
    if not email and not phone:
        raise ValidationError("email or phone is required")
    conditions = []
    if email:
        conditions.append(func.lower(Candidate.email) == email.strip().lower())
    if phone:
        conditions.append(Candidate.phone == phone.strip())
    from sqlalchemy import or_

    rows = list(
        (
            await db.scalars(
                _scoped(select(Candidate).where(or_(*conditions)), user, Candidate.tenant_id)
            )
        ).all()
    )
    return {
        "items": [
            {
                "id": str(row.id),
                "first_name": row.first_name,
                "last_name": row.last_name,
                "email": row.email,
                "phone": row.phone,
                "consent_status": row.consent_status,
                "talent_pool": row.talent_pool,
                "status": row.status,
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.get("/candidates/{candidate_id}/fit-score", tags=["HR · Recruitment"])
async def candidate_fit_score(
    candidate_id: UUID,
    user: User = Depends(require_recruitment_read),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get(db, Candidate, candidate_id, user)
    skills = candidate.skills_json or {}
    skill_values: list[str] = []
    if isinstance(skills, dict):
        for value in skills.values():
            if isinstance(value, list):
                skill_values.extend(str(item) for item in value)
            elif value:
                skill_values.append(str(value))
    elif isinstance(skills, list):
        skill_values = [str(item) for item in skills]
    applications = list(
        (
            await db.scalars(
                select(Application).where(
                    Application.tenant_id == candidate.tenant_id,
                    Application.candidate_id == candidate.id,
                )
            )
        ).all()
    )
    ratings = [money(row.rating) for row in applications if row.rating is not None]
    average_rating = sum(ratings, Decimal("0")) / len(ratings) if ratings else Decimal("0")
    skill_score = min(Decimal("1"), Decimal(len(skill_values)) / Decimal("10"))
    rating_score = min(Decimal("1"), average_rating / Decimal("5"))
    score = (skill_score * Decimal("0.4") + rating_score * Decimal("0.6")).quantize(Decimal("0.01"))
    return {
        "candidate_id": str(candidate.id),
        "score": str(score),
        "skill_count": len(skill_values),
        "applications": len(applications),
        "average_rating": str(average_rating.quantize(Decimal("0.01"))),
        "consent_status": candidate.consent_status,
        "talent_pool": candidate.talent_pool,
    }


@router.post("/interviews/{interview_id}/reschedule", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def reschedule_interview(
    interview_id: UUID,
    payload: InterviewRescheduleRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    interview = await _get(db, Interview, interview_id, user)
    if interview.status != "scheduled":
        raise ConflictError("Only scheduled interviews can be rescheduled")
    duration = payload.duration_minutes or interview.duration_minutes
    interviewer_ids = (
        payload.interviewer_ids if payload.interviewer_ids is not None else interview.interviewer_ids
    )
    if hasattr(recruitment_service, "_assert_interview_available"):
        await recruitment_service._assert_interview_available(
            db,
            interview.tenant_id,
            scheduled_at=payload.scheduled_at,
            duration_minutes=duration,
            interviewer_ids=interviewer_ids,
            exclude_id=interview.id,
        )
    interview.scheduled_at = payload.scheduled_at
    interview.duration_minutes = duration
    interview.interviewer_ids = interviewer_ids
    if payload.mode is not None:
        interview.mode = payload.mode
    if payload.location_or_link is not None:
        interview.location_or_link = payload.location_or_link
    interview.reschedule_reason = payload.reason
    await _audit(db, user, request, "reschedule", "Interview", interview.id, payload.model_dump())
    await db.commit()
    await db.refresh(interview)
    return interview


@router.post("/interviews/{interview_id}/cancel", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def cancel_interview(
    interview_id: UUID,
    payload: InterviewCancelRequest,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    interview = await _get(db, Interview, interview_id, user)
    if interview.status in ("completed", "cancelled"):
        raise ConflictError("Interview is already closed")
    interview.status = "cancelled"
    interview.cancelled_at = datetime.now(timezone.utc)
    interview.reschedule_reason = payload.reason
    await _audit(db, user, request, "cancel", "Interview", interview.id, payload.model_dump())
    await db.commit()
    await db.refresh(interview)
    return interview


@router.get("/interviews/conflicts", tags=["HR · Recruitment"])
async def interview_conflicts(
    scheduled_at: datetime,
    duration_minutes: int = Query(30, ge=15, le=480),
    interviewer_ids: Optional[str] = None,
    user: User = Depends(require_recruitment_read),
    db: AsyncSession = Depends(get_db),
):
    normalized = scheduled_at
    if normalized.tzinfo is None:
        normalized = normalized.replace(tzinfo=timezone.utc)
    start = normalized - timedelta(hours=12)
    end = normalized + timedelta(hours=12)
    rows = list(
        (
            await db.scalars(
                _scoped(
                    select(Interview).where(
                        Interview.status == "scheduled",
                        Interview.scheduled_at >= start,
                        Interview.scheduled_at <= end,
                    ),
                    user,
                    Interview.tenant_id,
                )
            )
        ).all()
    )
    requested = {part.strip() for part in (interviewer_ids or "").split(",") if part.strip()}
    new_end = normalized + timedelta(minutes=duration_minutes)
    conflicts = []
    for row in rows:
        row_start = row.scheduled_at
        if row_start.tzinfo is None:
            row_start = row_start.replace(tzinfo=timezone.utc)
        row_end = row_start + timedelta(minutes=row.duration_minutes or 30)
        overlap = normalized < row_end and row_start < new_end
        shared = requested & recruitment_service._interviewer_ids(row.interviewer_ids)
        if overlap and (not requested or shared):
            conflicts.append(
                {
                    "id": str(row.id),
                    "application_id": str(row.application_id),
                    "scheduled_at": row.scheduled_at.isoformat(),
                    "duration_minutes": row.duration_minutes,
                    "shared_interviewers": sorted(shared),
                }
            )
    return {"has_conflict": bool(conflicts), "conflicts": conflicts}


@router.post("/offers/{offer_id}/expire", response_model=HRRecordRead, tags=["HR · Recruitment"])
async def expire_offer(
    offer_id: UUID,
    request: Request,
    user: User = Depends(require_recruitment_write),
    db: AsyncSession = Depends(get_db),
):
    offer = await _get(db, Offer, offer_id, user)
    if offer.status != "sent":
        raise ConflictError("Only sent offers can expire")
    if offer.expires_at is not None:
        expires_at = offer.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at > datetime.now(timezone.utc):
            raise ConflictError("Offer has not reached its expiry time")
    offer.status = next_state("Offer", offer.status, "expire")
    offer.version += 1
    application = await db.get(Application, offer.application_id)
    if application is not None and application.status == "offer":
        application.status = next_state("Application", application.status, "expire")
        application.version += 1
    await _audit(db, user, request, "expire", "Offer", offer.id, {})
    await _create_object_event(
        db,
        user,
        "recruitment.offer.expired",
        "Offer",
        offer.id,
        {"offer_id": str(offer.id)},
    )
    await db.commit()
    await db.refresh(offer)
    return offer


@router.get("/offers/expiring", tags=["HR · Recruitment"])
async def expiring_offers(
    days: int = Query(7, ge=1, le=90),
    user: User = Depends(require_recruitment_read),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days)
    rows = list(
        (
            await db.scalars(
                _scoped(
                    select(Offer).where(
                        Offer.status == "sent",
                        Offer.expires_at.is_not(None),
                        Offer.expires_at <= horizon,
                    ),
                    user,
                    Offer.tenant_id,
                )
            )
        ).all()
    )
    return {
        "items": [
            {
                "id": str(row.id),
                "number": row.number,
                "application_id": str(row.application_id),
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                "status": row.status,
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.get("/ess/me", tags=["HR · ESS"])
async def ess_profile(
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return None
    return serialize_employee(employee, user)


@router.patch("/ess/me", response_model=EmployeeRead, tags=["HR · ESS"])
async def update_ess_profile(
    payload: EssProfileUpdate,
    request: Request,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(employee, field, value)
    employee.version += 1
    await _audit(db, user, request, "self_update", "Employee", employee.id, changes)
    await db.commit()
    await db.refresh(employee)
    return serialize_employee(employee, user)


@router.get("/ess/payslips", response_model=Page[PayslipRead], tags=["HR · ESS"])
async def ess_payslips(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return _page([], 0, page, size)
    count_stmt = select(func.count()).select_from(Payslip).where(
        Payslip.employee_id == employee.id, Payslip.status != "void"
    )
    total = int((await db.scalar(_scoped(count_stmt, user, Payslip.tenant_id))) or 0)
    stmt = (
        _scoped(
            select(Payslip).where(Payslip.employee_id == employee.id, Payslip.status != "void"),
            user,
            Payslip.tenant_id,
        )
        .order_by(Payslip.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.get("/ess/payslips/{payslip_id}", tags=["HR · ESS"])
async def ess_payslip_detail(
    payslip_id: UUID,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    payslip = await _get(db, Payslip, payslip_id, user)
    if payslip.employee_id != employee.id:
        raise ForbiddenError("Payslip does not belong to the current employee")
    return {"payslip": _payslip_detail(payslip, employee)}


@router.get("/ess/payslips/{payslip_id}/export", tags=["HR · ESS"])
async def ess_payslip_export(
    payslip_id: UUID,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    payslip = await _get(db, Payslip, payslip_id, user)
    if payslip.employee_id != employee.id:
        raise ForbiddenError("Payslip does not belong to the current employee")
    return _payslip_csv(payslip, employee)


@router.get("/ess/leave-balances", response_model=Page[HRRecordRead], tags=["HR · ESS"])
async def ess_leave_balances(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return _page([], 0, page, size)
    count_stmt = select(func.count()).select_from(LeaveBalance).where(
        LeaveBalance.employee_id == employee.id
    )
    total = int((await db.scalar(_scoped(count_stmt, user, LeaveBalance.tenant_id))) or 0)
    stmt = (
        _scoped(
            select(LeaveBalance).where(LeaveBalance.employee_id == employee.id),
            user,
            LeaveBalance.tenant_id,
        )
        .order_by(LeaveBalance.financial_year.desc(), LeaveBalance.leave_type)
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.get("/ess/leave-requests", response_model=Page[LeaveRead], tags=["HR · ESS"])
async def ess_leave_requests(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return _page([], 0, page, size)
    count_stmt = select(func.count()).select_from(LeaveRequest).where(
        LeaveRequest.employee_id == employee.id
    )
    total = int((await db.scalar(_scoped(count_stmt, user, LeaveRequest.tenant_id))) or 0)
    stmt = (
        _scoped(
            select(LeaveRequest).where(LeaveRequest.employee_id == employee.id),
            user,
            LeaveRequest.tenant_id,
        )
        .order_by(LeaveRequest.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.post("/ess/leave-requests", response_model=LeaveRead, status_code=201, tags=["HR · ESS"])
async def ess_create_leave_request(
    payload: LeaveCreate,
    request: Request,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    data = payload.model_dump()
    data["employee_id"] = employee.id
    leave = await leave_service.create_leave_request(db, user, data)
    await _audit(db, user, request, "self_create", "LeaveRequest", leave.id, data)
    await db.commit()
    await db.refresh(leave)
    return leave


@router.post("/ess/leave-requests/{leave_id}/cancel", response_model=LeaveRead, tags=["HR · ESS"])
async def ess_cancel_leave_request(
    leave_id: UUID,
    request: Request,
    payload: Optional[LeaveDecisionRequest] = None,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    leave = await _get(db, LeaveRequest, leave_id, user)
    if leave.employee_id != employee.id:
        raise ForbiddenError("Leave request does not belong to the current employee")
    leave = await leave_service.cancel_leave(
        db, user, leave, reason=payload.reason if payload else None
    )
    await _audit(db, user, request, "self_cancel", "LeaveRequest", leave.id, {})
    await db.commit()
    await db.refresh(leave)
    return leave


@router.get("/ess/attendance", response_model=Page[HRRecordRead], tags=["HR · ESS"])
async def ess_attendance(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return _page([], 0, page, size)
    conditions = [Attendance.employee_id == employee.id]
    if start_date:
        conditions.append(Attendance.work_date >= start_date)
    if end_date:
        conditions.append(Attendance.work_date <= end_date)
    count_stmt = select(func.count()).select_from(Attendance).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, Attendance.tenant_id))) or 0)
    stmt = (
        _scoped(select(Attendance).where(*conditions), user, Attendance.tenant_id)
        .order_by(Attendance.work_date.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.get("/ess/form16/{financial_year}", tags=["HR · ESS"])
async def ess_form16(
    financial_year: str,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return {
            "employee_id": None,
            "employee_code": None,
            "financial_year": financial_year,
            "payslip_count": 0,
            "gross": "0.00",
            "tds": "0.00",
            "pf_employee": "0.00",
            "esi_employee": "0.00",
            "net_payable": "0.00",
        }
    payslips = await _annual_payslips(db, user, employee.id, financial_year)
    gross = sum((money(row.gross) for row in payslips), Decimal("0"))
    tds = sum((money(row.tds) for row in payslips), Decimal("0"))
    pf = sum((money(row.pf) for row in payslips), Decimal("0"))
    esi = sum((money(row.esi) for row in payslips), Decimal("0"))
    net = sum((money(row.net_payable) for row in payslips), Decimal("0"))
    return {
        "employee_id": str(employee.id),
        "employee_code": employee.employee_code,
        "financial_year": financial_year,
        "payslip_count": len(payslips),
        "gross": str(money(gross)),
        "tds": str(money(tds)),
        "pf_employee": str(money(pf)),
        "esi_employee": str(money(esi)),
        "net_payable": str(money(net)),
    }


def _tax_record(row: TaxDeclaration) -> dict[str, Any]:
    return HRRecordRead.model_validate(row).model_dump(mode="json")


@router.get("/ess/tax-declarations", tags=["HR · ESS"])
async def ess_tax_declarations(
    financial_year: Optional[str] = None,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee_optional(db, user)
    if employee is None:
        return {"items": [], "total": 0}
    rows = await tax_service.list_declarations(db, employee, financial_year)
    return {"items": [_tax_record(row) for row in rows], "total": len(rows)}


@router.get("/ess/tax-declarations/{financial_year}", tags=["HR · ESS"])
async def ess_tax_declaration(
    financial_year: str,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    row = await tax_service.get_declaration(db, employee, financial_year)
    if row is None:
        raise NotFoundError("Tax declaration not found")
    return _tax_record(row)


@router.put("/ess/tax-declarations/{financial_year}", tags=["HR · ESS"])
@router.post("/ess/tax-declarations/{financial_year}", tags=["HR · ESS"])
async def save_ess_tax_declaration(
    financial_year: str,
    payload: TaxDeclarationSaveRequest,
    request: Request,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    row = await tax_service.save_draft(db, employee, user, financial_year, payload)
    await _audit(
        db,
        user,
        request,
        "self_save_tax_declaration",
        "TaxDeclaration",
        row.id,
        {"financial_year": row.financial_year, "regime": row.regime, "status": row.status},
    )
    await db.commit()
    await db.refresh(row)
    return _tax_record(row)


@router.post("/ess/tax-declarations/{financial_year}/submit", tags=["HR · ESS"])
async def submit_ess_tax_declaration(
    financial_year: str,
    request: Request,
    user: User = Depends(require_ess),
    db: AsyncSession = Depends(get_db),
):
    employee = await _self_employee(db, user)
    row = await tax_service.submit_declaration(db, employee, user, financial_year)
    await _audit(
        db,
        user,
        request,
        "self_submit_tax_declaration",
        "TaxDeclaration",
        row.id,
        {"financial_year": row.financial_year, "regime": row.regime, "status": row.status},
    )
    await db.commit()
    await db.refresh(row)
    return _tax_record(row)


@router.get("/tax-declarations/pending", tags=["HR · TaxDeclaration"])
async def pending_tax_declarations(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    employee_id: Optional[UUID] = None,
    user: User = Depends(require_permissions("hr.taxdeclaration.read")),
    db: AsyncSession = Depends(get_db),
):
    conditions = [TaxDeclaration.status == "submitted"]
    if employee_id is not None:
        conditions.append(TaxDeclaration.employee_id == employee_id)
    count_stmt = select(func.count()).select_from(TaxDeclaration).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, TaxDeclaration.tenant_id))) or 0)
    stmt = (
        _scoped(select(TaxDeclaration).where(*conditions), user, TaxDeclaration.tenant_id)
        .order_by(TaxDeclaration.submitted_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(stmt)).all())
    return _page([_tax_record(row) for row in items], total, page, size)


@router.post("/tax-declarations/{declaration_id}/verify", tags=["HR · TaxDeclaration"])
async def verify_tax_declaration(
    declaration_id: UUID,
    request: Request,
    payload: Optional[TaxDeclarationVerifyRequest] = None,
    user: User = Depends(require_permissions("hr.taxdeclaration.update")),
    db: AsyncSession = Depends(get_db),
):
    row = await tax_service.verify_declaration(
        db, user, declaration_id, payload or TaxDeclarationVerifyRequest()
    )
    await _audit(
        db,
        user,
        request,
        "verify_tax_declaration",
        "TaxDeclaration",
        row.id,
        {"status": row.status, "regime": row.regime},
    )
    await db.commit()
    await db.refresh(row)
    return _tax_record(row)


@router.post("/tax-declarations/{declaration_id}/reject", tags=["HR · TaxDeclaration"])
async def reject_tax_declaration(
    declaration_id: UUID,
    payload: TaxDeclarationRejectRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.taxdeclaration.update")),
    db: AsyncSession = Depends(get_db),
):
    row = await tax_service.reject_declaration(db, user, declaration_id, payload)
    await _audit(
        db,
        user,
        request,
        "reject_tax_declaration",
        "TaxDeclaration",
        row.id,
        {"status": row.status, "reason": row.rejection_reason},
    )
    await db.commit()
    await db.refresh(row)
    return _tax_record(row)


@router.get("/mss/team", tags=["HR · MSS"])
async def mss_team(
    user: User = Depends(require_mss),
    db: AsyncSession = Depends(get_db),
):
    team = await _manager_team_employees(db, user)
    return {
        "items": [
            {
                "id": str(employee.id),
                "employee_code": employee.employee_code,
                "name": f"{employee.first_name} {employee.last_name}".strip(),
                "designation": employee.designation,
                "department_id": str(employee.department_id) if employee.department_id else None,
                "status": employee.status,
                "work_location": employee.work_location,
            }
            for employee in team
        ],
        "total": len(team),
    }


@router.get("/mss/approvals", response_model=Page[LeaveRead], tags=["HR · MSS"])
async def mss_pending_approvals(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_mss),
    db: AsyncSession = Depends(get_db),
):
    team_ids = {employee.id for employee in await _manager_team_employees(db, user)}
    if not team_ids:
        return _page([], 0, page, size)
    conditions = [
        LeaveRequest.employee_id.in_(team_ids),
        LeaveRequest.status == "pending",
    ]
    count_stmt = select(func.count()).select_from(LeaveRequest).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, LeaveRequest.tenant_id))) or 0)
    stmt = (
        _scoped(select(LeaveRequest).where(*conditions), user, LeaveRequest.tenant_id)
        .order_by(LeaveRequest.start_date)
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


@router.post("/mss/leave-requests/{leave_id}/approve", response_model=LeaveRead, tags=["HR · MSS"])
async def mss_approve_leave(
    leave_id: UUID,
    request: Request,
    payload: Optional[LeaveDecisionRequest] = None,
    user: User = Depends(require_mss),
    db: AsyncSession = Depends(get_db),
):
    team_ids = {employee.id for employee in await _manager_team_employees(db, user)}
    leave = await _get(db, LeaveRequest, leave_id, user)
    if leave.employee_id not in team_ids:
        raise ForbiddenError("Leave request is not for a direct report")
    leave = await leave_service.approve_leave(
        db, user, leave, reason=payload.reason if payload else None
    )
    await _audit(db, user, request, "manager_approve", "LeaveRequest", leave.id, {})
    await db.commit()
    await db.refresh(leave)
    return leave


@router.post("/mss/leave-requests/{leave_id}/reject", response_model=LeaveRead, tags=["HR · MSS"])
async def mss_reject_leave(
    leave_id: UUID,
    request: Request,
    payload: Optional[LeaveDecisionRequest] = None,
    user: User = Depends(require_mss),
    db: AsyncSession = Depends(get_db),
):
    team_ids = {employee.id for employee in await _manager_team_employees(db, user)}
    leave = await _get(db, LeaveRequest, leave_id, user)
    if leave.employee_id not in team_ids:
        raise ForbiddenError("Leave request is not for a direct report")
    leave = await leave_service.reject_leave(
        db, user, leave, reason=payload.reason if payload else None
    )
    await _audit(db, user, request, "manager_reject", "LeaveRequest", leave.id, {})
    await db.commit()
    await db.refresh(leave)
    return leave


@router.get("/mss/attendance-exceptions", response_model=Page[HRRecordRead], tags=["HR · MSS"])
async def mss_attendance_exceptions(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_mss),
    db: AsyncSession = Depends(get_db),
):
    team_ids = {employee.id for employee in await _manager_team_employees(db, user)}
    if not team_ids:
        return _page([], 0, page, size)
    conditions = [
        AttendanceException.employee_id.in_(team_ids),
        AttendanceException.resolution_status == "open",
    ]
    count_stmt = select(func.count()).select_from(AttendanceException).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, AttendanceException.tenant_id))) or 0)
    stmt = (
        _scoped(select(AttendanceException).where(*conditions), user, AttendanceException.tenant_id)
        .order_by(AttendanceException.work_date.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return _page(list((await db.scalars(stmt)).all()), total, page, size)


async def _hr_report(db: AsyncSession, user: User, report_type: str) -> dict[str, Any]:
    if report_type == "adverse_impact":
        report_type = "recruitment_adverse_impact"
    if report_type == "headcount":
        employees = list(
            (
                await db.scalars(
                    _scoped(
                        select(Employee).where(Employee.status != "exited"),
                        user,
                        Employee.tenant_id,
                    )
                )
            ).all()
        )
        by_status: dict[str, int] = {}
        by_department: dict[str, int] = {}
        by_employment_type: dict[str, int] = {}
        for employee in employees:
            by_status[employee.status] = by_status.get(employee.status, 0) + 1
            dept = str(employee.department_id) if employee.department_id else "unassigned"
            by_department[dept] = by_department.get(dept, 0) + 1
            by_employment_type[employee.employment_type or "unknown"] = (
                by_employment_type.get(employee.employment_type or "unknown", 0) + 1
            )
        return {
            "report_type": "headcount",
            "total": len(employees),
            "by_status": by_status,
            "by_department": by_department,
            "by_employment_type": by_employment_type,
        }
    if report_type == "attrition":
        today = date.today()
        cutoff = today - timedelta(days=365)
        exited_rows = list(
            (
                await db.scalars(
                    _scoped(
                        select(Employee).where(
                            Employee.status == "exited",
                            Employee.date_of_exit.is_not(None),
                            Employee.date_of_exit >= cutoff,
                        ),
                        user,
                        Employee.tenant_id,
                    )
                )
            ).all()
        )
        active_count = int(
            (
                await db.scalar(
                    _scoped(
                        select(func.count())
                        .select_from(Employee)
                        .where(Employee.status != "exited"),
                        user,
                        Employee.tenant_id,
                    )
                )
            )
            or 0
        )
        average_headcount = Decimal(active_count + len(exited_rows)) / Decimal("2")
        attrition_rate = (
            (Decimal(len(exited_rows)) / average_headcount * Decimal("100")).quantize(Decimal("0.01"))
            if average_headcount > 0
            else Decimal("0")
        )
        reasons: dict[str, int] = {}
        for row in exited_rows:
            reason = row.exit_type or row.exit_reason or "unspecified"
            reasons[reason] = reasons.get(reason, 0) + 1
        return {
            "report_type": "attrition",
            "period_start": cutoff.isoformat(),
            "period_end": today.isoformat(),
            "exits": len(exited_rows),
            "average_headcount": str(average_headcount),
            "attrition_rate_percent": str(attrition_rate),
            "by_reason": reasons,
        }
    if report_type == "leave_liability":
        balances = list(
            (
                await db.scalars(_scoped(select(LeaveBalance), user, LeaveBalance.tenant_id))
            ).all()
        )
        employees = await _employees_by_id(db, {row.employee_id for row in balances})
        total_days = sum((Decimal(str(row.available or 0)) for row in balances), Decimal("0"))
        liability = Decimal("0")
        by_type: dict[str, dict[str, str]] = {}
        for row in balances:
            employee = employees.get(row.employee_id)
            monthly = Decimal(str(employee.salary or 0)) if employee else Decimal("0")
            amount = (monthly / Decimal("30") * Decimal(str(row.available or 0))).quantize(
                Decimal("0.01")
            )
            liability += amount
            bucket = by_type.setdefault(
                row.leave_type,
                {"available_days": "0", "liability": "0"},
            )
            bucket["available_days"] = str(
                Decimal(bucket["available_days"]) + Decimal(str(row.available or 0))
            )
            bucket["liability"] = str(money(Decimal(bucket["liability"]) + amount))
        return {
            "report_type": "leave_liability",
            "total_available_days": str(total_days),
            "estimated_liability": str(money(liability)),
            "by_leave_type": by_type,
        }
    if report_type == "payroll_summary":
        if not user.is_superuser and not user.has_permission("hr.payroll.read"):
            raise ForbiddenError("hr.payroll.read permission is required")
        runs = list(
            (
                await db.scalars(
                    _scoped(
                        select(PayrollRun).order_by(PayrollRun.period.desc()).limit(12),
                        user,
                        PayrollRun.tenant_id,
                    )
                )
            ).all()
        )
        return {
            "report_type": "payroll_summary",
            "runs": [
                {
                    "id": str(run.id),
                    "period": run.period,
                    "status": run.status,
                    "employee_count": run.employee_count,
                    "total_gross": str(money(run.total_gross or 0)),
                    "total_deductions": str(money(run.total_deductions or 0)),
                    "total_net": str(money(run.total_net or 0)),
                    "total_employer_cost": str(money(run.total_employer_cost or 0)),
                }
                for run in runs
            ],
        }
    if report_type == "recruitment_pipeline":
        applications = list(
            (
                await db.scalars(_scoped(select(Application), user, Application.tenant_id))
            ).all()
        )
        by_status: dict[str, int] = {}
        by_requisition: dict[str, int] = {}
        for row in applications:
            by_status[row.status] = by_status.get(row.status, 0) + 1
            by_requisition[str(row.requisition_id)] = by_requisition.get(str(row.requisition_id), 0) + 1
        return {
            "report_type": "recruitment_pipeline",
            "total_applications": len(applications),
            "by_status": by_status,
            "by_requisition": by_requisition,
        }
    if report_type == "recruitment_adverse_impact":
        applications = list(
            (
                await db.scalars(_scoped(select(Application), user, Application.tenant_id))
            ).all()
        )
        groups: dict[str, dict[str, Any]] = {}
        advanced_statuses = {"interview", "offer", "accepted"}
        for row in applications:
            source = row.source or "unknown"
            group = groups.setdefault(
                source,
                {"source": source, "applications": 0, "advanced": 0, "hired": 0},
            )
            group["applications"] += 1
            if row.status in advanced_statuses:
                group["advanced"] += 1
            if row.status == "accepted":
                group["hired"] += 1
        items = []
        for source, group in sorted(groups.items()):
            selection_rate = (
                Decimal(group["advanced"]) / Decimal(group["applications"])
                if group["applications"]
                else Decimal("0")
            )
            items.append(
                {
                    **group,
                    "selection_rate": str(selection_rate.quantize(Decimal("0.0001"))),
                }
            )
        return {
            "report_type": "recruitment_adverse_impact",
            "groups": items,
            "note": "Grouped by application source; extend dimensions for protected categories where lawful and collected.",
        }
    if report_type == "attendance_summary":
        rows = list(
            (
                await db.scalars(_scoped(select(Attendance), user, Attendance.tenant_id))
            ).all()
        )
        by_status: dict[str, int] = {}
        for row in rows:
            by_status[row.status] = by_status.get(row.status, 0) + 1
        return {"report_type": "attendance_summary", "total_days": len(rows), "by_status": by_status}
    raise ValidationError("Unsupported HR report type")


@router.get("/reports/{report_type}", tags=["HR · Reports"])
async def hr_report(
    report_type: str,
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    return await _hr_report(db, user, report_type)


@router.get("/analytics/adverse-impact", tags=["HR · Reports"])
async def adverse_impact_analytics(
    user: User = Depends(require_recruitment_read),
    db: AsyncSession = Depends(get_db),
):
    return await _hr_report(db, user, "adverse_impact")


@router.get("/positions", response_model=Page[HRRecordRead], tags=["HR · Positions"])
async def list_positions(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    department_id: Optional[UUID] = None,
    is_active: Optional[bool] = None,
    q: Optional[str] = None,
    user: User = Depends(require_permissions("hr.position.read")),
    db: AsyncSession = Depends(get_db),
):
    conditions = []
    if department_id is not None:
        conditions.append(Position.department_id == department_id)
    if is_active is not None:
        conditions.append(Position.is_active == is_active)
    if q:
        like = f"%{q.strip().lower()}%"
        conditions.append(
            func.lower(Position.title).like(like) | func.lower(Position.code).like(like)
        )
    count_stmt = select(func.count()).select_from(Position).where(*conditions)
    total = int((await db.scalar(_scoped(count_stmt, user, Position.tenant_id))) or 0)
    stmt = (
        _scoped(select(Position).where(*conditions), user, Position.tenant_id)
        .order_by(Position.title, Position.code)
        .offset((page - 1) * size)
        .limit(size)
    )
    rows = list((await db.scalars(stmt)).all())
    return _page(rows, total, page, size)


@router.post("/positions", response_model=HRRecordRead, status_code=201, tags=["HR · Positions"])
async def create_position(
    payload: PositionCreate,
    request: Request,
    user: User = Depends(require_permissions("hr.position.create")),
    db: AsyncSession = Depends(get_db),
):
    position = await positions_service.create_position(db, user, payload)
    await _audit(db, user, request, "create", "Position", position.id, payload.model_dump())
    await db.commit()
    await db.refresh(position)
    return position


@router.patch("/positions/{position_id}", response_model=HRRecordRead, tags=["HR · Positions"])
async def update_position(
    position_id: UUID,
    payload: PositionUpdate,
    request: Request,
    user: User = Depends(require_permissions("hr.position.update")),
    db: AsyncSession = Depends(get_db),
):
    position = await _get(db, Position, position_id, user)
    position = await positions_service.update_position(db, user, position, payload)
    await _audit(
        db, user, request, "update", "Position", position.id, payload.model_dump(exclude_unset=True)
    )
    await db.commit()
    await db.refresh(position)
    return position


@router.post("/employees/{employee_id}/assignment", tags=["HR · Employees"])
async def assign_employee(
    employee_id: UUID,
    payload: EmployeeAssignmentRequest,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    employee, movement = await positions_service.assign_employee(db, user, employee, payload)
    await _audit(
        db,
        user,
        request,
        "assignment",
        "Employee",
        employee.id,
        payload.model_dump(exclude_unset=True),
    )
    await db.commit()
    await db.refresh(employee)
    movement_payload = (
        HRRecordRead.model_validate(movement).model_dump(mode="json") if movement else None
    )
    return {"employee": serialize_employee(employee, user), "movement": movement_payload}


@router.get("/org-chart", tags=["HR · Positions"])
async def org_chart(
    user: User = Depends(require_permissions("hr.position.read")),
    db: AsyncSession = Depends(get_db),
):
    return await positions_service.org_chart(db, user)


async def employee_create_guard(db, user, data):
    await assert_references_in_tenant(db, user.tenant_id, data)
    if data.get("status") == "exited":
        raise ValidationError("Create exited employees through the exit workflow")


async def employee_write_update_guard(db, user, item_id, raw_body):
    employee = await db.get(Employee, coerce_identifier(item_id, "Employee"))
    if employee is None:
        return
    if {"status", "salary"} & set(raw_body):
        raise ConflictError("Use lifecycle or compensation endpoints for status and salary changes")
    await assert_references_in_tenant(db, employee.tenant_id, raw_body)


async def payroll_run_create_guard(db, user, data):
    await assert_rule_set_scope(db, user.tenant_id, data.get("rule_set_id"))


async def payroll_run_update_guard(db, user, item_id, raw_body):
    run = await db.get(PayrollRun, coerce_identifier(item_id, "PayrollRun"))
    if run is None:
        return
    if run.status != "draft":
        if set(raw_body) <= {"status"}:
            return
        raise ConflictError("Only draft payroll runs can be edited")
    await assert_rule_set_scope(db, run.tenant_id, raw_body.get("rule_set_id"))


async def payroll_run_delete_guard(db, user, item_id):
    run = await db.get(PayrollRun, coerce_identifier(item_id, "PayrollRun"))
    if run is not None and run.status in ("processed", "paid", "closed"):
        raise ConflictError("Finalized payroll runs cannot be deleted")


async def reference_create_guard(db, user, data):
    await assert_references_in_tenant(db, user.tenant_id, data)


async def reference_update_guard(db, user, item_id, raw_body):
    await assert_references_in_tenant(db, user.tenant_id, raw_body)


@router.get("/employees/{employee_id}/history", response_model=Page[HRRecordRead], tags=["HR · Employees"])
async def employee_status_history(
    employee_id: UUID,
    page: int = 1,
    size: int = 20,
    user: User = Depends(require_employee_read),
    db: AsyncSession = Depends(get_db),
):
    await _get(db, Employee, employee_id, user)
    count_stmt = select(func.count()).select_from(EmployeeStatusHistory).where(
        EmployeeStatusHistory.employee_id == employee_id
    )
    total = int((await db.scalar(_scoped(count_stmt, user, EmployeeStatusHistory.tenant_id))) or 0)
    stmt = (
        select(EmployeeStatusHistory)
        .where(EmployeeStatusHistory.employee_id == employee_id)
        .order_by(EmployeeStatusHistory.effective_date.desc(), EmployeeStatusHistory.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.scalars(_scoped(stmt, user, EmployeeStatusHistory.tenant_id))).all())
    return _page(items, total, page, size)


async def employee_created(db, user, employee, data, request):
    payload = {
        "tenant_id": str(employee.tenant_id) if employee.tenant_id else None,
        "employee_id": str(employee.id),
        "user_id": str(user.id),
        "status": employee.status,
    }
    await enqueue_event(
        db,
        user,
        "employee.onboarded",
        "Employee",
        employee.id,
        payload,
        correlation_id=employee.employee_code,
        immediate=True,
    )
    await leave_service.initialize_balances(db, user, employee)
    await _record_status_history(
        db,
        user,
        employee,
        from_status=None,
        reason="Employee created",
        effective_date=employee.date_of_joining,
    )
    await db.commit()
    await publish("employee.onboarded", payload)


async def employee_updated(db, user, employee, data, request):
    if "date_of_exit" in data or data.get("status") == "exited":
        await _record_status_history(
            db,
            user,
            employee,
            from_status=employee.status,
            reason=employee.exit_reason,
            notes="Employee updated exit",
            effective_date=employee.date_of_exit,
        )
        payload = {
            "tenant_id": str(employee.tenant_id) if employee.tenant_id else None,
            "employee_id": str(employee.id),
            "date_of_exit": employee.date_of_exit.isoformat() if employee.date_of_exit else None,
            "status": employee.status,
        }
        await enqueue_event(
            db,
            user,
            "employee.exited",
            "Employee",
            employee.id,
            payload,
            correlation_id=employee.employee_code,
            immediate=True,
        )
        await db.commit()
        await publish("employee.exited", payload)


async def employee_update_guard(db, user, item_id, raw_body):
    if not ({"salary", "status"} & set(raw_body)):
        return
    employee = await db.get(Employee, item_id)
    if employee is None:
        return
    today = date.today().strftime("%Y-%m")
    run = await db.scalar(
        select(PayrollRun).where(
            PayrollRun.tenant_id == employee.tenant_id,
            PayrollRun.period == today,
            PayrollRun.status.in_(("processed", "paid", "closed")),
        )
    )
    if run is not None:
        raise ConflictError("Current payroll is finalized; use a payroll adjustment instead")


def _strict_schemas(
    model,
    name: str,
    *,
    create_exclude: tuple[str, ...] = (),
    update_exclude: tuple[str, ...] = (),
):
    return (
        strict_model_schema(model, exclude=create_exclude, name=f"{name}Create", partial=False),
        strict_model_schema(model, exclude=update_exclude, name=f"{name}Update", partial=True),
    )


_include(
    model=Department,
    read_schema=DepartmentRead,
    create_schema=DepartmentCreate,
    update_schema=DepartmentUpdate,
    prefix="/departments",
    tags=["HR · Departments"],
    permission_prefix="hr.department",
    entity="Department",
    search_fields=("name",),
    create_guard=reference_create_guard,
    update_guard=reference_update_guard,
)

_include(
    model=Employee,
    read_schema=EmployeeRead,
    create_schema=EmployeeCreate,
    update_schema=EmployeeUpdate,
    prefix="/employees",
    tags=["HR · Employees"],
    permission_prefix="hr.employee",
    entity="Employee",
    search_fields=("employee_code", "first_name", "last_name", "email"),
    filter_fields=("department_id", "status", "employment_type"),
    load_options=(selectinload(Employee.department),),
    serializer=serialize_employee,
    before_write=encrypt_employee_write,
    create_guard=employee_create_guard,
    update_guard=employee_write_update_guard,
    delete_enabled=False,
    after_create=employee_created,
    after_update=employee_updated,
)

_include(
    model=Attendance,
    read_schema=AttendanceRead,
    create_schema=AttendanceCreate,
    update_schema=AttendanceUpdate,
    prefix="/attendance",
    tags=["HR · Attendance"],
    permission_prefix="hr.attendance",
    entity="Attendance",
    search_fields=("notes",),
    filter_fields=("employee_id", "status"),
    soft_delete=False,
    create_guard=reference_create_guard,
    update_guard=reference_update_guard,
)

_include(
    model=LeaveRequest,
    read_schema=LeaveRead,
    create_schema=LeaveCreate,
    update_schema=LeaveUpdate,
    prefix="/leave-requests",
    tags=["HR · Leave"],
    permission_prefix="hr.leaverequest",
    entity="LeaveRequest",
    search_fields=("reason", "leave_type"),
    filter_fields=("employee_id", "status", "leave_type"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=PayrollRun,
    read_schema=PayrollRunRead,
    create_schema=PayrollRunCreate,
    update_schema=PayrollRunUpdate,
    prefix="/payroll-runs",
    tags=["HR · Payroll"],
    permission_prefix="hr.payrollrun",
    entity="PayrollRun",
    search_fields=("period",),
    filter_fields=("status",),
    create_guard=payroll_run_create_guard,
    update_guard=payroll_run_update_guard,
    delete_guard=payroll_run_delete_guard,
)

_include(
    model=Payslip,
    read_schema=PayslipRead,
    create_schema=HRRecordCreate,
    update_schema=HRRecordUpdate,
    prefix="/payslip-records",
    tags=["HR · Payroll"],
    permission_prefix="hr.payslip",
    entity="Payslip",
    search_fields=("payslip_number",),
    filter_fields=("payroll_run_id", "employee_id", "status"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_RECRUITMENT_RESOURCES = (
    (Requisition, "requisitions", ("role_title", "number"), RequisitionCreate, RequisitionUpdate, False, False),
    (JobPosting, "jobs", ("title",), None, None, True, True),
    (Candidate, "candidates", ("first_name", "last_name", "email"), None, None, False, False),
    (Application, "applications", (), None, None, False, False),
    (Interview, "interviews", (), None, None, False, False),
    (Offer, "offers", ("number",), None, None, False, False),
)

_RECRUITMENT_FILTER_FIELDS = {
    Requisition: ("status",),
    JobPosting: ("status",),
    Candidate: ("status", "consent_status"),
    Application: ("status",),
    Interview: ("status",),
    Offer: ("status",),
}

for model, prefix, search_fields, create_schema, update_schema, create_enabled, update_enabled in _RECRUITMENT_RESOURCES:
    if create_schema is None:
        create_schema, update_schema = _strict_schemas(
            model,
            model.__name__,
            create_exclude=("status",) if model is not JobPosting else (),
            update_exclude=("status",),
        )
    _include(
        model=model,
        read_schema=HRRecordRead,
        create_schema=create_schema,
        update_schema=update_schema,
        prefix=f"/recruitment/{prefix}",
        tags=["HR · Recruitment"],
        permission_prefix="hr.recruitment",
        entity=model.__name__,
        search_fields=search_fields,
        filter_fields=_RECRUITMENT_FILTER_FIELDS.get(model, ()),
        create_enabled=create_enabled,
        update_enabled=update_enabled,
        delete_enabled=False,
        create_guard=reference_create_guard,
        update_guard=reference_update_guard,
    )


def _read_only(model, prefix, permission_prefix, entity, search_fields, *, filter_fields=(), soft_delete=True):
    return {
        "model": model,
        "read_schema": HRRecordRead,
        "create_schema": HRRecordCreate,
        "update_schema": HRRecordUpdate,
        "prefix": f"/{prefix}",
        "tags": [f"HR · {entity}"],
        "permission_prefix": permission_prefix,
        "entity": entity,
        "search_fields": search_fields,
        "filter_fields": filter_fields,
        "soft_delete": soft_delete,
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    }


_statutory_rule_set_create, _statutory_rule_set_update = StatutoryRuleSetCreate, StatutoryRuleSetUpdate
_sc, _su = _strict_schemas(SalaryComponent, "SalaryComponent")
_ssc, _ssu = _strict_schemas(
    SalaryStructure,
    "SalaryStructureRecord",
    create_exclude=("status", "approved_by_id", "version"),
    update_exclude=("status", "approved_by_id", "version"),
)
_tdc, _tdu = _strict_schemas(TaxDeclaration, "TaxDeclaration")
_edc, _edu = _strict_schemas(EmployeeDocument, "EmployeeDocument")
_punchc, _punchu = _strict_schemas(AttendancePunch, "AttendancePunch")
_excc, _excu = _strict_schemas(AttendanceException, "AttendanceException")
_lpc, _lpu = _strict_schemas(LeavePolicy, "LeavePolicy")
_jpc, _jpu = _strict_schemas(JobPosting, "JobPostingRecord", create_exclude=("status",), update_exclude=("status",))
_psc, _psu = _strict_schemas(PipelineStage, "PipelineStage")

for cfg in (
    {
        "model": StatutoryRuleSet,
        "read_schema": HRRecordRead,
        "create_schema": _statutory_rule_set_create,
        "update_schema": _statutory_rule_set_update,
        "prefix": "/statutory-rule-sets",
        "tags": ["HR · StatutoryRuleSet"],
        "permission_prefix": "hr.statutoryruleset",
        "entity": "StatutoryRuleSet",
        "search_fields": ("code", "financial_year"),
        "filter_fields": ("status",),
        "delete_enabled": False,
    },
    {
        "model": StatutoryRule,
        "read_schema": HRRecordRead,
        "create_schema": StatutoryRuleCreate,
        "update_schema": StatutoryRuleUpdate,
        "prefix": "/statutory-rules",
        "tags": ["HR · StatutoryRule"],
        "permission_prefix": "hr.statutoryrule",
        "entity": "StatutoryRule",
        "search_fields": ("rule_key",),
        "soft_delete": False,
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
        "delete_enabled": False,
    },
    {
        "model": SalaryComponent,
        "read_schema": HRRecordRead,
        "create_schema": _sc,
        "update_schema": _su,
        "prefix": "/salary-components",
        "tags": ["HR · SalaryComponent"],
        "permission_prefix": "hr.salarycomponent",
        "entity": "SalaryComponent",
        "search_fields": ("code", "name"),
    },
    {
        "model": SalaryStructure,
        "read_schema": HRRecordRead,
        "create_schema": _ssc,
        "update_schema": _ssu,
        "prefix": "/salary-structures",
        "tags": ["HR · SalaryStructure"],
        "permission_prefix": "hr.salarystructure",
        "entity": "SalaryStructure",
        "search_fields": (),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": TaxDeclaration,
        "read_schema": HRRecordRead,
        "create_schema": _tdc,
        "update_schema": _tdu,
        "prefix": "/tax-declarations",
        "tags": ["HR · TaxDeclaration"],
        "permission_prefix": "hr.taxdeclaration",
        "entity": "TaxDeclaration",
        "search_fields": (),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    {
        "model": EmployeeDocument,
        "read_schema": HRRecordRead,
        "create_schema": _edc,
        "update_schema": _edu,
        "prefix": "/employee-documents",
        "tags": ["HR · EmployeeDocument"],
        "permission_prefix": "hr.employeedocument",
        "entity": "EmployeeDocument",
        "search_fields": ("document_type",),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": AttendancePunch,
        "read_schema": HRRecordRead,
        "create_schema": _punchc,
        "update_schema": _punchu,
        "prefix": "/attendance-punches",
        "tags": ["HR · AttendancePunch"],
        "permission_prefix": "hr.attendancepunch",
        "entity": "AttendancePunch",
        "search_fields": ("external_id",),
        "soft_delete": False,
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": AttendanceException,
        "read_schema": HRRecordRead,
        "create_schema": _excc,
        "update_schema": _excu,
        "prefix": "/attendance-exceptions",
        "tags": ["HR · AttendanceException"],
        "permission_prefix": "hr.attendanceexception",
        "entity": "AttendanceException",
        "search_fields": ("exception_type",),
        "soft_delete": False,
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": LeavePolicy,
        "read_schema": HRRecordRead,
        "create_schema": _lpc,
        "update_schema": _lpu,
        "prefix": "/leave-policies",
        "tags": ["HR · LeavePolicy"],
        "permission_prefix": "hr.leavepolicy",
        "entity": "LeavePolicy",
        "search_fields": ("code", "leave_type"),
        "filter_fields": ("status",),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    _read_only(LeaveBalance, "leave-balances", "hr.leavebalance", "LeaveBalance", ("leave_type", "financial_year")),
    _read_only(LeaveLedger, "leave-ledger", "hr.leaveledger", "LeaveLedger", ("transaction_type",), soft_delete=False),
    _read_only(PayrollAdjustment, "payroll-adjustments", "hr.payrolladjustment", "PayrollAdjustment", ("component_code",)),
    _read_only(StatutoryChallan, "statutory-challans", "hr.statutorychallan", "StatutoryChallan", ("rule_type", "period"), filter_fields=("rule_type", "status")),
    _read_only(ComplianceReport, "compliance-reports", "hr.compliancereport", "ComplianceReport", ("report_type", "period"), filter_fields=("report_type", "status")),
    {
        "model": Requisition,
        "read_schema": HRRecordRead,
        "create_schema": RequisitionCreate,
        "update_schema": RequisitionUpdate,
        "prefix": "/requisitions",
        "tags": ["HR · Requisition"],
        "permission_prefix": "hr.requisition",
        "entity": "Requisition",
        "search_fields": ("role_title", "number"),
        "filter_fields": ("status",),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    {
        "model": JobPosting,
        "read_schema": HRRecordRead,
        "create_schema": _jpc,
        "update_schema": _jpu,
        "prefix": "/job-postings",
        "tags": ["HR · JobPosting"],
        "permission_prefix": "hr.jobposting",
        "entity": "JobPosting",
        "search_fields": ("title",),
        "filter_fields": ("status",),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    {
        "model": Candidate,
        "read_schema": HRRecordRead,
        "create_schema": CandidateCreate,
        "update_schema": HRRecordUpdate,
        "prefix": "/candidates",
        "tags": ["HR · Candidate"],
        "permission_prefix": "hr.candidate",
        "entity": "Candidate",
        "search_fields": ("first_name", "last_name", "email"),
        "filter_fields": ("status", "consent_status"),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    {
        "model": PipelineStage,
        "read_schema": HRRecordRead,
        "create_schema": _psc,
        "update_schema": _psu,
        "prefix": "/pipeline-stages",
        "tags": ["HR · PipelineStage"],
        "permission_prefix": "hr.pipelinestage",
        "entity": "PipelineStage",
        "search_fields": ("code", "name"),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": Application,
        "read_schema": HRRecordRead,
        "create_schema": ApplicationCreate,
        "update_schema": HRRecordUpdate,
        "prefix": "/applications",
        "tags": ["HR · Application"],
        "permission_prefix": "hr.application",
        "entity": "Application",
        "search_fields": (),
        "filter_fields": ("status",),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    {
        "model": Interview,
        "read_schema": HRRecordRead,
        "create_schema": InterviewCreate,
        "update_schema": HRRecordUpdate,
        "prefix": "/interviews",
        "tags": ["HR · Interview"],
        "permission_prefix": "hr.interview",
        "entity": "Interview",
        "search_fields": (),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    {
        "model": Offer,
        "read_schema": HRRecordRead,
        "create_schema": HRRecordCreate,
        "update_schema": HRRecordUpdate,
        "prefix": "/offers",
        "tags": ["HR · Offer"],
        "permission_prefix": "hr.offer",
        "entity": "Offer",
        "search_fields": ("number",),
        "filter_fields": ("status",),
        "create_enabled": False,
        "update_enabled": False,
        "delete_enabled": False,
    },
    _read_only(RecruitmentActivity, "recruitment-activities", "hr.recruitmentactivity", "RecruitmentActivity", ("template_code",)),
    _read_only(AiSignal, "ai-signals", "hr.aisignal", "AiSignal", ("signal_type",)),
    _read_only(HrOutboxEvent, "outbox", "hr.outbox", "HrOutboxEvent", ("event_name", "status"), filter_fields=("status",), soft_delete=False),
    {
        "model": ReviewCycle,
        "read_schema": HRRecordRead,
        "create_schema": _strict_schemas(ReviewCycle, "ReviewCycle", create_exclude=("status",))[0],
        "update_schema": _strict_schemas(ReviewCycle, "ReviewCycle", update_exclude=("status",))[1],
        "prefix": "/review-cycles",
        "tags": ["HR · ReviewCycle"],
        "permission_prefix": "hr.reviewcycle",
        "entity": "ReviewCycle",
        "search_fields": ("name",),
        "filter_fields": ("status", "cycle_type"),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": BenefitPlan,
        "read_schema": HRRecordRead,
        "create_schema": _strict_schemas(BenefitPlan, "BenefitPlan")[0],
        "update_schema": _strict_schemas(BenefitPlan, "BenefitPlan")[1],
        "prefix": "/benefit-plans",
        "tags": ["HR · BenefitPlan"],
        "permission_prefix": "hr.benefitplan",
        "entity": "BenefitPlan",
        "search_fields": ("code", "name"),
        "filter_fields": ("status", "plan_type"),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": Course,
        "read_schema": HRRecordRead,
        "create_schema": _strict_schemas(Course, "Course")[0],
        "update_schema": _strict_schemas(Course, "Course")[1],
        "prefix": "/courses",
        "tags": ["HR · Course"],
        "permission_prefix": "hr.course",
        "entity": "Course",
        "search_fields": ("code", "title"),
        "filter_fields": ("status", "mandatory", "category"),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    {
        "model": CompensationBenchmark,
        "read_schema": HRRecordRead,
        "create_schema": _strict_schemas(CompensationBenchmark, "CompensationBenchmark")[0],
        "update_schema": _strict_schemas(CompensationBenchmark, "CompensationBenchmark")[1],
        "prefix": "/compensation-benchmarks",
        "tags": ["HR · CompensationBenchmark"],
        "permission_prefix": "hr.compensationbenchmark",
        "entity": "CompensationBenchmark",
        "search_fields": ("job_family", "grade", "location", "source"),
        "filter_fields": ("status", "job_family"),
        "create_guard": reference_create_guard,
        "update_guard": reference_update_guard,
    },
    _read_only(Goal, "goals", "hr.goal", "Goal", ("title",), filter_fields=("employee_id", "status", "goal_type")),
    _read_only(PerformanceReview, "performance-reviews", "hr.performancereview", "PerformanceReview", (), filter_fields=("review_cycle_id", "employee_id", "status")),
    _read_only(FeedbackEntry, "feedback", "hr.feedback", "FeedbackEntry", ("comments",), filter_fields=("subject_employee_id", "reviewer_employee_id", "status")),
    _read_only(BenefitEnrollment, "benefit-enrollments", "hr.benefitenrollment", "BenefitEnrollment", (), filter_fields=("plan_id", "employee_id", "status")),
    _read_only(ReimbursementClaim, "reimbursement-claims", "hr.reimbursementclaim", "ReimbursementClaim", ("number", "claim_type"), filter_fields=("employee_id", "status", "claim_type")),
    _read_only(EmployeeLoan, "employee-loans", "hr.employeeloan", "EmployeeLoan", ("loan_type",), filter_fields=("employee_id", "status")),
    _read_only(CourseAssignment, "course-assignments", "hr.courseassignment", "CourseAssignment", (), filter_fields=("course_id", "employee_id", "status")),
    _read_only(EmployeeCase, "employee-cases", "hr.employeecase", "EmployeeCase", ("number", "title", "case_type"), filter_fields=("case_type", "status", "confidentiality", "assigned_to_id")),
    _read_only(CaseAction, "case-actions", "hr.caseaction", "CaseAction", ("action_type",), filter_fields=("case_id", "action_type"), soft_delete=False),
    _read_only(HeadcountPlan, "headcount-plans", "hr.headcountplan", "HeadcountPlan", ("title",), filter_fields=("department_id", "financial_year", "status")),
    _read_only(SuccessionPlan, "succession-plans", "hr.successionplan", "SuccessionPlan", (), filter_fields=("position_code", "status", "criticality")),
    _read_only(SuccessionCandidate, "succession-candidates", "hr.successioncandidate", "SuccessionCandidate", (), filter_fields=("plan_id", "employee_id", "readiness", "status")),
):
    _include(**cfg)


from app.modules.hr.hcm_router import router as hcm_router

router.include_router(hcm_router)

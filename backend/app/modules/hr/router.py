import math
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import record_audit
from app.core.crud import build_crud_router
from app.core.deps import require_permissions
from app.core.events import publish
from app.core.exceptions import ConflictError, NotFoundError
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
    recruitment as recruitment_service,
)
from app.modules.hr.field_policy import encrypt_employee_write, serialize_employee
from app.modules.hr.models import (
    AiSignal,
    Application,
    Attendance,
    AttendanceException,
    AttendancePunch,
    Candidate,
    ComplianceReport,
    Department,
    Employee,
    EmployeeDocument,
    HrOutboxEvent,
    Interview,
    JobPosting,
    LeaveBalance,
    LeaveLedger,
    LeavePolicy,
    LeaveRequest,
    Offer,
    PayrollAdjustment,
    PayrollRun,
    Payslip,
    PipelineStage,
    RecruitmentActivity,
    Requisition,
    SalaryComponent,
    SalaryStructure,
    StatutoryChallan,
    StatutoryRule,
    StatutoryRuleSet,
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
    ApplicationStageRequest,
    AttendanceCreate,
    AttendanceExceptionResolveRequest,
    AttendanceRead,
    AttendanceReconcileRequest,
    AttendanceUpdate,
    ComplianceAcknowledgeRequest,
    ComplianceGenerateRequest,
    ComplianceSubmitRequest,
    DepartmentCreate,
    DepartmentRead,
    DepartmentUpdate,
    EmployeeCreate,
    EmployeeExitRequest,
    EmployeeRead,
    EmployeeStatutoryIdsUpdate,
    EmployeeUpdate,
    EsslImportRequest,
    HrNotificationRequest,
    HRRecordCreate,
    HRRecordRead,
    HRRecordUpdate,
    InterviewScorecardRequest,
    LeaveBalanceAdjustRequest,
    LeaveCreate,
    LeaveDecisionRequest,
    LeaveRead,
    LeaveUpdate,
    OfferAcceptRequest,
    OfferCreateRequest,
    OfferDecisionRequest,
    OutboxDispatchRequest,
    PayrollAdjustmentCreate,
    PayrollRunCreate,
    PayrollRunRead,
    PayrollRunUpdate,
    PayslipCreate,
    PayslipPayRequest,
    PayslipRead,
    PayslipUpdate,
    PunchCreate,
    RequisitionDecisionRequest,
    StatutoryChallanCreate,
)
from app.modules.hr.state_machines import next_state
from app.modules.identity.models import User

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
        changes=changes or {},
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
    payload: HRRecordCreate,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)
    data.pop("created_by_id", None)
    if isinstance(data.get("effective_from"), str):
        data["effective_from"] = date.fromisoformat(data["effective_from"])
    if isinstance(data.get("effective_to"), str):
        data["effective_to"] = date.fromisoformat(data["effective_to"])
    if isinstance(data.get("gross_monthly"), str):
        data["gross_monthly"] = Decimal(data["gross_monthly"])
    structure = SalaryStructure(
        tenant_id=employee.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        **data,
    )
    db.add(structure)
    await _audit(db, user, request, "create_salary_structure", "Employee", employee.id, data)
    await db.commit()
    await db.refresh(structure)
    return structure


@router.post("/employees/{employee_id}/exit", response_model=EmployeeRead, tags=["HR · Employees"])
async def exit_employee(
    employee_id: UUID,
    payload: EmployeeExitRequest,
    request: Request,
    user: User = Depends(require_employee_write),
    db: AsyncSession = Depends(get_db),
):
    employee = await _get(db, Employee, employee_id, user)
    changes = payload.model_dump(exclude_unset=True)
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
    result = await attendance_service.import_essl(db, user, payload)
    await _audit(db, user, request, "import", "Attendance", user.id, result)
    await db.commit()
    await _store_idempotent(request, db, user, f"{request.method}:{request.url.path}", key, result)
    await db.commit()
    return result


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
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(payslip, field, value)
    payslip.version += 1
    await _audit(db, user, request, "update", "Payslip", payslip.id, changes)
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
    unverified = [rule.rule_key for rule in rules if (rule.rule_value_json or {}).get("verification") == "UNVERIFIED"]
    if unverified:
        raise ConflictError(f"Unverified statutory rules: {', '.join(sorted(set(unverified)))}")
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
    from app.modules.hr.state_machines import next_state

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
    await db.commit()
    await publish("employee.onboarded", payload)


async def employee_updated(db, user, employee, data, request):
    if "date_of_exit" in data or data.get("status") == "exited":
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
    update_guard=employee_update_guard,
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
)

_RECRUITMENT_RESOURCES = (
    (Requisition, "requisitions", ("role_title", "number")),
    (JobPosting, "jobs", ("title",)),
    (Candidate, "candidates", ("first_name", "last_name", "email")),
    (Application, "applications", ()),
    (Interview, "interviews", ()),
    (Offer, "offers", ("number",)),
)

for model, prefix, search_fields in _RECRUITMENT_RESOURCES:
    _include(
        model=model,
        read_schema=HRRecordRead,
        create_schema=HRRecordCreate,
        update_schema=HRRecordUpdate,
        prefix=f"/recruitment/{prefix}",
        tags=["HR · Recruitment"],
        permission_prefix="hr.recruitment",
        entity=model.__name__,
        search_fields=search_fields,
    )

_GENERIC_RESOURCES = (
    (StatutoryRuleSet, "statutory-rule-sets", "hr.statutoryruleset", "StatutoryRuleSet", ("code", "financial_year")),
    (StatutoryRule, "statutory-rules", "hr.statutoryrule", "StatutoryRule", ("rule_key",)),
    (SalaryComponent, "salary-components", "hr.salarycomponent", "SalaryComponent", ("code", "name")),
    (SalaryStructure, "salary-structures", "hr.salarystructure", "SalaryStructure", ()),
    (TaxDeclaration, "tax-declarations", "hr.taxdeclaration", "TaxDeclaration", ()),
    (EmployeeDocument, "employee-documents", "hr.employeedocument", "EmployeeDocument", ("document_type",)),
    (AttendancePunch, "attendance-punches", "hr.attendancepunch", "AttendancePunch", ("external_id",)),
    (AttendanceException, "attendance-exceptions", "hr.attendanceexception", "AttendanceException", ("exception_type",)),
    (LeavePolicy, "leave-policies", "hr.leavepolicy", "LeavePolicy", ("code", "leave_type")),
    (LeaveBalance, "leave-balances", "hr.leavebalance", "LeaveBalance", ("leave_type", "financial_year")),
    (LeaveLedger, "leave-ledger", "hr.leaveledger", "LeaveLedger", ("transaction_type",)),
    (PayrollAdjustment, "payroll-adjustments", "hr.payrolladjustment", "PayrollAdjustment", ("component_code",)),
    (StatutoryChallan, "statutory-challans", "hr.statutorychallan", "StatutoryChallan", ("rule_type", "period")),
    (ComplianceReport, "compliance-reports", "hr.compliancereport", "ComplianceReport", ("report_type", "period")),
    (Requisition, "requisitions", "hr.requisition", "Requisition", ("role_title", "number")),
    (JobPosting, "job-postings", "hr.jobposting", "JobPosting", ("title",)),
    (Candidate, "candidates", "hr.candidate", "Candidate", ("first_name", "last_name", "email")),
    (PipelineStage, "pipeline-stages", "hr.pipelinestage", "PipelineStage", ("code", "name")),
    (Application, "applications", "hr.application", "Application", ()),
    (Interview, "interviews", "hr.interview", "Interview", ()),
    (Offer, "offers", "hr.offer", "Offer", ("number",)),
    (RecruitmentActivity, "recruitment-activities", "hr.recruitmentactivity", "RecruitmentActivity", ("template_code",)),
    (AiSignal, "ai-signals", "hr.aisignal", "AiSignal", ("signal_type",)),
    (HrOutboxEvent, "outbox", "hr.outbox", "HrOutboxEvent", ("event_name", "status")),
)

for model, prefix, permission_prefix, entity, search_fields in _GENERIC_RESOURCES:
    _include(
        model=model,
        read_schema=HRRecordRead,
        create_schema=HRRecordCreate,
        update_schema=HRRecordUpdate,
        prefix=f"/{prefix}",
        tags=[f"HR · {entity}"],
        permission_prefix=permission_prefix,
        entity=entity,
        search_fields=search_fields,
        soft_delete=not issubclass(model, (AttendancePunch, AttendanceException, LeaveLedger, StatutoryRule, HrOutboxEvent)),
        create_enabled=model not in (HrOutboxEvent,),
        update_enabled=model not in (HrOutboxEvent, LeaveLedger),
        delete_enabled=model not in (HrOutboxEvent,),
    )

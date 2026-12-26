from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.hr.models import (
    Attendance,
    Employee,
    LeaveBalance,
    LeaveLedger,
    LeavePolicy,
    LeaveRequest,
    PayrollRun,
)
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.state_machines import can_transition, next_state
from app.modules.hr.statutory import money
from app.modules.identity.models import User

FINALIZED_STATUSES = ("processed", "paid", "closed")


def financial_year(on_date: date) -> str:
    start = on_date.year if on_date.month >= 4 else on_date.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


async def _assert_period_open(db: AsyncSession, tenant_id: Any, on_date: date) -> None:
    period = on_date.strftime("%Y-%m")
    run = await db.scalar(
        select(PayrollRun.id).where(
            PayrollRun.tenant_id == tenant_id,
            PayrollRun.period == period,
            PayrollRun.status.in_(FINALIZED_STATUSES),
        )
    )
    if run is not None:
        raise ConflictError(f"{period} is finalized; use a payroll adjustment instead")


def _is_working_day(day: date, include_holidays: bool) -> bool:
    if include_holidays:
        return True
    return day.weekday() < 5


def compute_leave_days(
    start_date: date,
    end_date: date,
    *,
    is_half_day: bool = False,
    include_holidays: bool = False,
) -> Decimal:
    if end_date < start_date:
        raise ValidationError("end_date must not precede start_date")
    if is_half_day:
        if start_date != end_date:
            raise ValidationError("Half-day leave must start and end on the same day")
        return Decimal("0.5")
    count = 0
    current = start_date
    while current <= end_date:
        if _is_working_day(current, include_holidays):
            count += 1
        current = date.fromordinal(current.toordinal() + 1)
    if count <= 0:
        raise ValidationError("Leave range contains no working days")
    return Decimal(count)


async def _policy_for_request(
    db: AsyncSession, tenant_id: Any, leave: LeaveRequest
) -> LeavePolicy | None:
    if leave.policy_id is not None:
        policy = await db.scalar(
            select(LeavePolicy).where(
                LeavePolicy.id == leave.policy_id,
                LeavePolicy.tenant_id == tenant_id,
            )
        )
        if policy is None:
            raise ValidationError("Leave policy does not belong to this tenant")
        return policy
    return await db.scalar(
        select(LeavePolicy)
        .where(
            LeavePolicy.tenant_id == tenant_id,
            LeavePolicy.leave_type == leave.leave_type,
            LeavePolicy.status == "active",
        )
        .order_by(LeavePolicy.created_at.desc())
    )


async def get_balance(
    db: AsyncSession, tenant_id: Any, employee_id: Any, leave_type: str, fy: str
) -> LeaveBalance:
    balance = await db.scalar(
        select(LeaveBalance).where(
            LeaveBalance.tenant_id == tenant_id,
            LeaveBalance.employee_id == employee_id,
            LeaveBalance.leave_type == leave_type,
            LeaveBalance.financial_year == fy,
        )
    )
    if balance is None:
        balance = LeaveBalance(
            tenant_id=tenant_id,
            employee_id=employee_id,
            leave_type=leave_type,
            financial_year=fy,
            opening=Decimal("0"),
            accrued=Decimal("0"),
            used=Decimal("0"),
            pending=Decimal("0"),
            adjustment=Decimal("0"),
            available=Decimal("0"),
        )
        db.add(balance)
        await db.flush()
    return balance


def recompute_balance(balance: LeaveBalance) -> None:
    balance.available = (
        balance.opening
        + balance.accrued
        + balance.adjustment
        - balance.used
        - balance.pending
    )
    balance.version += 1


async def add_ledger(
    db: AsyncSession,
    tenant_id: Any,
    employee_id: Any,
    leave_type: str,
    fy: str,
    transaction_type: str,
    days: Decimal,
    *,
    reference_type: str | None = None,
    reference_id: Any = None,
    notes: str | None = None,
) -> LeaveLedger:
    balance = await get_balance(db, tenant_id, employee_id, leave_type, fy)
    entry = LeaveLedger(
        tenant_id=tenant_id,
        created_by_id=None,
        employee_id=employee_id,
        leave_type=leave_type,
        financial_year=fy,
        transaction_type=transaction_type,
        days=days,
        reference_type=reference_type,
        reference_id=reference_id,
        notes=notes,
        balance_after=Decimal("0"),
    )
    if transaction_type == "opening":
        balance.opening += days
    elif transaction_type == "accrual":
        balance.accrued += days
    elif transaction_type == "adjustment":
        balance.adjustment += days
    elif transaction_type == "encashment":
        balance.adjustment -= days
    elif transaction_type == "encashment_reverse":
        balance.adjustment += days
    elif transaction_type == "pending":
        balance.pending += days
    elif transaction_type == "consume":
        balance.pending = max(Decimal("0"), balance.pending - days)
        balance.used += days
    elif transaction_type in ("cancel", "reject", "release"):
        balance.pending = max(Decimal("0"), balance.pending - days)
    elif transaction_type == "reverse_consumption":
        balance.used = max(Decimal("0"), balance.used - days)
    else:
        raise ValidationError(f"Unsupported leave ledger transaction: {transaction_type}")
    recompute_balance(balance)
    entry.balance_after = balance.available
    db.add(entry)
    await db.flush()
    return entry


async def _has_overlap(
    db: AsyncSession, leave: LeaveRequest, *, exclude_id: Any = None
) -> bool:
    stmt = select(LeaveRequest.id).where(
        LeaveRequest.tenant_id == leave.tenant_id,
        LeaveRequest.employee_id == leave.employee_id,
        LeaveRequest.status.in_(("pending", "approved", "consumed")),
        LeaveRequest.start_date <= leave.end_date,
        LeaveRequest.end_date >= leave.start_date,
    )
    if exclude_id is not None:
        stmt = stmt.where(LeaveRequest.id != exclude_id)
    return (await db.scalar(stmt.limit(1))) is not None


async def create_leave_request(
    db: AsyncSession, user: User, data: dict[str, Any]
) -> LeaveRequest:
    employee = await db.scalar(
        select(Employee).where(
            Employee.id == data["employee_id"],
            Employee.tenant_id == user.tenant_id,
        )
    )
    if employee is None:
        raise NotFoundError("Employee not found")
    leave = LeaveRequest(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        employee_id=employee.id,
        leave_type=data.get("leave_type") or "casual",
        start_date=data["start_date"],
        end_date=data["end_date"],
        reason=data.get("reason"),
        status="draft",
        policy_id=data.get("policy_id"),
        is_half_day=bool(data.get("is_half_day", False)),
        half_day_part=data.get("half_day_part"),
        attachment_document_id=data.get("attachment_document_id"),
    )
    if leave.is_half_day and not leave.half_day_part:
        raise ValidationError("half_day_part is required for half-day leave")
    policy = await _policy_for_request(db, leave.tenant_id, leave)
    if policy is not None:
        if policy.status != "active":
            raise ValidationError("Leave policy is not active")
        if policy.leave_type != leave.leave_type:
            raise ValidationError("Leave policy does not match leave type")
        leave.policy_id = policy.id
    leave.days = compute_leave_days(
        leave.start_date,
        leave.end_date,
        is_half_day=leave.is_half_day,
        include_holidays=bool(policy.include_holidays) if policy else False,
    )
    if await _has_overlap(db, leave):
        raise ConflictError("Leave request overlaps an existing pending or approved request")
    db.add(leave)
    await db.flush()
    if data.get("status") == "pending":
        await submit_leave(db, user, leave)
    return leave


async def update_leave_request(
    db: AsyncSession, user: User, leave: LeaveRequest, data: dict[str, Any]
) -> LeaveRequest:
    if leave.status != "draft":
        raise ConflictError("Only draft leave requests can be edited")
    for field in (
        "leave_type",
        "start_date",
        "end_date",
        "reason",
        "policy_id",
        "is_half_day",
        "half_day_part",
        "attachment_document_id",
    ):
        if field in data:
            setattr(leave, field, data[field])
    if leave.end_date < leave.start_date:
        raise ValidationError("end_date must not precede start_date")
    if leave.is_half_day and not leave.half_day_part:
        raise ValidationError("half_day_part is required for half-day leave")
    policy = await _policy_for_request(db, leave.tenant_id, leave)
    if policy is not None:
        if policy.status != "active":
            raise ValidationError("Leave policy is not active")
        if policy.leave_type != leave.leave_type:
            raise ValidationError("Leave policy does not match leave type")
        leave.policy_id = policy.id
    leave.days = compute_leave_days(
        leave.start_date,
        leave.end_date,
        is_half_day=leave.is_half_day,
        include_holidays=bool(policy.include_holidays) if policy else False,
    )
    if await _has_overlap(db, leave, exclude_id=leave.id):
        raise ConflictError("Leave request overlaps an existing pending or approved request")
    leave.version += 1
    await db.flush()
    return leave


async def submit_leave(db: AsyncSession, user: User, leave: LeaveRequest) -> LeaveRequest:
    await _assert_period_open(db, leave.tenant_id, leave.start_date)
    await _assert_period_open(db, leave.tenant_id, leave.end_date)
    if leave.status == "pending":
        return leave
    if not can_transition("LeaveRequest", leave.status, "submit"):
        raise ConflictError("Only draft leave requests can be submitted")
    if leave.end_date < leave.start_date:
        raise ValidationError("end_date must not precede start_date")
    policy = await _policy_for_request(db, leave.tenant_id, leave)
    if policy is not None:
        if policy.status != "active":
            raise ValidationError("Leave policy is not active")
        if policy.leave_type != leave.leave_type:
            raise ValidationError("Leave policy does not match leave type")
        leave.policy_id = policy.id
    leave.days = compute_leave_days(
        leave.start_date,
        leave.end_date,
        is_half_day=leave.is_half_day,
        include_holidays=bool(policy.include_holidays) if policy else False,
    )
    if await _has_overlap(db, leave, exclude_id=leave.id):
        raise ConflictError("Leave request overlaps an existing pending or approved request")
    if leave.leave_type not in ("unpaid", "loss_of_pay"):
        fy = financial_year(leave.start_date)
        balance = await get_balance(db, leave.tenant_id, leave.employee_id, leave.leave_type, fy)
        if balance.available < leave.days:
            raise ConflictError(f"Insufficient {leave.leave_type} leave balance")
        await add_ledger(
            db,
            leave.tenant_id,
            leave.employee_id,
            leave.leave_type,
            fy,
            "pending",
            leave.days,
            reference_type="LeaveRequest",
            reference_id=leave.id,
        )
    leave.status = next_state("LeaveRequest", leave.status, "submit")
    leave.version += 1
    await db.flush()
    return leave


async def sync_leave_attendance(
    db: AsyncSession, user: User, leave: LeaveRequest, *, apply: bool
) -> None:
    policy = await _policy_for_request(db, leave.tenant_id, leave)
    include_holidays = bool(policy.include_holidays) if policy else False
    current = leave.start_date
    while current <= leave.end_date:
        if not _is_working_day(current, include_holidays):
            current = date.fromordinal(current.toordinal() + 1)
            continue
        summary = await db.scalar(
            select(Attendance).where(
                Attendance.tenant_id == leave.tenant_id,
                Attendance.employee_id == leave.employee_id,
                Attendance.work_date == current,
            )
        )
        if apply:
            if summary is None:
                summary = Attendance(
                    tenant_id=leave.tenant_id,
                    created_by_id=user.id,
                    employee_id=leave.employee_id,
                    work_date=current,
                    status="leave",
                    source="leave",
                    notes=f"Leave request {leave.id}",
                )
                db.add(summary)
            elif summary.source == "leave" or (
                not summary.worked_minutes and summary.first_punch_at is None
            ):
                summary.status = "leave"
                summary.source = "leave"
                summary.notes = f"Leave request {leave.id}"
                summary.version = (summary.version or 0) + 1
        else:
            if summary is not None and summary.source == "leave" and not summary.worked_minutes:
                await db.delete(summary)
        current = date.fromordinal(current.toordinal() + 1)
    await db.flush()


async def approve_leave(
    db: AsyncSession, user: User, leave: LeaveRequest, *, reason: str | None = None
) -> LeaveRequest:
    if leave.status == "approved":
        return leave
    if not can_transition("LeaveRequest", leave.status, "approve"):
        raise ConflictError("Only pending leave requests can be approved")
    await _assert_period_open(db, leave.tenant_id, leave.start_date)
    employee = await db.get(Employee, leave.employee_id)
    if (
        employee is not None
        and employee.user_id is not None
        and employee.user_id == user.id
        and not user.is_superuser
    ):
        raise ForbiddenError("Employees cannot approve their own leave requests")
    if leave.leave_type not in ("unpaid", "loss_of_pay"):
        fy = financial_year(leave.start_date)
        balance = await get_balance(db, leave.tenant_id, leave.employee_id, leave.leave_type, fy)
        if balance.used + balance.pending < leave.days and balance.available < leave.days:
            raise ConflictError(f"Insufficient {leave.leave_type} leave balance")
        await add_ledger(
            db,
            leave.tenant_id,
            leave.employee_id,
            leave.leave_type,
            fy,
            "consume",
            leave.days,
            reference_type="LeaveRequest",
            reference_id=leave.id,
            notes=reason,
        )
        leave.balance_after = balance.available
    leave.status = next_state("LeaveRequest", leave.status, "approve")
    leave.approved_by_id = user.id
    leave.approved_at = datetime.now(timezone.utc)
    leave.rejection_reason = None
    leave.version += 1
    await sync_leave_attendance(db, user, leave, apply=True)
    await db.flush()
    await enqueue_event(
        db,
        user,
        "leave.approved",
        "LeaveRequest",
        leave.id,
        leave_payload(leave),
        idempotency_key=f"leave.approved:{leave.id}",
        immediate=True,
    )
    return leave


async def consume_leave(db: AsyncSession, user: User, leave: LeaveRequest) -> LeaveRequest:
    if leave.status == "consumed":
        return leave
    if not can_transition("LeaveRequest", leave.status, "consume"):
        raise ConflictError("Only approved leave requests can be consumed")
    leave.status = next_state("LeaveRequest", leave.status, "consume")
    leave.version += 1
    await db.flush()
    return leave


async def reject_leave(
    db: AsyncSession, user: User, leave: LeaveRequest, *, reason: str | None = None
) -> LeaveRequest:
    if leave.status in ("rejected", "cancelled"):
        return leave
    if not can_transition("LeaveRequest", leave.status, "reject"):
        raise ConflictError("Only pending leave requests can be rejected")
    if leave.leave_type not in ("unpaid", "loss_of_pay"):
        await add_ledger(
            db,
            leave.tenant_id,
            leave.employee_id,
            leave.leave_type,
            financial_year(leave.start_date),
            "reject",
            leave.days,
            reference_type="LeaveRequest",
            reference_id=leave.id,
            notes=reason,
        )
    leave.status = next_state("LeaveRequest", leave.status, "reject")
    leave.rejection_reason = reason
    leave.version += 1
    await db.flush()
    return leave


async def cancel_leave(
    db: AsyncSession, user: User, leave: LeaveRequest, *, reason: str | None = None
) -> LeaveRequest:
    if leave.status == "cancelled":
        return leave
    if leave.status not in ("pending", "approved"):
        raise ConflictError("Only pending or approved leave requests can be cancelled")
    await _assert_period_open(db, leave.tenant_id, leave.start_date)
    if leave.leave_type not in ("unpaid", "loss_of_pay"):
        transaction = "cancel" if leave.status == "pending" else "reverse_consumption"
        await add_ledger(
            db,
            leave.tenant_id,
            leave.employee_id,
            leave.leave_type,
            financial_year(leave.start_date),
            transaction,
            leave.days,
            reference_type="LeaveRequest",
            reference_id=leave.id,
            notes=reason,
        )
    was_approved = leave.status == "approved"
    leave.status = next_state("LeaveRequest", leave.status, "cancel")
    leave.cancelled_at = datetime.now(timezone.utc)
    leave.rejection_reason = reason
    leave.version += 1
    if was_approved:
        await sync_leave_attendance(db, user, leave, apply=False)
    await db.flush()
    return leave


async def adjust_balance(
    db: AsyncSession,
    user: User,
    *,
    tenant_id: Any,
    employee_id: Any,
    leave_type: str,
    fy: str,
    days: Decimal,
    notes: str | None = None,
) -> LeaveBalance:
    employee = await db.scalar(
        select(Employee).where(
            Employee.id == employee_id,
            Employee.tenant_id == tenant_id,
        )
    )
    if employee is None:
        raise ValidationError("Employee not found")
    await add_ledger(
        db,
        tenant_id,
        employee_id,
        leave_type,
        fy,
        "adjustment",
        days,
        reference_type="User",
        reference_id=user.id,
        notes=notes,
    )
    return await get_balance(db, tenant_id, employee_id, leave_type, fy)


async def accrue_policy(
    db: AsyncSession,
    user: User,
    policy: LeavePolicy,
    *,
    fy: str,
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of = as_of or date.today()
    if policy.status not in ("active", "approved"):
        raise ConflictError("Only active leave policies can accrue balances")
    rows = list(
        (
            await db.scalars(
                select(Employee).where(
                    Employee.tenant_id == policy.tenant_id,
                    Employee.is_active.is_(True),
                )
            )
        ).all()
    )
    month_key = f"accrual:{fy}:{as_of.strftime('%Y-%m')}"
    accrued = 0
    for employee in rows:
        if employee.date_of_joining and employee.date_of_joining > as_of:
            continue
        if employee.date_of_exit and employee.date_of_exit < as_of:
            continue
        current = await get_balance(
            db, policy.tenant_id, employee.id, policy.leave_type, fy
        )
        existing = await db.scalar(
            select(LeaveLedger.id).where(
                LeaveLedger.tenant_id == policy.tenant_id,
                LeaveLedger.employee_id == employee.id,
                LeaveLedger.leave_type == policy.leave_type,
                LeaveLedger.financial_year == fy,
                LeaveLedger.transaction_type == "accrual",
                LeaveLedger.notes == month_key,
            )
        )
        if existing is not None:
            continue
        if policy.max_days is not None and current.accrued >= policy.max_days:
            continue
        await add_ledger(
            db,
            policy.tenant_id,
            employee.id,
            policy.leave_type,
            fy,
            "accrual",
            money(policy.accrual_rate),
            reference_type="LeavePolicy",
            reference_id=policy.id,
            notes=month_key,
        )
        accrued += 1
    return {
        "policy_id": str(policy.id),
        "financial_year": fy,
        "employees_accrued": accrued,
        "days_per_employee": str(policy.accrual_rate),
        "period": as_of.strftime("%Y-%m"),
    }


async def initialize_balances(
    db: AsyncSession, user: User, employee: Employee
) -> list[LeaveBalance]:
    if employee.tenant_id is None:
        return []
    policies = list(
        (
            await db.scalars(
                select(LeavePolicy).where(
                    LeavePolicy.tenant_id == employee.tenant_id,
                    LeavePolicy.status == "active",
                )
            )
        ).all()
    )
    fy = financial_year(employee.date_of_joining or date.today())
    balances: list[LeaveBalance] = []
    for policy in policies:
        balance = await get_balance(
            db, employee.tenant_id, employee.id, policy.leave_type, fy
        )
        if balance.opening or balance.accrued or balance.used or balance.adjustment:
            balances.append(balance)
            continue
        opening = policy.max_days
        if opening is None:
            opening = money(policy.accrual_rate) * 12
        balance.opening = opening
        recompute_balance(balance)
        await add_ledger(
            db,
            employee.tenant_id,
            employee.id,
            policy.leave_type,
            fy,
            "opening",
            opening,
            reference_type="LeavePolicy",
            reference_id=policy.id,
        )
        balances.append(balance)
    await db.flush()
    return balances


def leave_payload(leave: LeaveRequest) -> dict[str, Any]:
    return {
        "leave_request_id": str(leave.id),
        "employee_id": str(leave.employee_id),
        "leave_type": leave.leave_type,
        "start_date": leave.start_date.isoformat(),
        "end_date": leave.end_date.isoformat(),
        "days": str(leave.days),
        "status": leave.status,
    }

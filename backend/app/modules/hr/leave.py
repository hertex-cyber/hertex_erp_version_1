from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import (
    Employee,
    LeaveBalance,
    LeaveLedger,
    LeavePolicy,
    LeaveRequest,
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
    from app.modules.hr.models import PayrollRun

    period = on_date.strftime("%Y-%m")
    run = await db.scalar(
        select(PayrollRun).where(
            PayrollRun.tenant_id == tenant_id,
            PayrollRun.period == period,
            PayrollRun.status.in_(FINALIZED_STATUSES),
        )
    )
    if run is not None:
        raise ConflictError(f"{period} is finalized; use a payroll adjustment instead")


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
    if transaction_type in ("opening", "accrual", "adjustment", "encashment_reverse"):
        balance.opening += days if transaction_type == "opening" else Decimal("0")
        balance.accrued += days if transaction_type == "accrual" else Decimal("0")
        balance.adjustment += days if transaction_type == "adjustment" else Decimal("0")
    elif transaction_type in ("pending", "consume"):
        if transaction_type == "pending":
            balance.pending += days
        else:
            balance.pending = max(Decimal("0"), balance.pending - days)
            balance.used += days
    elif transaction_type in ("cancel", "reject"):
        balance.pending = max(Decimal("0"), balance.pending - days)
    recompute_balance(balance)
    entry.balance_after = balance.available
    db.add(entry)
    await db.flush()
    return entry


async def submit_leave(db: AsyncSession, user: User, leave: LeaveRequest) -> LeaveRequest:
    await _assert_period_open(db, leave.tenant_id, leave.start_date)
    await _assert_period_open(db, leave.tenant_id, leave.end_date)
    if leave.status == "pending":
        return leave
    if not can_transition("LeaveRequest", leave.status, "submit"):
        raise ConflictError("Only draft leave requests can be submitted")
    if leave.end_date < leave.start_date:
        raise ValidationError("end_date must not precede start_date")
    policy = None
    if leave.policy_id is not None:
        policy = await db.get(LeavePolicy, leave.policy_id)
    leave_type = leave.leave_type
    if policy is not None and policy.leave_type != leave_type:
        raise ValidationError("Leave policy does not match leave type")
    if leave_type not in ("unpaid", "loss_of_pay"):
        fy = financial_year(leave.start_date)
        balance = await get_balance(db, leave.tenant_id, leave.employee_id, leave_type, fy)
        if balance.available < leave.days:
            raise ConflictError(f"Insufficient {leave_type} leave balance")
        await add_ledger(
            db,
            leave.tenant_id,
            leave.employee_id,
            leave_type,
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


async def approve_leave(
    db: AsyncSession, user: User, leave: LeaveRequest, *, reason: str | None = None
) -> LeaveRequest:
    if leave.status == "approved":
        return leave
    if not can_transition("LeaveRequest", leave.status, "approve"):
        raise ConflictError("Only pending leave requests can be approved")
    await _assert_period_open(db, leave.tenant_id, leave.start_date)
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
    if leave.status == "pending" and leave.leave_type not in ("unpaid", "loss_of_pay"):
        await add_ledger(
            db,
            leave.tenant_id,
            leave.employee_id,
            leave.leave_type,
            financial_year(leave.start_date),
            "cancel",
            leave.days,
            reference_type="LeaveRequest",
            reference_id=leave.id,
            notes=reason,
        )
    leave.status = next_state("LeaveRequest", leave.status, "cancel")
    leave.cancelled_at = datetime.now(timezone.utc)
    leave.rejection_reason = reason
    leave.version += 1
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
    accrued = 0
    for employee in rows:
        if employee.date_of_joining and employee.date_of_joining > as_of:
            continue
        if policy.max_days is not None:
            current = await get_balance(
                db, policy.tenant_id, employee.id, policy.leave_type, fy
            )
            if current.accrued >= policy.max_days:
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
        )
        accrued += 1
    return {
        "policy_id": str(policy.id),
        "financial_year": fy,
        "employees_accrued": accrued,
        "days_per_employee": str(policy.accrual_rate),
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

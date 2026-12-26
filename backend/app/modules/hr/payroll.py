from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.finance.service import (
    post_payslip_accrual_journal,
    post_payslip_reversal_journal,
    post_payroll_adjustment_journal,
    post_payroll_journal,
    post_payroll_payment_journal,
    reverse_payroll_payment_journal,
)
from app.modules.hr.models import (
    Attendance,
    Employee,
    LeaveRequest,
    PayrollAdjustment,
    PayrollRun,
    Payslip,
    SalaryStructure,
    StatutoryRuleSet,
    TaxDeclaration,
)
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.schemas import PayslipPayRequest
from app.modules.hr.state_machines import can_transition, next_state
from app.modules.hr.statutory import (
    REQUIRED_RULE_KEYS,
    ResolvedRules,
    compute_statutory,
    financial_year,
    money,
    resolve_rule_set,
)
from app.modules.identity.models import User
from app.modules.settings.numbering import document_number

FINALIZED_STATUSES = ("processed", "paid", "closed")


def payroll_date(period: str) -> date:
    year, month = (int(part) for part in period.split("-"))
    return date(year, month, monthrange(year, month)[1])


def period_bounds(period: str) -> tuple[date, date]:
    year, month = (int(part) for part in period.split("-"))
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def _json_values(values: dict[str, Any]) -> dict[str, str]:
    return {key: str(value) for key, value in values.items()}


def _has_permission(user: User, permission: str) -> bool:
    has = getattr(user, "has_permission", None)
    if callable(has):
        return bool(has(permission))
    permissions = getattr(user, "permissions", None)
    if isinstance(permissions, dict):
        return permission in permissions
    if permissions is not None:
        return any(getattr(item, "code", None) == permission for item in permissions)
    return False


def _is_weekday(day: date) -> bool:
    return day.weekday() < 5


def _weekday_count(start: date, end: date) -> int:
    if end < start:
        return 0
    count = 0
    current = start
    while current <= end:
        if _is_weekday(current):
            count += 1
        current = date.fromordinal(current.toordinal() + 1)
    return count


async def _salary_structure(
    db: AsyncSession, tenant_id: Any, employee_id: Any, on_date: date
) -> SalaryStructure | None:
    rows = list(
        (
            await db.scalars(
                select(SalaryStructure).where(
                    SalaryStructure.tenant_id == tenant_id,
                    SalaryStructure.employee_id == employee_id,
                    SalaryStructure.status.in_(("active", "approved")),
                    SalaryStructure.effective_from <= on_date,
                )
            )
        ).all()
    )
    rows = [row for row in rows if row.effective_to is None or row.effective_to >= on_date]
    if not rows:
        return None
    return max(rows, key=lambda row: row.effective_from)


async def _tax_declaration(
    db: AsyncSession, tenant_id: Any, employee_id: Any, period: str
) -> TaxDeclaration | None:
    on_date = payroll_date(period)
    fy = financial_year(on_date)
    return await db.scalar(
        select(TaxDeclaration).where(
            TaxDeclaration.tenant_id == tenant_id,
            TaxDeclaration.employee_id == employee_id,
            TaxDeclaration.financial_year == fy,
            TaxDeclaration.status.in_(("submitted", "verified")),
        )
    )


async def _ytd_values(
    db: AsyncSession, tenant_id: Any, employee_id: Any, period: str, current_payslip_id: Any = None
) -> tuple[Decimal, Decimal]:
    on_date = payroll_date(period)
    fy = financial_year(on_date)
    rows = list(
        (
            await db.scalars(
                select(Payslip)
                .join(PayrollRun, PayrollRun.id == Payslip.payroll_run_id)
                .where(
                    Payslip.tenant_id == tenant_id,
                    Payslip.employee_id == employee_id,
                    Payslip.status != "void",
                    PayrollRun.period >= f"{fy[:4]}-04",
                    PayrollRun.period <= period,
                )
            )
        ).all()
    )
    tds = Decimal("0")
    pt = Decimal("0")
    for row in rows:
        if current_payslip_id is not None and row.id == current_payslip_id:
            continue
        if row.payroll_run_id:
            run_period = await db.scalar(
                select(PayrollRun.period).where(PayrollRun.id == row.payroll_run_id)
            )
            if run_period == period:
                continue
        tds += Decimal(row.tds or 0)
        pt += Decimal((row.employee_deductions_json or {}).get("professional_tax", 0))
    return tds, pt


async def _attendance_inputs(
    db: AsyncSession,
    tenant_id: Any,
    employee_id: Any,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    rows = list(
        (
            await db.scalars(
                select(Attendance).where(
                    Attendance.tenant_id == tenant_id,
                    Attendance.employee_id == employee_id,
                    Attendance.work_date >= start_date,
                    Attendance.work_date <= end_date,
                )
            )
        ).all()
    )
    leaves = list(
        (
            await db.scalars(
                select(LeaveRequest).where(
                    LeaveRequest.tenant_id == tenant_id,
                    LeaveRequest.employee_id == employee_id,
                    LeaveRequest.status.in_(("approved", "consumed")),
                    LeaveRequest.start_date <= end_date,
                    LeaveRequest.end_date >= start_date,
                )
            )
        ).all()
    )
    lop_days = Decimal("0")
    overtime_minutes = 0
    attendance_days = 0
    for row in rows:
        if row.work_date.weekday() >= 5:
            continue
        attendance_days += 1
        overtime_minutes += max(0, int(row.overtime_minutes or 0))
        if row.status == "absent":
            lop_days += Decimal("1")
        elif row.status == "half_day":
            lop_days += Decimal("0.5")
        elif row.status == "leave":
            leave_type = None
            for leave in leaves:
                if leave.start_date <= row.work_date <= leave.end_date:
                    leave_type = leave.leave_type
                    break
            if leave_type in ("unpaid", "loss_of_pay"):
                lop_days += Decimal("1")
    return {
        "lop_days": lop_days,
        "overtime_minutes": overtime_minutes,
        "attendance_days": attendance_days,
    }


async def generate_payroll(
    db: AsyncSession, user: User, run: PayrollRun, *, request: Any = None
) -> PayrollRun:
    if run.status in ("processed", "paid", "closed"):
        return run
    if run.status not in ("draft", "generating", "failed"):
        raise ConflictError("Only draft payroll runs can be generated")
    if run.tenant_id is None:
        raise ConflictError("Payroll run must belong to a tenant")
    on_date = payroll_date(run.period)
    period_start, period_end = period_bounds(run.period)
    cutoff = run.cut_off_date or period_end
    if cutoff > period_end:
        cutoff = period_end
    if cutoff < period_start:
        raise ValidationError("cut_off_date cannot precede the payroll period")
    if run.number is None:
        run.number = await document_number(
            db,
            key="payroll_run",
            tenant_id=run.tenant_id,
            user=user,
            on_date=on_date,
            document_type="PayrollRun",
            document_id=run.id,
        )
    if run.status == "draft":
        run.status = next_state("PayrollRun", run.status, "generate")
    await db.flush()

    employees = list(
        (
            await db.scalars(
                select(Employee).where(
                    Employee.tenant_id == run.tenant_id,
                    Employee.is_active.is_(True),
                    Employee.status.in_(("active", "on_leave", "notice_period")),
                )
            )
        ).all()
    )
    eligible: list[tuple[Employee, date, date]] = []
    for employee in employees:
        join = max(period_start, employee.date_of_joining or period_start)
        exit_date = min(cutoff, employee.date_of_exit) if employee.date_of_exit else cutoff
        if employee.date_of_joining and employee.date_of_joining > cutoff:
            continue
        if exit_date < join:
            continue
        eligible.append((employee, join, exit_date))
    if not eligible:
        raise ConflictError("Payroll cannot be generated without eligible employees")

    await db.execute(
        delete(Payslip).where(
            Payslip.tenant_id == run.tenant_id,
            Payslip.payroll_run_id == run.id,
            Payslip.status.in_(("generated", "reviewed")),
        )
    )
    totals = {
        "gross": Decimal("0"),
        "deductions": Decimal("0"),
        "net": Decimal("0"),
        "employer_cost": Decimal("0"),
    }
    component_totals: dict[str, Decimal] = {}
    validation_errors: list[str] = []
    rule_set_ids: set[Any] = set()
    any_attendance = False
    total_period_workdays = _weekday_count(period_start, period_end)

    for employee, join_date, exit_date in eligible:
        state_code = employee.pt_state or employee.pf_state
        if state_code in {"", "NA", "NONE", "ALL"}:
            state_code = None
        try:
            resolved: ResolvedRules = await resolve_rule_set(
                db,
                run.tenant_id,
                on_date,
                rule_set_id=run.rule_set_id,
                state_code=None if run.rule_set_id else state_code,
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if resolved.rule_set is None:
            raise ValidationError(
                "An active statutory rule set is required before generating payroll"
            )
        rule_set_ids.add(resolved.rule_set.id)
        structure = await _salary_structure(db, run.tenant_id, employee.id, on_date)
        components = structure.component_amounts_json if structure else {}
        monthly_gross = money(
            components.get("gross_monthly")
            or sum((money(value) for value in components.values()), Decimal("0"))
            or employee.salary
            or 0
        )
        eligible_workdays = _weekday_count(join_date, exit_date)
        inputs = await _attendance_inputs(
            db, run.tenant_id, employee.id, join_date, exit_date
        )
        any_attendance = any_attendance or inputs["attendance_days"] > 0
        lop_days = min(Decimal(eligible_workdays), inputs["lop_days"])
        if total_period_workdays > 0:
            payable_days = max(
                Decimal("0"), Decimal(eligible_workdays) - lop_days
            )
            prorated_gross = monthly_gross * payable_days / Decimal(total_period_workdays)
        else:
            payable_days = Decimal("0")
            prorated_gross = Decimal("0")
        overtime_pay = Decimal("0")
        if inputs["overtime_minutes"] > 0 and total_period_workdays > 0:
            hourly = monthly_gross / Decimal(total_period_workdays * 8)
            overtime_pay = hourly * Decimal(inputs["overtime_minutes"]) / Decimal(60) * Decimal("1.5")
        payroll_gross = money(prorated_gross + overtime_pay)

        declaration = await _tax_declaration(db, run.tenant_id, employee.id, run.period)
        if declaration is not None:
            from app.modules.hr.tax import payroll_declaration

            declaration_json = payroll_declaration(declaration)
        else:
            declaration_json = {}
        ytd_tds, ytd_pt = await _ytd_values(db, run.tenant_id, employee.id, run.period)
        fy_month = ((on_date.month - 4) % 12) + 1
        months_remaining = 13 - fy_month if (ytd_tds > 0 or ytd_pt > 0) else 12
        computation = compute_statutory(
            employee,
            payroll_gross,
            resolved,
            declaration_json,
            months_remaining=months_remaining,
            ytd_tds=ytd_tds,
            ytd_pt=ytd_pt,
        )
        validation_errors.extend(
            f"{employee.employee_code}:{item}" for item in computation.validation_errors
        )
        earnings = dict(computation.earnings)
        earnings["basic"] = prorated_gross
        if overtime_pay > 0:
            earnings["overtime"] = overtime_pay
        number = await document_number(
            db,
            key="payslip",
            tenant_id=run.tenant_id,
            user=user,
            on_date=on_date,
            document_type="Payslip",
            idempotency_key=f"payslip:{run.id}:{employee.id}",
        )
        payslip = Payslip(
            tenant_id=run.tenant_id,
            created_by_id=user.id,
            number=number,
            payslip_number=number,
            payroll_run_id=run.id,
            employee_id=employee.id,
            rule_snapshot_id=resolved.rule_set.id,
            salary_structure_snapshot_id=structure.id if structure else None,
            rule_snapshot_json=jsonable_encoder(
                {
                    **computation.rule_snapshot,
                    "attendance": {
                        "total_working_days": total_period_workdays,
                        "eligible_working_days": eligible_workdays,
                        "payable_days": str(payable_days),
                        "lop_days": str(lop_days),
                        "overtime_minutes": inputs["overtime_minutes"],
                        "attendance_applied": inputs["attendance_days"] > 0,
                    },
                }
            ),
            status="generated",
            currency=structure.currency if structure else "INR",
            cost_center_code=employee.cost_center_code,
            earnings_json=jsonable_encoder(_json_values(earnings)),
            employee_deductions_json=jsonable_encoder(_json_values(computation.employee_deductions)),
            employer_contributions_json=jsonable_encoder(
                _json_values(computation.employer_contributions)
            ),
            gross=computation.gross,
            pf=computation.employee_deductions.get("pf_employee", Decimal("0")),
            esi=computation.employee_deductions.get("esi_employee", Decimal("0")),
            tds=computation.employee_deductions.get("tds", Decimal("0")),
            other_deductions=computation.employee_deductions.get("professional_tax", Decimal("0")),
            total_employee_deductions=computation.total_employee_deductions,
            net_payable=computation.net_payable,
            employer_cost=computation.employer_cost,
            net=computation.net_payable,
        )
        db.add(payslip)
        totals["gross"] += computation.gross
        totals["deductions"] += computation.total_employee_deductions
        totals["net"] += computation.net_payable
        totals["employer_cost"] += computation.employer_cost
        for key, amount in {
            **earnings,
            **computation.employee_deductions,
            **computation.employer_contributions,
        }.items():
            component_totals[key] = component_totals.get(key, Decimal("0")) + amount

    if len(rule_set_ids) == 1:
        run.rule_set_id = next(iter(rule_set_ids))
    run.attendance_applied = any_attendance
    run.employee_count = len(eligible)
    run.total_gross = totals["gross"]
    run.total_deductions = totals["deductions"]
    run.total_net = totals["net"]
    run.total_employer_cost = totals["employer_cost"]
    run.component_totals_json = jsonable_encoder(_json_values(component_totals))
    run.validation_errors_json = {"errors": sorted(set(validation_errors))}
    run.generated_at = datetime.now(timezone.utc)
    if run.status == "generating":
        run.status = next_state("PayrollRun", run.status, "review")
    await db.flush()
    await enqueue_event(
        db,
        user,
        "payroll.generated",
        "PayrollRun",
        run.id,
        {
            "payroll_run_id": str(run.id),
            "period": run.period,
            "employee_count": run.employee_count,
            "total_net": str(run.total_net),
        },
        idempotency_key=f"payroll.generated:{run.id}:{run.version}",
        correlation_id=run.number,
    )
    return run


async def review_payroll(db: AsyncSession, user: User, run: PayrollRun) -> PayrollRun:
    if run.status == "review":
        return run
    if run.status == "generating":
        run.status = next_state("PayrollRun", run.status, "review")
        await db.flush()
        return run
    raise ConflictError("Only generated payroll runs can be reviewed")


async def revert_payroll(db: AsyncSession, user: User, run: PayrollRun) -> PayrollRun:
    if run.status == "draft":
        return run
    if run.status != "review":
        raise ConflictError("Only reviewed payroll runs can be reverted")
    run.status = next_state("PayrollRun", run.status, "revert")
    run.validation_errors_json = None
    run.generated_at = None
    run.employee_count = 0
    run.total_gross = Decimal("0")
    run.total_deductions = Decimal("0")
    run.total_net = Decimal("0")
    run.total_employer_cost = Decimal("0")
    run.component_totals_json = None
    await db.execute(
        delete(Payslip).where(
            Payslip.tenant_id == run.tenant_id,
            Payslip.payroll_run_id == run.id,
            Payslip.status.in_(("generated", "reviewed")),
        )
    )
    await db.flush()
    return run


async def finalize_payroll(
    db: AsyncSession, user: User, run: PayrollRun, *, request: Any = None
) -> PayrollRun:
    if run.status == "processed":
        return run
    if can_transition("PayrollRun", run.status, "finalize") is False:
        raise ConflictError("Only reviewed payroll runs can be finalized")
    errors = (run.validation_errors_json or {}).get("errors", [])
    if errors:
        raise ValidationError(f"Payroll validation errors: {'; '.join(errors)}")
    payslips = list(
        (
            await db.scalars(
                select(Payslip).where(
                    Payslip.tenant_id == run.tenant_id,
                    Payslip.payroll_run_id == run.id,
                    Payslip.status.in_(("generated", "reviewed")),
                )
            )
        ).all()
    )
    if not payslips:
        raise ValidationError("Payroll run has no payslips to finalize")
    rule_set_ids = {item.rule_snapshot_id for item in payslips}
    if run.rule_set_id:
        rule_set_ids.add(run.rule_set_id)
    for rule_set_id in rule_set_ids:
        if rule_set_id is None:
            raise ValidationError("Payslip has no statutory rule snapshot")
        rule_set = await db.scalar(
            select(StatutoryRuleSet).where(
                StatutoryRuleSet.id == rule_set_id,
                StatutoryRuleSet.tenant_id == run.tenant_id,
                StatutoryRuleSet.status == "active",
            )
        )
        if rule_set is None:
            raise ValidationError("Payroll statutory rule set is not active")
    components = run.component_totals_json or {}
    entry = await post_payroll_journal(
        db,
        user,
        run,
        entry_date=payroll_date(run.period),
        gross=money(components.get("basic", run.total_gross)),
        pf=money(components.get("pf_employee", 0)),
        esi=money(components.get("esi_employee", 0)),
        tds=money(components.get("tds", 0)),
        net=run.total_net,
        professional_tax=money(components.get("professional_tax", 0)),
        employer_pf=money(components.get("employer_pf_eps", 0))
        + money(components.get("employer_pf_epf", 0)),
        employer_esi=money(components.get("employer_esi", 0)),
        gratuity=money(components.get("gratuity", 0)),
        bonus=money(components.get("bonus", 0)),
    )
    run.status = next_state("PayrollRun", run.status, "finalize")
    run.finalized_at = datetime.now(timezone.utc)
    run.processed_at = run.finalized_at
    run.locked = True
    for payslip in payslips:
        if payslip.status == "generated":
            payslip.status = next_state("Payslip", payslip.status, "review")
        if payslip.status == "reviewed":
            payslip.status = next_state("Payslip", payslip.status, "finalize")
    await db.flush()
    await enqueue_event(
        db,
        user,
        "payroll.finalized",
        "PayrollRun",
        run.id,
        {
            "payroll_run_id": str(run.id),
            "journal_entry_id": str(entry.id),
            "period": run.period,
            "total_net": str(run.total_net),
        },
        idempotency_key=f"payroll.finalized:{run.id}",
        correlation_id=run.number,
    )
    return run


async def pay_payroll(
    db: AsyncSession, user: User, run: PayrollRun, payload: PayslipPayRequest
) -> PayrollRun:
    if run.status == "paid":
        return run
    if run.status != "processed":
        raise ConflictError("Only processed payroll runs can be paid")
    paid_at = payload.paid_at or datetime.now(timezone.utc)
    if paid_at.tzinfo is None:
        paid_at = paid_at.replace(tzinfo=timezone.utc)
    payslips = list(
        (
            await db.scalars(
                select(Payslip).where(
                    Payslip.tenant_id == run.tenant_id,
                    Payslip.payroll_run_id == run.id,
                    Payslip.status != "void",
                )
            )
        ).all()
    )
    if not payslips:
        raise ConflictError("Payroll run has no active payslips to pay")
    entry = None
    for payslip in payslips:
        if payslip.status in ("generated", "reviewed"):
            if payslip.status == "generated":
                payslip.status = next_state("Payslip", payslip.status, "review")
            if payslip.status == "reviewed":
                payslip.status = next_state("Payslip", payslip.status, "finalize")
        if payslip.status == "posted":
            payslip.status = next_state("Payslip", payslip.status, "pay")
        payslip.paid_at = paid_at
        payslip.payment_reference = payload.payment_reference
        payslip.net = payslip.net_payable
        if payslip.net_payable > 0:
            entry = await post_payroll_payment_journal(
                db,
                user,
                run,
                entry_date=paid_at.date(),
                amount=payslip.net_payable,
                payment_reference=payload.payment_reference,
                source_document_id=run.id,
                source_document_type="payroll_payment",
                idempotency_key=(
                    f"payslip_payment:{payslip.id}:{payload.payment_reference[:60]}"
                ),
                reference=(
                    f"PAYROLL-PAYMENT:{run.period}:{payload.payment_reference[:60]}:"
                    f"{payslip.payslip_number}"
                ),
                memo=f"Net salary payment {payslip.payslip_number}",
                update_run=False,
            )
    run.status = next_state("PayrollRun", run.status, "pay")
    run.payment_batch_id = payload.payment_reference
    await db.flush()
    await enqueue_event(
        db,
        user,
        "payroll.paid",
        "PayrollRun",
        run.id,
        {
            "payroll_run_id": str(run.id),
            "journal_entry_id": str(entry.id) if entry is not None else None,
            "payment_reference": payload.payment_reference,
            "amount": str(run.total_net),
        },
        idempotency_key=f"payroll.paid:{payload.payment_reference}",
        correlation_id=run.number,
    )
    return run


async def close_payroll(db: AsyncSession, user: User, run: PayrollRun) -> PayrollRun:
    if run.status == "closed":
        return run
    if run.status != "paid":
        raise ConflictError("Only paid payroll runs can be closed")
    run.status = next_state("PayrollRun", run.status, "close")
    await db.flush()
    return run


async def variance_report(db: AsyncSession, user: User, run: PayrollRun) -> dict[str, Any]:
    payslips = list(
        (
            await db.scalars(
                select(Payslip).where(
                    Payslip.tenant_id == run.tenant_id,
                    Payslip.payroll_run_id == run.id,
                    Payslip.status != "void",
                )
            )
        ).all()
    )
    actual = {
        "gross": sum((item.gross for item in payslips), Decimal("0")),
        "deductions": sum((item.total_employee_deductions for item in payslips), Decimal("0")),
        "net": sum((item.net_payable for item in payslips), Decimal("0")),
        "employer_cost": sum((item.employer_cost for item in payslips), Decimal("0")),
    }
    expected = {
        "gross": run.total_gross,
        "deductions": run.total_deductions,
        "net": run.total_net,
        "employer_cost": run.total_employer_cost,
    }
    differences = {key: str(actual[key] - expected[key]) for key in actual}
    return {
        "payroll_run_id": str(run.id),
        "period": run.period,
        "payslip_count": len(payslips),
        "expected": _json_values(expected),
        "actual": _json_values(actual),
        "differences": differences,
        "balanced": all(Decimal(value) == 0 for value in differences.values()),
    }


def _apply_payslip_delta(
    payslip: Payslip,
    *,
    component_code: str,
    amount: Decimal,
) -> None:
    earnings = dict(payslip.earnings_json or {})
    deductions = dict(payslip.employee_deductions_json or {})
    if amount > 0:
        payslip.gross = money(payslip.gross or 0) + amount
        earnings[component_code] = str(money(earnings.get(component_code, 0)) + amount)
    else:
        deduction = abs(amount)
        payslip.other_deductions = money(payslip.other_deductions or 0) + deduction
        payslip.total_employee_deductions = (
            money(payslip.total_employee_deductions or 0) + deduction
        )
        deductions[f"adjustment_{component_code}"] = str(
            money(deductions.get(f"adjustment_{component_code}", 0)) + deduction
        )
    payslip.net_payable = money(payslip.net_payable or 0) + amount
    payslip.net = payslip.net_payable
    payslip.earnings_json = jsonable_encoder(earnings)
    payslip.employee_deductions_json = jsonable_encoder(deductions)
    payslip.version = (payslip.version or 0) + 1


async def _replace_payslip(
    db: AsyncSession,
    user: User,
    run: PayrollRun,
    original: Payslip,
    *,
    component_code: str,
    amount: Decimal,
    reason: str,
    suffix: str,
) -> Payslip:
    if original.status == "void":
        raise ConflictError("Void payslips cannot be replaced")
    entry_date = payroll_date(run.period)
    if run.status in FINALIZED_STATUSES:
        await post_payslip_reversal_journal(
            db,
            user,
            run,
            original,
            entry_date=entry_date,
            reason=reason,
            key_suffix=suffix,
        )
        if original.status == "paid" and original.net_payable > 0:
            await reverse_payroll_payment_journal(
                db,
                user,
                run,
                original,
                entry_date=entry_date,
                amount=original.net_payable,
                payment_reference=original.payment_reference or "paid",
                key_suffix=suffix,
            )
    number = await document_number(
        db,
        key="payslip",
        tenant_id=run.tenant_id,
        user=user,
        on_date=entry_date,
        document_type="Payslip",
        idempotency_key=f"payslip-replacement:{original.id}:{suffix}",
    )
    replacement = Payslip(
        tenant_id=run.tenant_id,
        created_by_id=user.id,
        number=number,
        payslip_number=number,
        payroll_run_id=run.id,
        employee_id=original.employee_id,
        rule_snapshot_id=original.rule_snapshot_id,
        salary_structure_snapshot_id=original.salary_structure_snapshot_id,
        rule_snapshot_json=original.rule_snapshot_json,
        status="posted" if original.status != "paid" else "paid",
        currency=original.currency,
        cost_center_code=original.cost_center_code,
        earnings_json=dict(original.earnings_json or {}),
        employee_deductions_json=dict(original.employee_deductions_json or {}),
        employer_contributions_json=dict(original.employer_contributions_json or {}),
        gross=original.gross,
        pf=original.pf,
        esi=original.esi,
        tds=original.tds,
        other_deductions=original.other_deductions,
        total_employee_deductions=original.total_employee_deductions,
        net_payable=original.net_payable,
        employer_cost=original.employer_cost,
        net=original.net,
        paid_at=original.paid_at if original.status == "paid" else None,
        payment_reference=original.payment_reference if original.status == "paid" else None,
        replaces_payslip_id=original.id,
        notes=reason,
    )
    _apply_payslip_delta(replacement, component_code=component_code, amount=amount)
    if replacement.net_payable < 0:
        raise ValidationError("Correction would make net pay negative")
    old_status = original.status
    if old_status in ("posted", "paid"):
        original.status = next_state("Payslip", old_status, "void")
    else:
        original.status = "void"
    original.notes = f"Replaced by {replacement.payslip_number}: {reason}"
    original.version = (original.version or 0) + 1
    db.add(replacement)
    await db.flush()
    if run.status in FINALIZED_STATUSES:
        await post_payslip_accrual_journal(
            db, user, run, replacement, entry_date=entry_date
        )
        if original.status == "void" and old_status == "paid" and replacement.net_payable > 0:
            await post_payroll_payment_journal(
                db,
                user,
                run,
                entry_date=entry_date,
                amount=replacement.net_payable,
                payment_reference=replacement.payment_reference or "paid",
                source_document_id=run.id,
                source_document_type="payroll_payment",
                idempotency_key=(
                    f"payslip_payment:{replacement.id}:"
                    f"{(replacement.payment_reference or 'paid')[:60]}"
                ),
                reference=f"PAYROLL-PAYMENT:{run.period}:{replacement.payslip_number}",
                memo=f"Replacement payslip payment {replacement.payslip_number}",
                update_run=False,
            )
    delta_gross = amount if amount > 0 else Decimal("0")
    delta_deductions = abs(amount) if amount < 0 else Decimal("0")
    run.total_gross = money(run.total_gross or 0) + delta_gross
    run.total_deductions = money(run.total_deductions or 0) + delta_deductions
    run.total_net = money(run.total_net or 0) + amount
    components = dict(run.component_totals_json or {})
    comp_key = component_code if amount > 0 else f"adjustment_{component_code}"
    components[comp_key] = str(money(components.get(comp_key, 0)) + abs(amount))
    run.component_totals_json = jsonable_encoder(components)
    run.version = (run.version or 0) + 1
    await db.flush()
    return replacement


async def create_payroll_adjustment(
    db: AsyncSession, user: User, run: PayrollRun, payload: Any
) -> PayrollAdjustment:
    if run.status not in FINALIZED_STATUSES:
        raise ConflictError("Adjustments require a finalized payroll run")
    if run.tenant_id is None:
        raise ConflictError("Payroll run must belong to a tenant")
    employee = await db.scalar(
        select(Employee).where(
            Employee.id == payload.employee_id,
            Employee.tenant_id == run.tenant_id,
        )
    )
    if employee is None:
        raise NotFoundError("Employee not found")
    payslip = await db.scalar(
        select(Payslip)
        .where(
            Payslip.tenant_id == run.tenant_id,
            Payslip.payroll_run_id == run.id,
            Payslip.employee_id == employee.id,
            Payslip.status != "void",
        )
        .order_by(Payslip.created_at.desc())
    )
    if payslip is None:
        raise ConflictError("Payroll run has no active payslip for this employee")
    adjustment = PayrollAdjustment(
        tenant_id=run.tenant_id,
        created_by_id=user.id,
        payroll_run_id=run.id,
        employee_id=employee.id,
        component_code=payload.component_code,
        amount=money(payload.amount),
        reason=payload.reason,
        approved_by_id=user.id,
        status="approved",
    )
    db.add(adjustment)
    await db.flush()
    replacement = await _replace_payslip(
        db,
        user,
        run,
        payslip,
        component_code=payload.component_code,
        amount=money(payload.amount),
        reason=payload.reason,
        suffix=f"adjustment-{adjustment.id}",
    )
    await enqueue_event(
        db,
        user,
        "payroll.adjustment.created",
        "PayrollAdjustment",
        adjustment.id,
        {
            "payroll_run_id": str(run.id),
            "employee_id": str(employee.id),
            "component_code": payload.component_code,
            "amount": str(adjustment.amount),
            "replacement_payslip_id": str(replacement.id),
        },
        idempotency_key=f"payroll.adjustment:{adjustment.id}",
        correlation_id=run.number,
    )
    return adjustment


async def correct_payslip(
    db: AsyncSession, user: User, payslip: Payslip, payload: Any
) -> Payslip:
    run = await db.get(PayrollRun, payslip.payroll_run_id)
    if run is None or run.tenant_id != payslip.tenant_id:
        raise NotFoundError("Payroll run not found")
    if payslip.status == "void":
        raise ConflictError("Void payslips cannot be corrected")
    return await _replace_payslip(
        db,
        user,
        run,
        payslip,
        component_code=payload.component_code,
        amount=money(payload.amount),
        reason=payload.reason,
        suffix=f"correction-{payslip.id}-{payslip.version}",
    )


async def void_payslip(
    db: AsyncSession, user: User, payslip: Payslip, reason: str
) -> Payslip:
    if payslip.status == "void":
        return payslip
    run = await db.get(PayrollRun, payslip.payroll_run_id)
    if run is None or run.tenant_id != payslip.tenant_id:
        raise NotFoundError("Payroll run not found")
    entry_date = payroll_date(run.period)
    old_status = payslip.status
    if run.status in FINALIZED_STATUSES:
        await post_payslip_reversal_journal(
            db,
            user,
            run,
            payslip,
            entry_date=entry_date,
            reason=reason,
            key_suffix=f"void-{payslip.version}",
        )
        if old_status == "paid" and payslip.net_payable > 0:
            await reverse_payroll_payment_journal(
                db,
                user,
                run,
                payslip,
                entry_date=entry_date,
                amount=payslip.net_payable,
                payment_reference=payslip.payment_reference or "paid",
                key_suffix=f"void-{payslip.version}",
            )
    if old_status in ("posted", "paid"):
        payslip.status = next_state("Payslip", old_status, "void")
    else:
        payslip.status = "void"
    payslip.notes = reason
    payslip.version = (payslip.version or 0) + 1
    run.total_gross = money(run.total_gross or 0) - money(payslip.gross or 0)
    run.total_deductions = money(run.total_deductions or 0) - money(
        payslip.total_employee_deductions or 0
    )
    run.total_net = money(run.total_net or 0) - money(payslip.net_payable or 0)
    run.total_employer_cost = money(run.total_employer_cost or 0) - money(
        payslip.employer_cost or 0
    )
    run.version = (run.version or 0) + 1
    await db.flush()
    return payslip


def assert_payroll_readable(user: User) -> None:
    if not _has_permission(user, "hr.payroll.read") and not _has_permission(
        user, "hr.payrollrun.read"
    ):
        raise ValidationError("Payroll read permission is required")

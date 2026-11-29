from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.finance.service import post_payroll_journal, post_payroll_payment_journal
from app.modules.hr.models import (
    Attendance,
    Employee,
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
from app.modules.hr.statutory import ResolvedRules, compute_statutory, money, resolve_rule_set
from app.modules.identity.models import User
from app.modules.settings.numbering import document_number

FINALIZED_STATUSES = ("processed", "paid", "closed")


def payroll_date(period: str) -> date:
    year, month = (int(part) for part in period.split("-"))
    return date(year, month, monthrange(year, month)[1])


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
    year, month = (int(part) for part in period.split("-"))
    financial_year = f"{year if month >= 4 else year - 1}-{str((year if month >= 4 else year - 1) + 1)[-2:]}"
    return await db.scalar(
        select(TaxDeclaration).where(
            TaxDeclaration.tenant_id == tenant_id,
            TaxDeclaration.employee_id == employee_id,
            TaxDeclaration.financial_year == financial_year,
            TaxDeclaration.status.in_(("submitted", "verified")),
        )
    )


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

    resolved: ResolvedRules = await resolve_rule_set(
        db,
        run.tenant_id,
        on_date,
        rule_set_id=run.rule_set_id,
        state_code=None,
    )
    if resolved.rule_set is None:
        raise ValidationError("An active statutory rule set is required before generating payroll")
    run.rule_set_id = resolved.rule_set.id

    await db.execute(
        delete(Payslip).where(
            Payslip.tenant_id == run.tenant_id,
            Payslip.payroll_run_id == run.id,
            Payslip.status.in_(("generated", "reviewed")),
        )
    )
    employees = list(
        (
            await db.scalars(
                select(Employee).where(
                    Employee.tenant_id == run.tenant_id,
                    Employee.is_active.is_(True),
                    Employee.status == "active",
                )
            )
        ).all()
    )
    if not employees:
        raise ConflictError("Payroll cannot be generated without active employees")
    totals = {
        "gross": Decimal("0"),
        "deductions": Decimal("0"),
        "net": Decimal("0"),
        "employer_cost": Decimal("0"),
    }
    component_totals: dict[str, Decimal] = {}
    validation_errors: list[str] = []
    for employee in employees:
        structure = await _salary_structure(db, run.tenant_id, employee.id, on_date)
        components = structure.component_amounts_json if structure else {}
        gross = money(
            components.get("gross_monthly")
            or sum((money(value) for value in components.values()), Decimal("0"))
            or employee.salary
            or 0
        )
        declaration = await _tax_declaration(db, run.tenant_id, employee.id, run.period)
        declaration_json = declaration.declaration_json if declaration else {}
        computation = compute_statutory(employee, gross, resolved, declaration_json)
        validation_errors.extend(f"{employee.employee_code}:{item}" for item in computation.validation_errors)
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
            rule_snapshot_json=jsonable_encoder(computation.rule_snapshot),
            status="generated",
            currency=structure.currency if structure else "INR",
            earnings_json=jsonable_encoder(_json_values(computation.earnings)),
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
            **computation.earnings,
            **computation.employee_deductions,
            **computation.employer_contributions,
        }.items():
            component_totals[key] = component_totals.get(key, Decimal("0")) + amount

    attendance_days = await db.scalar(
        select(Employee.id)
        .join(Attendance, Attendance.employee_id == Employee.id)
        .where(
            Attendance.tenant_id == run.tenant_id,
            Attendance.work_date >= date(int(run.period[:4]), int(run.period[5:]), 1),
            Attendance.work_date <= on_date,
        )
        .limit(1)
    )
    run.attendance_applied = run.attendance_applied or attendance_days is not None
    run.employee_count = len(employees)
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
    if run.rule_set_id is None:
        raise ValidationError("Payroll run has no statutory rule set")
    rule_set = await db.scalar(
        select(StatutoryRuleSet).where(
            StatutoryRuleSet.id == run.rule_set_id,
            StatutoryRuleSet.tenant_id == run.tenant_id,
        )
    )
    if rule_set is None or rule_set.status != "active":
        raise ValidationError("Payroll rule set is not active")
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
    await db.flush()
    payslips = list(
        (
            await db.scalars(
                select(Payslip).where(
                    Payslip.tenant_id == run.tenant_id,
                    Payslip.payroll_run_id == run.id,
                )
            )
        ).all()
    )
    for payslip in payslips:
        if payslip.status == "generated":
            payslip.status = "reviewed"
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
    entry = await post_payroll_payment_journal(
        db,
        user,
        run,
        entry_date=paid_at.date(),
        amount=run.total_net,
        payment_reference=payload.payment_reference,
    )
    run.status = next_state("PayrollRun", run.status, "pay")
    run.payment_batch_id = payload.payment_reference
    await db.flush()
    payslips = list(
        (
            await db.scalars(
                select(Payslip).where(
                    Payslip.tenant_id == run.tenant_id,
                    Payslip.payroll_run_id == run.id,
                )
            )
        ).all()
    )
    for payslip in payslips:
        if payslip.status in ("generated", "reviewed", "posted"):
            if payslip.status == "reviewed":
                payslip.status = next_state("Payslip", payslip.status, "finalize")
            if payslip.status == "posted":
                payslip.status = next_state("Payslip", payslip.status, "pay")
            payslip.paid_at = paid_at
            payslip.payment_reference = payload.payment_reference
            payslip.net = payslip.net_payable
    await db.flush()
    await enqueue_event(
        db,
        user,
        "payroll.paid",
        "PayrollRun",
        run.id,
        {
            "payroll_run_id": str(run.id),
            "journal_entry_id": str(entry.id),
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
    if run.status != "processed":
        raise ConflictError("Only processed payroll runs can be closed")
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
        },
        idempotency_key=f"payroll.adjustment:{adjustment.id}",
        correlation_id=run.number,
    )
    return adjustment


def assert_payroll_readable(user: User) -> None:
    if not _has_permission(user, "hr.payroll.read") and not _has_permission(
        user, "hr.payrollrun.read"
    ):
        raise ValidationError("Payroll read permission is required")

import csv
import io
from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.finance import service as finance_service
from app.modules.hr.models import ComplianceReport, PayrollRun, Payslip, StatutoryChallan
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.security import assert_rule_set_scope
from app.modules.hr.state_machines import can_transition, next_state
from app.modules.hr.statutory import money
from app.modules.identity.models import User
from app.modules.settings.numbering import document_number

REPORT_COMPONENTS = {
    "pf": ("pf_employee", "employer_pf_eps", "employer_pf_epf"),
    "esi": ("esi_employee", "employer_esi"),
    "tds": ("tds",),
    "professional_tax": ("professional_tax",),
}

LIABILITY_COMPONENTS = {
    "pf_employee": "pf",
    "employer_pf_eps": "employer_pf",
    "employer_pf_epf": "employer_pf",
    "esi_employee": "esi",
    "employer_esi": "employer_esi",
    "tds": "tds",
    "professional_tax": "professional_tax",
}

DUE_DAY_BY_TYPE = {"pf": 15, "esi": 15, "tds": 7, "professional_tax": 20}
REPORT_ELIGIBLE_STATUSES = ("generated", "reviewed", "submitted", "acknowledged")


def _validate_period(period: str) -> tuple[int, int]:
    if len(period) != 7 or period[4] != "-":
        raise ValidationError("Statutory period must use YYYY-MM")
    try:
        year, month = (int(part) for part in period.split("-"))
        date(year, month, 1)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Statutory period must use YYYY-MM") from exc
    return year, month


def _due_date(period: str, rule_type: str = "pf") -> date:
    year, month = _validate_period(period)
    if month == 12:
        year, month = year + 1, 1
    else:
        month += 1
    day = min(DUE_DAY_BY_TYPE.get(rule_type, 15), monthrange(year, month)[1])
    return date(year, month, day)


def _json_values(values: dict[str, Any]) -> dict[str, str]:
    return {key: str(value) for key, value in values.items()}


def _liability_breakdown(report: ComplianceReport) -> dict[str, Decimal]:
    payload = report.payload_json or {}
    totals = payload.get("totals") or {}
    breakdown: dict[str, Decimal] = {}
    for component in REPORT_COMPONENTS.get(report.report_type, ()):
        account_key = LIABILITY_COMPONENTS[component]
        breakdown[account_key] = breakdown.get(account_key, Decimal("0")) + money(
            totals.get(component, 0)
        )
    return {key: value for key, value in breakdown.items() if value > 0}


def report_csv(report: ComplianceReport) -> str:
    payload = report.payload_json or {}
    components = list(REPORT_COMPONENTS.get(report.report_type, ()))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["employee_id", "payslip_number", *components])
    for row in payload.get("rows") or []:
        row_components = row.get("components") or {}
        writer.writerow(
            [
                row.get("employee_id", ""),
                row.get("payslip_number", ""),
                *(row_components.get(component, "0") for component in components),
            ]
        )
    totals = payload.get("totals") or {}
    writer.writerow(["TOTAL", "", *(totals.get(component, "0") for component in components)])
    return buffer.getvalue()


async def _find_report(
    db: AsyncSession,
    tenant_id: UUID,
    report_type: str,
    period: str,
    *,
    report_id: UUID | None = None,
) -> ComplianceReport | None:
    stmt = select(ComplianceReport).where(
        ComplianceReport.tenant_id == tenant_id,
        ComplianceReport.report_type == report_type,
        ComplianceReport.period == period,
    )
    if report_id is not None:
        stmt = stmt.where(ComplianceReport.id == report_id)
    else:
        stmt = stmt.where(ComplianceReport.status.in_(REPORT_ELIGIBLE_STATUSES)).order_by(
            ComplianceReport.created_at.desc()
        )
    return await db.scalar(stmt)


async def generate_report(
    db: AsyncSession, user: User, payload: Any
) -> ComplianceReport:
    report_type = payload.report_type.lower()
    if report_type not in REPORT_COMPONENTS:
        raise ValidationError(f"Unsupported compliance report type: {payload.report_type}")
    period = payload.period
    _validate_period(period)
    await assert_rule_set_scope(db, user.tenant_id, payload.rule_set_id)
    runs = list(
        (
            await db.scalars(
                select(PayrollRun).where(
                    PayrollRun.tenant_id == user.tenant_id,
                    PayrollRun.period == period,
                    PayrollRun.status.in_(("processed", "paid", "closed")),
                )
            )
        ).all()
    )
    if not runs:
        raise ConflictError("No finalized payroll exists for the requested period")
    reports = list(
        (
            await db.scalars(
                select(ComplianceReport).where(
                    ComplianceReport.tenant_id == user.tenant_id,
                    ComplianceReport.report_type == report_type,
                    ComplianceReport.period == period,
                )
            )
        ).all()
    )
    report = next((row for row in reports if row.status in REPORT_ELIGIBLE_STATUSES), None)
    if report is not None:
        return report
    report = next((row for row in reports if row.status == "draft"), None)
    if report is None:
        report = ComplianceReport(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            report_type=report_type,
            period=period,
            rule_set_id=payload.rule_set_id,
            status="draft",
        )
        db.add(report)
        await db.flush()
    rows = []
    totals: dict[str, Decimal] = {}
    for run in runs:
        payslips = list(
            (
                await db.scalars(
                    select(Payslip).where(
                        Payslip.tenant_id == user.tenant_id,
                        Payslip.payroll_run_id == run.id,
                    )
                )
            ).all()
        )
        for payslip in payslips:
            deductions = payslip.employee_deductions_json or {}
            contributions = payslip.employer_contributions_json or {}
            combined = {**deductions, **contributions}
            row = {
                "employee_id": str(payslip.employee_id),
                "payslip_number": payslip.payslip_number,
                "components": _json_values(
                    {key: money(combined.get(key, 0)) for key in REPORT_COMPONENTS[report_type]}
                ),
            }
            rows.append(row)
            for key, value in row["components"].items():
                totals[key] = totals.get(key, Decimal("0")) + money(value)
    report.payload_json = {
        "report_type": report_type,
        "period": period,
        "rule_set_id": str(payload.rule_set_id) if payload.rule_set_id else None,
        "rows": rows,
        "totals": _json_values(totals),
        "row_count": len(rows),
    }
    report.status = next_state("ComplianceReport", "draft", "generate")
    report.generated_at = datetime.now(timezone.utc)
    await db.flush()
    await enqueue_event(
        db,
        user,
        "statutory.report.generated",
        "ComplianceReport",
        report.id,
        {"report_id": str(report.id), "report_type": report_type, "period": period},
        idempotency_key=f"compliance.generated:{report.id}",
    )
    return report


async def review_report(db: AsyncSession, user: User, report: ComplianceReport) -> ComplianceReport:
    if report.status == "reviewed":
        return report
    if not can_transition("ComplianceReport", report.status, "review"):
        raise ConflictError("Only generated reports can be reviewed")
    report.status = next_state("ComplianceReport", report.status, "review")
    await db.flush()
    return report


async def submit_report(
    db: AsyncSession, user: User, report: ComplianceReport, payload: Any
) -> ComplianceReport:
    if report.status == "submitted":
        return report
    if not can_transition("ComplianceReport", report.status, "submit"):
        raise ConflictError("Only reviewed compliance reports can be submitted")
    report.status = next_state("ComplianceReport", report.status, "submit")
    report.submitted_at = datetime.now(timezone.utc)
    report.submitted_by_id = user.id
    report.acknowledgement_reference = payload.acknowledgement_reference or payload.external_reference
    await db.flush()
    await enqueue_event(
        db,
        user,
        "statutory.filing.submitted",
        "ComplianceReport",
        report.id,
        {
            "report_id": str(report.id),
            "report_type": report.report_type,
            "period": report.period,
            "reference": report.acknowledgement_reference,
        },
        idempotency_key=f"compliance.submitted:{report.id}",
    )
    return report


async def acknowledge_report(
    db: AsyncSession, user: User, report: ComplianceReport, reference: str
) -> ComplianceReport:
    if report.status == "acknowledged":
        return report
    if not can_transition("ComplianceReport", report.status, "acknowledge"):
        raise ConflictError("Only submitted reports can be acknowledged")
    report.status = next_state("ComplianceReport", report.status, "acknowledge")
    report.acknowledgement_reference = reference
    await db.flush()
    return report


async def generate_challan(
    db: AsyncSession,
    user: User,
    *,
    rule_type: str,
    period: str,
    amount: Decimal | None = None,
    report_id: UUID | None = None,
) -> StatutoryChallan:
    rule_type = rule_type.lower()
    if rule_type not in REPORT_COMPONENTS:
        raise ValidationError(f"Unsupported challan type: {rule_type}")
    _validate_period(period)
    report = await _find_report(
        db, user.tenant_id, rule_type, period, report_id=report_id
    )
    if report_id is not None and report is None:
        raise ValidationError("Compliance report does not belong to this tenant or period")
    if report is not None and report.status not in REPORT_ELIGIBLE_STATUSES:
        raise ConflictError("Compliance report must be generated before creating a challan")
    liability_total = sum(_liability_breakdown(report).values(), Decimal("0")) if report else None
    if amount is None:
        if liability_total is None:
            raise ValidationError("Challan amount is required when no report is linked")
        amount = liability_total
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValidationError("Challan amount must be positive with at most two decimals")
    if liability_total is not None and amount != liability_total:
        raise ValidationError(
            f"Challan amount {amount} does not match report liability {liability_total}"
        )
    existing = await db.scalar(
        select(StatutoryChallan).where(
            StatutoryChallan.tenant_id == user.tenant_id,
            StatutoryChallan.rule_type == rule_type,
            StatutoryChallan.period == period,
            StatutoryChallan.status.notin_(("cancelled", "void")),
        )
    )
    if existing is not None:
        return existing
    challan = StatutoryChallan(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        rule_type=rule_type,
        period=period,
        amount=amount,
        report_id=report.id if report else None,
        due_date=_due_date(period, rule_type),
        status="draft",
    )
    db.add(challan)
    await db.flush()
    challan.number = await document_number(
        db,
        key="hr_challan",
        tenant_id=user.tenant_id,
        user=user,
        document_type="StatutoryChallan",
        document_id=challan.id,
        idempotency_key=f"challan:{challan.id}",
    )
    await db.flush()
    return challan


async def mark_challan_paid(
    db: AsyncSession, user: User, challan: StatutoryChallan, payment_reference: str
) -> StatutoryChallan:
    if challan.status == "paid":
        return challan
    if challan.status in ("cancelled", "void"):
        raise ConflictError("Cancelled challans cannot be paid")
    reference = (payment_reference or "").strip()
    if not reference:
        raise ValidationError("Payment reference is required")
    report = (
        await db.get(ComplianceReport, challan.report_id) if challan.report_id else None
    )
    liability_components: dict[str, Decimal] | None = None
    liability_account_code: str | None = None
    if report is not None and report.tenant_id == challan.tenant_id:
        liabilities = _liability_breakdown(report)
        if liabilities:
            if sum(liabilities.values(), Decimal("0")) != Decimal(challan.amount or 0):
                raise ConflictError(
                    "Challan amount no longer matches the linked compliance report liability"
                )
            liability_components = liabilities
        else:
            liability_account_code = LIABILITY_COMPONENTS[report.report_type]
    else:
        liability_account_code = LIABILITY_COMPONENTS.get(
            challan.rule_type, challan.rule_type
        )
    if liability_account_code is not None and liability_account_code not in finance_service.PAYROLL_LIABILITIES:
        raise ValidationError(
            f"No statutory liability account configured for {challan.rule_type}"
        )
    paid_at = datetime.now(timezone.utc)
    entry = await finance_service.post_statutory_challan_journal(
        db,
        user,
        challan,
        entry_date=paid_at.date(),
        liability_account_code=liability_account_code or "2210",
        liability_components=liability_components,
        payment_reference=reference,
    )
    challan.journal_entry_id = entry.id
    challan.status = "paid"
    challan.paid_at = paid_at
    challan.payment_reference = reference
    await db.flush()
    await enqueue_event(
        db,
        user,
        "statutory.challan.paid",
        "StatutoryChallan",
        challan.id,
        {
            "challan_id": str(challan.id),
            "rule_type": challan.rule_type,
            "period": challan.period,
            "amount": str(challan.amount),
            "payment_reference": reference,
            "report_id": str(challan.report_id) if challan.report_id else None,
            "journal_entry_id": str(entry.id),
        },
        idempotency_key=f"challan.paid:{reference}",
        correlation_id=challan.number,
    )
    return challan


def _periods_between(start: date, end: date) -> list[str]:
    periods: list[str] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        periods.append(cursor.strftime("%Y-%m"))
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return periods


async def compliance_calendar(
    db: AsyncSession, user: User, *, start_date: date, end_date: date
) -> dict[str, Any]:
    if end_date < start_date:
        raise ValidationError("Calendar end date must be on or after start date")
    if (end_date - start_date).days > 366:
        raise ValidationError("Calendar range cannot exceed one year")
    tenant_id = user.tenant_id
    periods = _periods_between(start_date, end_date)
    reports = list(
        (
            await db.scalars(
                select(ComplianceReport).where(
                    ComplianceReport.tenant_id == tenant_id,
                    ComplianceReport.period.in_(periods),
                )
            )
        ).all()
    )
    challans = list(
        (
            await db.scalars(
                select(StatutoryChallan).where(
                    StatutoryChallan.tenant_id == tenant_id,
                    StatutoryChallan.period.in_(periods),
                )
            )
        ).all()
    )
    report_map = {(row.report_type, row.period): row for row in reports}
    challan_map = {(row.rule_type, row.period): row for row in challans}
    items: list[dict[str, Any]] = []
    for period in periods:
        for rule_type in REPORT_COMPONENTS:
            due = _due_date(period, rule_type)
            if due < start_date or due > end_date:
                continue
            report = report_map.get((rule_type, period))
            challan = challan_map.get((rule_type, period))
            items.append(
                {
                    "rule_type": rule_type,
                    "period": period,
                    "due_date": due.isoformat(),
                    "status": (
                        "paid"
                        if challan is not None and challan.status == "paid"
                        else "overdue"
                        if due < date.today()
                        and (challan is None or challan.status != "paid")
                        else "pending"
                    ),
                    "report_id": str(report.id) if report else None,
                    "report_status": report.status if report else None,
                    "challan_id": str(challan.id) if challan else None,
                    "challan_status": challan.status if challan else None,
                    "challan_amount": str(challan.amount) if challan else None,
                    "payment_reference": challan.payment_reference if challan else None,
                }
            )
    items.sort(key=lambda item: (item["due_date"], item["rule_type"]))
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "items": items,
    }

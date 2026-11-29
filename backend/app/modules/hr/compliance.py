from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import ComplianceReport, PayrollRun, Payslip, StatutoryChallan
from app.modules.hr.outbox import enqueue_event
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


def _due_date(period: str) -> date:
    year, month = (int(part) for part in period.split("-"))
    return date(year, month, monthrange(year, month)[1])


def _json_values(values: dict[str, Any]) -> dict[str, str]:
    return {key: str(value) for key, value in values.items()}


async def generate_report(
    db: AsyncSession, user: User, payload: Any
) -> ComplianceReport:
    report_type = payload.report_type.lower()
    if report_type not in REPORT_COMPONENTS:
        raise ValidationError(f"Unsupported compliance report type: {payload.report_type}")
    period = payload.period
    if len(period) != 7 or period[4] != "-":
        raise ValidationError("Compliance period must use YYYY-MM")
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
    report = next((row for row in reports if row.status in ("generated", "reviewed", "submitted", "acknowledged")), None)
    if report is not None:
        return report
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
    db: AsyncSession, user: User, *, rule_type: str, period: str, amount: Decimal
) -> StatutoryChallan:
    rule_type = rule_type.lower()
    if rule_type not in REPORT_COMPONENTS:
        raise ValidationError(f"Unsupported challan type: {rule_type}")
    if amount <= 0:
        raise ValidationError("Challan amount must be positive")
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
        due_date=date(int(period[:4]), int(period[5:]), monthrange(int(period[:4]), int(period[5:]))[1]),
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
    challan.status = "paid"
    challan.paid_at = datetime.now(timezone.utc)
    challan.payment_reference = payment_reference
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
            "payment_reference": payment_reference,
        },
        idempotency_key=f"challan.paid:{payment_reference}",
        correlation_id=challan.number,
    )
    return challan

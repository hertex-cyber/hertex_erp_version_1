from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import (
    Application,
    Attendance,
    Candidate,
    ComplianceReport,
    Department,
    Employee,
    EmployeeDocument,
    Interview,
    LeavePolicy,
    LeaveRequest,
    Offer,
    PayrollRun,
    PipelineStage,
    Requisition,
    SalaryStructure,
    StatutoryChallan,
    StatutoryRule,
    StatutoryRuleSet,
)

REFERENCE_MODELS = {
    "employee_id": Employee,
    "manager_employee_id": Employee,
    "manager_id": Employee,
    "hiring_manager_id": Employee,
    "interviewer_id": Employee,
    "department_id": Department,
    "policy_id": LeavePolicy,
    "rule_set_id": StatutoryRuleSet,
    "rule_set_id": StatutoryRuleSet,
    "candidate_id": Candidate,
    "requisition_id": Requisition,
    "application_id": Application,
    "stage_id": PipelineStage,
    "offer_id": Offer,
    "interview_id": Interview,
    "payroll_run_id": PayrollRun,
    "attendance_id": Attendance,
    "employee_document_id": EmployeeDocument,
    "salary_structure_id": SalaryStructure,
    "leave_request_id": LeaveRequest,
    "compliance_report_id": ComplianceReport,
    "challan_id": StatutoryChallan,
    "rule_set_id": StatutoryRuleSet,
}

FINALIZED_RUN_STATUSES = ("processed", "paid", "closed")
PERIOD_FINALIZED_STATUSES = FINALIZED_RUN_STATUSES


async def assert_references_in_tenant(
    db: AsyncSession, tenant_id: Any, data: dict[str, Any]
) -> None:
    if tenant_id is None:
        raise ConflictError("Tenant context is required")
    for field, model in REFERENCE_MODELS.items():
        value = data.get(field)
        if value is None:
            continue
        if field == "rule_set_id" and model is StatutoryRuleSet:
            where = [StatutoryRuleSet.id == value, StatutoryRuleSet.tenant_id == tenant_id]
        else:
            where = [model.id == value, model.tenant_id == tenant_id]
        row = await db.scalar(select(model.id).where(*where))
        if row is None:
            raise ValidationError(f"{field} does not belong to this tenant")


async def assert_period_open(db: AsyncSession, tenant_id: Any, on_date: date) -> None:
    period = on_date.strftime("%Y-%m")
    run = await db.scalar(
        select(PayrollRun.id).where(
            PayrollRun.tenant_id == tenant_id,
            PayrollRun.period == period,
            PayrollRun.status.in_(FINALIZED_RUN_STATUSES),
        )
    )
    if run is not None:
        raise ConflictError(f"{period} is finalized; use a payroll adjustment instead")


async def assert_rule_set_scope(db: AsyncSession, tenant_id: Any, rule_set_id: Any) -> None:
    if rule_set_id is None:
        return
    exists = await db.scalar(
        select(StatutoryRuleSet.id).where(
            StatutoryRuleSet.id == rule_set_id,
            StatutoryRuleSet.tenant_id == tenant_id,
        )
    )
    if exists is None:
        raise ValidationError("rule_set_id does not belong to this tenant")


def validate_payslip_immutable_change(data: dict[str, Any]) -> None:
    if data:
        raise ConflictError(
            "Finalized payslips are immutable; create a correction or adjustment instead",
            code="hr.payslip.immutable",
        )

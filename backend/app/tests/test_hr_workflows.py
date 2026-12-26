from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.db.session import AsyncSessionLocal
from app.modules.finance.models import Account, FinancialPeriod, JournalEntry, JournalLine
from app.modules.hr.field_policy import serialize_employee
from app.modules.hr.models import (
    AiSignal,
    Application,
    Attendance,
    AttendanceException,
    AttendancePunch,
    Candidate,
    ComplianceReport,
    Employee,
    EmployeeDocument,
    HrOutboxEvent,
    LeaveBalance,
    LeaveLedger,
    LeaveRequest,
    Offer,
    PayrollAdjustment,
    PayrollRun,
    Payslip,
    Requisition,
    StatutoryRule,
    StatutoryRuleSet,
)
from app.modules.hr.statutory import DEFAULT_RULES

BASE = "/api/v1/hr"


class _Permissions:
    def __init__(self, codes: set[str]):
        self.codes = codes

    def has_permission(self, code: str) -> bool:
        return code in self.codes


@pytest.mark.asyncio
async def test_hr_workflows_are_statutory_and_idempotent(client, auth):
    marker = uuid4().hex[:8].upper()
    employee_id = None
    run_id = None
    rule_set_id = None
    journal_id = None
    financial_period_id = None
    payment_period_id = None
    requisition_id = None
    application_id = None
    candidate_id = None
    offer_id = None
    report_id = None
    period = "2098-01"
    attendance_day_date = date.today()
    while attendance_day_date.weekday() >= 5:
        attendance_day_date -= timedelta(days=1)
    attendance_day = attendance_day_date.isoformat()
    original_flags: dict[UUID, tuple] = {}

    try:
        fp = await client.post(
            "/api/v1/finance/periods",
            headers=auth,
            json={
                "name": f"HR workflow {marker}",
                "start_date": "2098-01-01",
                "end_date": "2098-12-31",
            },
        )
        assert fp.status_code == 201, fp.text
        financial_period_id = fp.json()["id"]

        payment_year = date.today().year
        payment_fp = await client.post(
            "/api/v1/finance/periods",
            headers=auth,
            json={
                "name": f"HR payment workflow {marker}",
                "start_date": f"{payment_year}-01-01",
                "end_date": f"{payment_year}-12-31",
            },
        )
        assert payment_fp.status_code == 201, payment_fp.text
        payment_period_id = payment_fp.json()["id"]

        employee = await client.post(
            f"{BASE}/employees",
            headers=auth,
            json={
                "employee_code": f"HRW-{marker}",
                "first_name": "Workflow",
                "last_name": "Employee",
                "salary": "50000.00",
                "status": "active",
                "tax_regime": "new",
                "pf_eligible": False,
                "esi_eligible": False,
                "pt_state": "NA",
                "pan_number": "ABCDE1234F",
                "bank_account": "1234567890",
            },
        )
        assert employee.status_code == 201, employee.text
        employee_id = employee.json()["id"]

        async with AsyncSessionLocal() as db:
            seed_employee = await db.get(Employee, UUID(employee_id))
            assert seed_employee is not None
            rule_set = StatutoryRuleSet(
                tenant_id=seed_employee.tenant_id,
                code=f"HRW-{marker}",
                financial_year="2098-99",
                effective_from=date(2098, 1, 1),
                state_code="IN",
                status="active",
                source_urls_json={"official": "https://example.invalid/rules"},
                compliance_reviewer="qa@hertex.dev",
            )
            db.add(rule_set)
            await db.flush()
            rule_set_id = rule_set.id
            for key, value in DEFAULT_RULES.items():
                if key == "rounding":
                    continue
                db.add(
                    StatutoryRule(
                        rule_set_id=rule_set.id,
                        rule_key=key,
                        rule_value_json={**value, "verification": "VERIFIED"},
                        effective_from=date(2098, 1, 1),
                        status="active",
                    )
                )
            for item in (
                await db.scalars(
                    select(Employee).where(
                        Employee.tenant_id == rule_set.tenant_id,
                        Employee.is_active.is_(True),
                        Employee.status == "active",
                    )
                )
            ).all():
                original_flags[item.id] = (
                    item.pf_eligible,
                    item.esi_eligible,
                    item.pt_state,
                    item.tax_regime,
                )
                item.pf_eligible = False
                item.esi_eligible = False
                item.pt_state = "NA"
                item.tax_regime = "new"
            await db.commit()

        run = await client.post(
            f"{BASE}/payroll-runs",
            headers=auth,
            json={"period": period, "rule_set_id": str(rule_set_id)},
        )
        assert run.status_code == 201, run.text
        run_id = run.json()["id"]

        generated = await client.post(
            f"{BASE}/payroll-runs/{run_id}/generate",
            headers=auth,
        )
        assert generated.status_code == 200, generated.text
        assert generated.json()["status"] == "review"
        assert generated.json()["validation_errors_json"] == {"errors": []}
        assert generated.json()["number"].startswith("PR")

        payslips = await client.get(f"{BASE}/payslips", headers=auth, params={"payroll_run_id": run_id})
        assert payslips.status_code == 200, payslips.text
        assert payslips.json()["total"] >= 1
        payslip = payslips.json()["items"][0]
        assert Decimal(payslip["gross"]) > 0
        assert Decimal(payslip["net_payable"]) > 0
        assert Decimal(payslip["employer_cost"]) > 0

        finalized = await client.post(f"{BASE}/payroll-runs/{run_id}/finalize", headers=auth)
        assert finalized.status_code == 200, finalized.text
        journal_id = finalized.json()["journal_entry_id"]
        assert journal_id is not None

        paid = await client.post(
            f"{BASE}/payroll-runs/{run_id}/pay",
            headers=auth,
            json={"payment_reference": f"PAY-{marker}"},
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["status"] == "paid"
        assert paid.json()["payment_batch_id"] == f"PAY-{marker}"

        variance = await client.get(f"{BASE}/payroll-runs/{run_id}/variance", headers=auth)
        assert variance.status_code == 200, variance.text
        assert variance.json()["balanced"] is True

        async with AsyncSessionLocal() as db:
            entry = await db.get(JournalEntry, UUID(journal_id))
            assert entry is not None
            totals: dict[str, tuple[Decimal, Decimal]] = {}
            rows = (
                await db.execute(
                    select(Account.code, JournalLine.debit, JournalLine.credit)
                    .join(Account, Account.id == JournalLine.account_id)
                    .where(JournalLine.journal_entry_id == entry.id)
                )
            ).all()
            for code, debit, credit in rows:
                prior_debit, prior_credit = totals.get(code, (Decimal("0"), Decimal("0")))
                totals[code] = (prior_debit + debit, prior_credit + credit)
            assert sum((debit for debit, _ in totals.values()), Decimal("0")) == sum(
                (credit for _, credit in totals.values()), Decimal("0")
            )
            assert totals["2240"][1] == Decimal(finalized.json()["total_net"])

        adjustment = await client.post(
            f"{BASE}/payroll-runs/{run_id}/adjustments",
            headers=auth,
            json={
                "employee_id": employee_id,
                "component_code": "bonus",
                "amount": "100.00",
                "reason": "Workflow test adjustment",
            },
        )
        assert adjustment.status_code == 201, adjustment.text

        punch = await client.post(
            f"{BASE}/attendance/punches",
            headers=auth,
            json={
                "employee_id": employee_id,
                    "punch_at": f"{attendance_day}T09:00:00Z",

                "punch_type": "in",
                "external_id": f"P-{marker}-1",
                "source": "test",
                    "work_date": attendance_day,

            },
        )
        assert punch.status_code == 201, punch.text
        duplicate = await client.post(
            f"{BASE}/attendance/punches",
            headers=auth,
            json={
                "employee_id": employee_id,
                    "punch_at": f"{attendance_day}T09:00:00Z",

                "punch_type": "in",
                "external_id": f"P-{marker}-1",
                "source": "test",
                    "work_date": attendance_day,

            },
        )
        assert duplicate.status_code == 201, duplicate.text
        assert duplicate.json()["id"] == punch.json()["id"]

        reconcile = await client.post(
            f"{BASE}/attendance/reconcile",
            headers=auth,
            json={
                "employee_id": employee_id,
                    "start_date": attendance_day,
                    "end_date": attendance_day,

                "source": "test",
            },
        )
        assert reconcile.status_code == 200, reconcile.text
        assert reconcile.json()[0]["status"] in {"exception", "present"}

        leave = await client.post(
            f"{BASE}/leave-requests",
            headers=auth,
            json={
                "employee_id": employee_id,
                "leave_type": "casual",
                    "start_date": attendance_day,
                    "end_date": attendance_day,

                "days": "1.00",
                "status": "draft",
            },
        )
        assert leave.status_code == 201, leave.text
        leave_id = leave.json()["id"]
        submitted = await client.post(f"{BASE}/leave-requests/{leave_id}/submit", headers=auth)
        assert submitted.status_code == 200, submitted.text
        approved = await client.post(f"{BASE}/leave-requests/{leave_id}/approve", headers=auth, json={})
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
        assert approved.json()["balance_after"] is not None

        report = await client.post(
            f"{BASE}/compliance/reports/generate",
            headers=auth,
            json={"report_type": "pf", "period": period, "rule_set_id": str(rule_set_id)},
        )
        assert report.status_code == 201, report.text
        report_id = report.json()["id"]
        reviewed = await client.post(f"{BASE}/compliance/reports/{report_id}/review", headers=auth)
        assert reviewed.status_code == 200, reviewed.text
        submitted_report = await client.post(
            f"{BASE}/compliance/reports/{report_id}/submit",
            headers=auth,
            json={"external_reference": f"ACK-{marker}"},
        )
        assert submitted_report.status_code == 200, submitted_report.text

        requisition = await client.post(
            f"{BASE}/requisitions",
            headers=auth,
            json={"role_title": f"Engineer {marker}", "headcount": 1, "status": "draft"},
        )
        assert requisition.status_code == 201, requisition.text
        requisition_id = requisition.json()["id"]
        req_submit = await client.post(f"{BASE}/requisitions/{requisition_id}/submit", headers=auth)
        assert req_submit.status_code == 200, req_submit.text
        req_approve = await client.post(
            f"{BASE}/requisitions/{requisition_id}/decision",
            headers=auth,
            params={"approve": "true"},
            json={},
        )
        assert req_approve.status_code == 200, req_approve.text
        req_publish = await client.post(f"{BASE}/requisitions/{requisition_id}/publish", headers=auth)
        assert req_publish.status_code == 200, req_publish.text
        assert req_publish.json()["number"].startswith("REQ")

        candidate = await client.post(
            f"{BASE}/candidates",
            headers=auth,
            json={
                "first_name": "Candidate",
                "last_name": marker,
                "email": f"candidate-{marker.lower()}@example.com",
                "whatsapp_opt_in": True,
            },
        )
        assert candidate.status_code == 201, candidate.text
        candidate_id = candidate.json()["id"]
        application = await client.post(
            f"{BASE}/applications",
            headers=auth,
            json={
                "candidate_id": candidate_id,
                "requisition_id": requisition_id,
                "status": "interview",
            },
        )
        assert application.status_code == 201, application.text
        application_id = application.json()["id"]
        offer = await client.post(
            f"{BASE}/applications/{application_id}/offers",
            headers=auth,
            json={"salary_json": {"gross_monthly": "45000.00"}},
        )
        assert offer.status_code == 201, offer.text
        offer_id = offer.json()["id"]
        offer_submit = await client.post(f"{BASE}/offers/{offer_id}/submit", headers=auth)
        assert offer_submit.status_code == 200, offer_submit.text
        offer_approve = await client.post(
            f"{BASE}/offers/{offer_id}/decision",
            headers=auth,
            params={"approve": "true"},
            json={},
        )
        assert offer_approve.status_code == 200, offer_approve.text
        offer_send = await client.post(f"{BASE}/offers/{offer_id}/send", headers=auth)
        assert offer_send.status_code == 200, offer_send.text
        offer_accept = await client.post(
            f"{BASE}/offers/{offer_id}/accept",
            headers=auth,
            json={"employee_code": f"HIRE-{marker}"},
        )
        assert offer_accept.status_code == 200, offer_accept.text
        hired_id = offer_accept.json()["id"]

        signals = await client.post(f"{BASE}/ai/signals/generate", headers=auth)
        assert signals.status_code == 200, signals.text
        assert signals.json()
        signal_id = signals.json()[0]["id"]
        reviewed_signal = await client.post(
            f"{BASE}/ai/signals/{signal_id}/review",
            headers=auth,
            json={"review_status": "accepted", "notes": "Reviewed by HR"},
        )
        assert reviewed_signal.status_code == 200, reviewed_signal.text

        rejected_candidate = await client.post(
            f"{BASE}/candidates",
            headers=auth,
            json={
                "first_name": "Rejected",
                "last_name": marker,
                "email": f"rejected-{marker.lower()}@example.com",
                "whatsapp_opt_in": True,
            },
        )
        assert rejected_candidate.status_code == 201, rejected_candidate.text
        rejected_application = await client.post(
            f"{BASE}/applications",
            headers=auth,
            json={
                "candidate_id": rejected_candidate.json()["id"],
                "requisition_id": requisition_id,
                "status": "interview",
            },
        )
        assert rejected_application.status_code == 201, rejected_application.text
        rejected_offer = await client.post(
            f"{BASE}/applications/{rejected_application.json()['id']}/offers",
            headers=auth,
            json={"salary_json": {"gross_monthly": "40000.00"}},
        )
        assert rejected_offer.status_code == 201, rejected_offer.text
        rejected_offer_id = rejected_offer.json()["id"]
        rejected_offer_submit = await client.post(
            f"{BASE}/offers/{rejected_offer_id}/submit", headers=auth
        )
        assert rejected_offer_submit.status_code == 200, rejected_offer_submit.text
        rejected_offer_decision = await client.post(
            f"{BASE}/offers/{rejected_offer_id}/decision",
            headers=auth,
            params={"approve": "false"},
            json={"reason": "Budget revision"},
        )
        assert rejected_offer_decision.status_code == 200, rejected_offer_decision.text
        assert rejected_offer_decision.json()["status"] == "rejected"

        dispatch = await client.post(f"{BASE}/outbox/dispatch", headers=auth, json={"limit": 50})
        assert dispatch.status_code == 200, dispatch.text
        assert set(dispatch.json()).issuperset({"published", "failed", "dead_letter"})

        async with AsyncSessionLocal() as db:
            restricted = _Permissions({"hr.employee.read"})
            view = serialize_employee(await db.get(Employee, UUID(employee_id)), restricted)
            assert view["salary"] is None
            assert view["pan_number"] is None or view["pan_number"] != "ABCDE1234F"
            privileged = _Permissions(
                {"hr.employee.read", "hr.employee.salary.read", "hr.employee.sensitive.read"}
            )
            full = serialize_employee(await db.get(Employee, UUID(employee_id)), privileged)
            assert full["pan_number"] == "ABCDE1234F"
            await db.execute(delete(Employee).where(Employee.id == UUID(hired_id)))
            await db.commit()

        async with AsyncSessionLocal() as db:
            for item_id, flags in original_flags.items():
                item = await db.get(Employee, item_id)
                if item is not None:
                    (
                        item.pf_eligible,
                        item.esi_eligible,
                        item.pt_state,
                        item.tax_regime,
                    ) = flags
            await db.commit()
    finally:
        async with AsyncSessionLocal() as db:
            if offer_id:
                await db.execute(delete(Offer).where(Offer.id == UUID(offer_id)))
            if application_id:
                await db.execute(delete(Application).where(Application.id == UUID(application_id)))
            if candidate_id:
                await db.execute(delete(Candidate).where(Candidate.id == UUID(candidate_id)))
            if requisition_id:
                await db.execute(delete(Requisition).where(Requisition.id == UUID(requisition_id)))
            if report_id:
                await db.execute(delete(ComplianceReport).where(ComplianceReport.id == UUID(report_id)))
            if run_id:
                payment_entries = (
                    await db.scalars(
                        select(JournalEntry).where(
                            JournalEntry.source_module == "hr",
                            JournalEntry.source_document_type == "payroll_payment",
                            JournalEntry.source_document_id == UUID(run_id),
                        )
                    )
                ).all()
                for entry in payment_entries:
                    await db.execute(delete(JournalLine).where(JournalLine.journal_entry_id == entry.id))
                    await db.execute(delete(JournalEntry).where(JournalEntry.id == entry.id))
                await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.payroll_run_id == UUID(run_id)))
                await db.execute(delete(Payslip).where(Payslip.payroll_run_id == UUID(run_id)))
                await db.execute(delete(PayrollRun).where(PayrollRun.id == UUID(run_id)))
            if journal_id:
                await db.execute(delete(JournalLine).where(JournalLine.journal_entry_id == UUID(journal_id)))
                await db.execute(delete(JournalEntry).where(JournalEntry.id == UUID(journal_id)))
            if rule_set_id:
                await db.execute(delete(StatutoryRule).where(StatutoryRule.rule_set_id == rule_set_id))
                await db.execute(delete(StatutoryRuleSet).where(StatutoryRuleSet.id == rule_set_id))
            if employee_id:
                await db.execute(delete(AttendanceException).where(AttendanceException.employee_id == UUID(employee_id)))
                await db.execute(delete(AttendancePunch).where(AttendancePunch.employee_id == UUID(employee_id)))
                await db.execute(delete(Attendance).where(Attendance.employee_id == UUID(employee_id)))
                await db.execute(delete(LeaveLedger).where(LeaveLedger.employee_id == UUID(employee_id)))
                await db.execute(delete(LeaveBalance).where(LeaveBalance.employee_id == UUID(employee_id)))
                await db.execute(delete(LeaveRequest).where(LeaveRequest.employee_id == UUID(employee_id)))
                await db.execute(delete(EmployeeDocument).where(EmployeeDocument.employee_id == UUID(employee_id)))
                await db.execute(delete(Employee).where(Employee.id == UUID(employee_id)))
            await db.execute(delete(AiSignal).where(AiSignal.subject_id.in_([UUID(x) for x in [employee_id] if x])))
            await db.execute(delete(HrOutboxEvent))
            if financial_period_id:
                await db.execute(delete(FinancialPeriod).where(FinancialPeriod.id == UUID(financial_period_id)))
            if payment_period_id:
                await db.execute(delete(FinancialPeriod).where(FinancialPeriod.id == UUID(payment_period_id)))
            await db.commit()

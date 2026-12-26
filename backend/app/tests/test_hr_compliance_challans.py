from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.finance.models import JournalEntry, JournalLine
from app.modules.hr.models import PayrollRun, Payslip
from app.modules.identity.models import User

BASE = "/api/v1/hr"


@pytest.mark.asyncio
async def test_challan_ties_to_report_and_posts_remittance_journal(client, auth):
    marker = uuid4().hex[:8].upper()
    period = "2099-02"
    employee = await client.post(
        f"{BASE}/employees",
        headers=auth,
        json={
            "employee_code": f"CH-{marker}",
            "first_name": "Challan",
            "last_name": "Employee",
            "salary": "15000.00",
            "status": "active",
            "pf_eligible": True,
            "pt_state": "NA",
        },
    )
    assert employee.status_code == 201, employee.text
    employee_id = UUID(employee.json()["id"])

    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        run = PayrollRun(
            tenant_id=admin.tenant_id,
            created_by_id=admin.id,
            number=f"PR-CH-{marker}",
            period=period,
            status="processed",
            employee_count=1,
            total_gross=Decimal("15000.00"),
            total_deductions=Decimal("1800.00"),
            total_net=Decimal("13200.00"),
            total_employer_cost=Decimal("16800.00"),
        )
        db.add(run)
        await db.flush()
        payslip = Payslip(
            tenant_id=admin.tenant_id,
            created_by_id=admin.id,
            payslip_number=f"PS-CH-{marker}",
            payroll_run_id=run.id,
            employee_id=employee_id,
            status="generated",
            gross=Decimal("15000.00"),
            pf=Decimal("1800.00"),
            total_employee_deductions=Decimal("1800.00"),
            net_payable=Decimal("13200.00"),
            employee_deductions_json={"pf_employee": "1800.00"},
            employer_contributions_json={
                "employer_pf_eps": "720.00",
                "employer_pf_epf": "1080.00",
            },
            employer_cost=Decimal("3600.00"),
        )
        db.add(payslip)
        await db.commit()

    report = await client.post(
        f"{BASE}/compliance/reports/generate",
        headers=auth,
        json={"report_type": "pf", "period": period},
    )
    assert report.status_code == 201, report.text
    report_data = report.json()
    assert Decimal(report_data["payload_json"]["totals"]["pf_employee"]) == Decimal("1800.00")
    assert Decimal(report_data["payload_json"]["totals"]["employer_pf_eps"]) == Decimal("720.00")

    downloaded = await client.get(
        f"{BASE}/compliance/reports/{report_data['id']}/file", headers=auth
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"].startswith("text/csv")
    assert f"PS-CH-{marker}" in downloaded.text
    assert "TOTAL" in downloaded.text

    rejected = await client.post(
        f"{BASE}/compliance/challans",
        headers=auth,
        json={
            "rule_type": "pf",
            "period": period,
            "amount": "100.00",
            "report_id": report_data["id"],
        },
    )
    assert rejected.status_code == 422, rejected.text

    challan = await client.post(
        f"{BASE}/compliance/challans",
        headers=auth,
        json={"rule_type": "pf", "period": period, "report_id": report_data["id"]},
    )
    assert challan.status_code == 201, challan.text
    challan_data = challan.json()
    assert Decimal(challan_data["amount"]) == Decimal("3600.00")
    assert challan_data["report_id"] == report_data["id"]
    assert challan_data["due_date"] == "2099-03-15"

    paid = await client.post(
        f"{BASE}/compliance/challans/{challan_data['id']}/pay",
        headers=auth,
        json={"external_reference": f"UTRN-{marker}"},
    )
    assert paid.status_code == 200, paid.text
    paid_data = paid.json()
    assert paid_data["status"] == "paid"
    assert paid_data["journal_entry_id"] is not None

    async with AsyncSessionLocal() as db:
        entry = await db.get(JournalEntry, UUID(paid_data["journal_entry_id"]))
        assert entry is not None
        assert entry.status == "posted"
        lines = list(
            (
                await db.scalars(
                    select(JournalLine).where(JournalLine.journal_entry_id == entry.id)
                )
            ).all()
        )
        assert sum((line.debit for line in lines), Decimal("0")) == Decimal("3600.00")
        assert sum((line.credit for line in lines), Decimal("0")) == Decimal("3600.00")
        assert len(lines) == 3

    calendar = await client.get(
        f"{BASE}/compliance/calendar",
        headers=auth,
        params={"from": "2099-02-01", "to": "2099-04-30"},
    )
    assert calendar.status_code == 200, calendar.text
    matching = [
        item
        for item in calendar.json()["items"]
        if item["rule_type"] == "pf" and item["period"] == period
    ]
    assert matching and matching[0]["status"] == "paid"
    assert matching[0]["challan_id"] == challan_data["id"]

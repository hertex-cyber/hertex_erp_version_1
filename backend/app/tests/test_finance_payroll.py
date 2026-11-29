from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.db.session import AsyncSessionLocal
from app.modules.finance.models import (
    Account,
    FinancialPeriod,
    JournalEntry,
    JournalLine,
)
from app.modules.hr.models import Employee, PayrollRun, Payslip, StatutoryRule, StatutoryRuleSet
from app.modules.hr.statutory import compute_statutory, resolve_rule_set


@pytest.mark.asyncio
async def test_payroll_process_posts_balanced_month_end_journal_once(client, auth):
    marker = uuid4().hex[:8].upper()
    period_name = f"Payroll test {marker}"
    employee_code = f"PAY-{marker}"
    payroll_period = "2097-02"
    employee_id = None
    run_id = None
    journal_id = None
    financial_period_id = None
    rule_set_id = None
    expected = {
        "gross": Decimal("0"),
        "pf": Decimal("0"),
        "esi": Decimal("0"),
        "tds": Decimal("0"),
        "net": Decimal("0"),
        "gratuity": Decimal("0"),
        "deductions": Decimal("0"),
    }

    try:
        financial_period = await client.post(
            "/api/v1/finance/periods",
            headers=auth,
            json={
                "name": period_name,
                "start_date": "2097-01-01",
                "end_date": "2097-12-31",
            },
        )
        assert financial_period.status_code == 201, financial_period.text
        financial_period_id = financial_period.json()["id"]

        employee = await client.post(
            "/api/v1/hr/employees",
            headers=auth,
            json={
                "employee_code": employee_code,
                "first_name": "Payroll",
                "last_name": "Test",
                "salary": "60000.00",
                "status": "active",
            },
        )
        assert employee.status_code == 201, employee.text
        employee_id = employee.json()["id"]

        run = await client.post(
            "/api/v1/hr/payroll-runs",
            headers=auth,
            json={"period": payroll_period},
        )
        assert run.status_code == 201, run.text
        run_id = run.json()["id"]
        async with AsyncSessionLocal() as db:
            created_employee = await db.get(Employee, UUID(employee_id))
            rule_set = await db.scalar(
                select(StatutoryRuleSet).where(
                    StatutoryRuleSet.tenant_id == created_employee.tenant_id,
                    StatutoryRuleSet.status == "draft",
                )
            )
            assert rule_set is not None, "seed statutory rule set is missing"
            rule_set_id = rule_set.id
            rule_set.status = "active"
            rules = list(
                (
                    await db.scalars(
                        select(StatutoryRule).where(
                            StatutoryRule.rule_set_id == rule_set.id,
                        )
                    )
                ).all()
            )
            for rule in rules:
                rule.status = "active"
                rule.rule_value_json = {
                    **rule.rule_value_json,
                    "verification": "VERIFIED",
                }
            employees = list(
                (
                    await db.scalars(
                        select(Employee).where(
                            Employee.tenant_id == created_employee.tenant_id,
                            Employee.is_active.is_(True),
                            Employee.status == "active",
                        )
                    )
                ).all()
            )
            resolved = await resolve_rule_set(
                db,
                created_employee.tenant_id,
                date(2097, 2, 28),
                rule_set_id=rule_set.id,
            )
            for item in employees:
                item.pf_eligible = False
                item.esi_eligible = False
                item.pt_state = "NA"
                item.tax_regime = "new"
                computation = compute_statutory(
                    item, Decimal(item.salary or 0), resolved
                )
                assert not computation.validation_errors, computation.validation_errors
                expected["gross"] += computation.gross
                expected["pf"] += computation.employee_deductions["pf_employee"]
                expected["esi"] += computation.employee_deductions["esi_employee"]
                expected["tds"] += computation.employee_deductions["tds"]
                expected["net"] += computation.net_payable
                expected["gratuity"] += computation.employer_contributions["gratuity"]
                expected["deductions"] += computation.total_employee_deductions
            await db.commit()

        duplicate = await client.post(
            "/api/v1/hr/payroll-runs",
            headers=auth,
            json={"period": payroll_period},
        )
        assert duplicate.status_code == 409, duplicate.text

        processed = await client.post(
            f"/api/v1/hr/payroll-runs/{run_id}/process",
            headers=auth,
        )
        assert processed.status_code == 200, processed.text
        run_data = processed.json()
        journal_id = run_data["journal_entry_id"]
        assert run_data["status"] == "processed"
        assert Decimal(run_data["total_gross"]) == expected["gross"]
        assert Decimal(run_data["total_deductions"]) == expected["deductions"]
        assert Decimal(run_data["total_net"]) == expected["net"]

        retry = await client.post(
            f"/api/v1/hr/payroll-runs/{run_id}/process",
            headers=auth,
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["journal_entry_id"] == journal_id

        attempted_status_change = await client.patch(
            f"/api/v1/hr/payroll-runs/{run_id}",
            headers=auth,
            json={"status": "draft"},
        )
        assert attempted_status_change.status_code == 200, attempted_status_change.text
        assert attempted_status_change.json()["status"] == "processed"

        async with AsyncSessionLocal() as db:
            entry = await db.scalar(
                select(JournalEntry).where(JournalEntry.id == UUID(journal_id))
            )
            assert entry is not None
            assert entry.status == "posted"
            assert entry.entry_date == date(2097, 2, 28)
            rows = (
                await db.execute(
                    select(JournalLine, Account.code)
                    .join(Account, Account.id == JournalLine.account_id)
                    .where(JournalLine.journal_entry_id == entry.id)
                )
            ).all()
            journal_accounts: dict[str, tuple[Decimal, Decimal]] = {}
            for line, code in rows:
                debit, credit = journal_accounts.get(code, (Decimal("0"), Decimal("0")))
                journal_accounts[code] = (debit + line.debit, credit + line.credit)
            assert journal_accounts["5200"] == (
                expected["gross"] + expected["gratuity"],
                Decimal("0.00"),
            )
            assert journal_accounts["2240"] == (Decimal("0.00"), expected["net"])
            for code, key in (("2210", "pf"), ("2220", "esi"), ("2230", "tds"), ("2280", "gratuity")):
                if expected[key]:
                    assert journal_accounts[code] == (Decimal("0.00"), expected[key])

    finally:
        async with AsyncSessionLocal() as db:
            if rule_set_id:
                rule_set = await db.get(StatutoryRuleSet, UUID(str(rule_set_id)))
                if rule_set is not None:
                    rule_set.status = "draft"
                rules = list(
                    (
                        await db.scalars(
                            select(StatutoryRule).where(
                                StatutoryRule.rule_set_id == rule_set_id
                            )
                        )
                    ).all()
                )
                for rule in rules:
                    rule.status = "draft"
                    rule.rule_value_json = {
                        **rule.rule_value_json,
                        "verification": "UNVERIFIED",
                    }
            if run_id:
                await db.execute(delete(Payslip).where(Payslip.payroll_run_id == UUID(run_id)))
                await db.execute(delete(PayrollRun).where(PayrollRun.id == UUID(run_id)))
            if journal_id:
                await db.execute(
                    delete(JournalLine).where(
                        JournalLine.journal_entry_id == UUID(journal_id)
                    )
                )
                await db.execute(
                    delete(JournalEntry).where(JournalEntry.id == UUID(journal_id))
                )
            if employee_id:
                await db.execute(delete(Employee).where(Employee.id == UUID(employee_id)))
            if financial_period_id:
                await db.execute(
                    delete(FinancialPeriod).where(
                        FinancialPeriod.id == UUID(financial_period_id)
                    )
                )
            await db.commit()

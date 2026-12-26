from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.hr.models import (
    AttendanceException,
    Employee,
    LeavePolicy,
    PayrollRun,
    Payslip,
)
from app.modules.identity.models import User

BASE = "/api/v1/hr"


async def _create_employee(client, auth, marker: str, **extra):
    payload = {
        "employee_code": f"EXT-{marker}",
        "first_name": "Extension",
        "last_name": "Employee",
        "email": f"ext-{marker.lower()}@example.com",
        "salary": "40000.00",
        "status": "active",
        "pf_eligible": False,
        "esi_eligible": False,
        "pt_state": "NA",
    }
    payload.update(extra)
    response = await client.post(f"{BASE}/employees", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_employee_org_movement_documents_exit_settlement_and_rehire(client, auth):
    marker = uuid4().hex[:8].upper()
    manager = await _create_employee(client, auth, f"MGR{marker}")
    employee = await _create_employee(
        client,
        auth,
        f"ORG{marker}",
        reporting_manager_id=manager["id"],
        position_code="ENG-1",
        grade="L1",
        work_location="Bengaluru",
        legal_entity="Hertex India",
        cost_center_code="CC-ENG",
        probation_end_date="2098-06-30",
        emergency_contact_name="Parent",
        emergency_contact_phone="9999999999",
    )
    employee_id = employee["id"]
    assert employee["grade"] == "L1"
    assert employee["reporting_manager_id"] == manager["id"]

    movement = await client.post(
        f"{BASE}/employees/{employee_id}/movements",
        headers=auth,
        json={
            "movement_type": "promotion",
            "effective_date": "2098-05-01",
            "to_designation": "Senior Engineer",
            "to_grade": "L2",
            "new_salary": "55000.00",
            "reason": "Annual promotion",
        },
    )
    assert movement.status_code == 201, movement.text
    movements = await client.get(f"{BASE}/employees/{employee_id}/movements", headers=auth)
    assert movements.status_code == 200, movements.text
    assert movements.json()["total"] >= 1
    refreshed = await client.get(f"{BASE}/employees/{employee_id}", headers=auth)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["grade"] == "L2"
    assert refreshed.json()["designation"] == "Senior Engineer"

    document = await client.post(
        f"{BASE}/employees/{employee_id}/documents",
        headers=auth,
        json={"document_type": "pan", "document_id": str(uuid4())},
    )
    assert document.status_code == 201, document.text
    verified = await client.post(
        f"{BASE}/employee-documents/{document.json()['id']}/verify",
        headers=auth,
        json={"status": "verified", "notes": "Checked"},
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"

    exited = await client.post(
        f"{BASE}/employees/{employee_id}/exit",
        headers=auth,
        json={
            "date_of_exit": date.today().isoformat(),
            "exit_reason": "Resignation",
            "exit_type": "voluntary",
            "rehire_eligible": True,
        },
    )
    assert exited.status_code == 200, exited.text
    settlement = await client.post(
        f"{BASE}/employees/{employee_id}/exit-settlements",
        headers=auth,
        json={
            "date_of_exit": date.today().isoformat(),
            "leave_encashment_days": "3",
            "other_payments": "100.00",
            "clearance_json": {"it": "cleared"},
        },
    )
    assert settlement.status_code == 201, settlement.text
    assert Decimal(settlement.json()["net_settlement"]) > 0
    settlement_id = settlement.json()["id"]
    approved = await client.post(f"{BASE}/exit-settlements/{settlement_id}/approve", headers=auth)
    assert approved.status_code == 200, approved.text
    paid = await client.post(
        f"{BASE}/exit-settlements/{settlement_id}/pay",
        headers=auth,
        json={"payment_reference": f"SETTLE-{marker}"},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"

    rehired = await client.post(
        f"{BASE}/employees/{employee_id}/rehire",
        headers=auth,
        json={"reason": "Rehire approved", "designation": "Senior Engineer"},
    )
    assert rehired.status_code == 200, rehired.text
    assert rehired.json()["status"] == "draft"
    assert rehired.json()["date_of_exit"] is None

    roles = await client.get(f"{BASE}/provisionable-roles", headers=auth)
    assert roles.status_code == 200, roles.text
    role_slugs = {role["slug"] for role in roles.json()}
    assert "team_member" in role_slugs
    assert "tenant_admin" not in role_slugs
    provision = await client.post(
        f"{BASE}/employees/{employee_id}/provision-user",
        headers=auth,
        json={
            "email": f"provision-{marker.lower()}@example.com",
            "menu_keys": ["hr", "projects"],
        },
    )
    assert provision.status_code == 200, provision.text
    provisioned = provision.json()
    assert provisioned["status"] == "provisioned"
    assert provisioned["role_slug"] == "team_member"
    assert len(provisioned["temporary_password"]) >= 12
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": provisioned["email"], "password": provisioned["temporary_password"]},
    )
    assert login.status_code == 200, login.text
    employee_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    permissions = await client.get("/api/v1/auth/permissions", headers=employee_headers)
    assert permissions.status_code == 200, permissions.text
    permission_body = permissions.json()
    assert set(permission_body["menus"]) == {"hr", "projects"}
    assert "hr.ess.use" in permission_body["permissions"]
    assert "analytics.dashboard.read" not in permission_body["permissions"]
    for forbidden in ("hr.employee.read", "hr.leaverequest.read", "hr.attendance.read", "hr.leavebalance.read"):
        assert forbidden not in permission_body["permissions"]
    self_profile = await client.get(f"{BASE}/ess/me", headers=employee_headers)
    assert self_profile.status_code == 200, self_profile.text
    assert self_profile.json()["id"] == employee_id
    admin_employees = await client.get(f"{BASE}/employees", headers=employee_headers)
    assert admin_employees.status_code == 403, admin_employees.text


@pytest.mark.asyncio
async def test_attendance_shifts_holidays_roster_regularization_and_comp_off(client, auth):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(client, auth, f"ATT{marker}")
    employee_id = employee["id"]

    shift = await client.post(
        f"{BASE}/shifts",
        headers=auth,
        json={
            "code": f"DAY-{marker}",
            "name": "Day Shift",
            "start_time": "09:00:00",
            "end_time": "18:00:00",
        },
    )
    assert shift.status_code == 201, shift.text
    shift_id = shift.json()["id"]
    shifts = await client.get(f"{BASE}/shifts", headers=auth)
    assert shifts.status_code == 200, shifts.text
    assert shifts.json()["total"] >= 1

    holiday = await client.post(
        f"{BASE}/holidays",
        headers=auth,
        json={"name": "Test Holiday", "holiday_date": "2098-05-01", "location": "ALL"},
    )
    assert holiday.status_code == 201, holiday.text
    updated_holiday = await client.patch(
        f"{BASE}/holidays/{holiday.json()['id']}",
        headers=auth,
        json={"is_optional": True},
    )
    assert updated_holiday.status_code == 200, updated_holiday.text

    roster = await client.post(
        f"{BASE}/attendance/rosters",
        headers=auth,
        json={
            "employee_id": employee_id,
            "work_date": "2098-05-01",
            "shift_id": shift_id,
            "is_holiday": True,
        },
    )
    assert roster.status_code == 201, roster.text

    reconciled = await client.post(
        f"{BASE}/attendance/reconcile",
        headers=auth,
        json={
            "employee_id": employee_id,
            "start_date": "2098-05-01",
            "end_date": "2098-05-01",
            "source": "test",
        },
    )
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()[0]["status"] == "holiday"

    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        employee_row = await db.get(Employee, UUID(employee_id))
        assert admin is not None and employee_row is not None
        exception = AttendanceException(
            tenant_id=admin.tenant_id,
            created_by_id=admin.id,
            employee_id=employee_row.id,
            work_date=date(2098, 5, 2),
            exception_type="missing_pair",
            source="test",
            resolution_status="open",
        )
        db.add(exception)
        await db.commit()
        exception_id = exception.id

    regularized = await client.post(
        f"{BASE}/attendance/regularize",
        headers=auth,
        json={
            "exception_id": str(exception_id),
            "status": "present",
            "reason": "Biometric outage",
            "check_in": "09:00:00",
            "check_out": "18:00:00",
        },
    )
    assert regularized.status_code == 200, regularized.text
    assert regularized.json()["status"] == "present"

    comp_off = await client.post(
        f"{BASE}/attendance/comp-off-credits",
        headers=auth,
        json={
            "employee_id": employee_id,
            "worked_date": "2098-05-03",
            "overtime_minutes": 480,
        },
    )
    assert comp_off.status_code == 201, comp_off.text
    assert Decimal(comp_off.json()["days"]) == Decimal("1.00")
    balances = await client.get(f"{BASE}/leave-balances/{employee_id}", headers=auth)
    assert balances.status_code == 200, balances.text
    assert any(item["leave_type"] == "comp_off" for item in balances.json()["items"])


@pytest.mark.asyncio
async def test_leave_encashment_carry_forward_and_calendar(client, auth):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(client, auth, f"LV{marker}")
    employee_id = UUID(employee["id"])
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        db.add(
            LeavePolicy(
                tenant_id=admin.tenant_id,
                created_by_id=admin.id,
                code=f"CAS-{marker}",
                leave_type="casual",
                accrual_method="annual",
                accrual_rate=Decimal("12"),
                max_days=Decimal("12"),
                carry_forward_limit=Decimal("2"),
                encashment_allowed=True,
                status="active",
            )
        )
        await db.commit()

    adjusted = await client.post(
        f"{BASE}/leave-balances/adjust",
        headers=auth,
        json={
            "employee_id": str(employee_id),
            "leave_type": "casual",
            "financial_year": "2098-99",
            "days": "5",
            "notes": "Opening adjustment",
        },
    )
    assert adjusted.status_code == 200, adjusted.text
    encashed = await client.post(
        f"{BASE}/leave-encashments",
        headers=auth,
        json={
            "employee_id": str(employee_id),
            "leave_type": "casual",
            "financial_year": "2098-99",
            "days": "2",
            "notes": "Annual encashment",
        },
    )
    assert encashed.status_code == 201, encashed.text
    assert Decimal(encashed.json()["available"]) == Decimal("3")

    carried = await client.post(
        f"{BASE}/leave-carry-forward",
        headers=auth,
        json={
            "employee_id": str(employee_id),
            "leave_type": "casual",
            "from_financial_year": "2098-99",
            "to_financial_year": "2099-00",
            "notes": "Carry forward",
        },
    )
    assert carried.status_code == 200, carried.text
    assert Decimal(carried.json()["available"]) == Decimal("2")
    source = await client.get(
        f"{BASE}/leave-balances/{employee_id}",
        headers=auth,
        params={"financial_year": "2098-99"},
    )
    assert source.status_code == 200, source.text
    assert Decimal(source.json()["items"][0]["available"]) == Decimal("1")

    holiday = await client.post(
        f"{BASE}/holidays",
        headers=auth,
        json={"name": "Calendar Holiday", "holiday_date": "2098-06-15", "location": "ALL"},
    )
    assert holiday.status_code == 201, holiday.text
    calendar = await client.get(
        f"{BASE}/leave-calendar",
        headers=auth,
        params={"start_date": "2098-06-01", "end_date": "2098-06-30"},
    )
    assert calendar.status_code == 200, calendar.text
    assert any(item["holiday_date"] == "2098-06-15" for item in calendar.json()["holidays"])


@pytest.mark.asyncio
async def test_payroll_exports_compliance_and_reports(client, auth):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(
        client, auth, f"PAY{marker}", cost_center_code="CC-OPS", salary="15000.00"
    )
    employee_id = UUID(employee["id"])
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        run = PayrollRun(
            tenant_id=admin.tenant_id,
            created_by_id=admin.id,
            number=f"PR-EXT-{marker}",
            period="2098-04",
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
            number=f"PS-EXT-{marker}",
            payslip_number=f"PS-EXT-{marker}",
            payroll_run_id=run.id,
            employee_id=employee_id,
            status="posted",
            currency="INR",
            cost_center_code="CC-OPS",
            gross=Decimal("15000.00"),
            pf=Decimal("1800.00"),
            esi=Decimal("100.00"),
            tds=Decimal("500.00"),
            other_deductions=Decimal("200.00"),
            total_employee_deductions=Decimal("2600.00"),
            net_payable=Decimal("12400.00"),
            employer_cost=Decimal("18000.00"),
            earnings_json={"basic": "15000.00"},
            employee_deductions_json={"pf_employee": "1800.00"},
            employer_contributions_json={"pf_employer": "1800.00", "esi_employer": "120.00"},
        )
        db.add(payslip)
        await db.commit()
        run_id = run.id
        payslip_id = payslip.id

    bank = await client.get(f"{BASE}/payroll-runs/{run_id}/bank-export", headers=auth)
    assert bank.status_code == 200, bank.text
    assert "text/csv" in bank.headers["content-type"]
    assert employee["employee_code"] in bank.text
    remittance = await client.get(f"{BASE}/payroll-runs/{run_id}/remittance", headers=auth)
    assert remittance.status_code == 200, remittance.text
    assert remittance.json()["remittance"]["pf_employee"] == "1800.00"
    allocations = await client.get(
        f"{BASE}/payroll-runs/{run_id}/cost-center-allocation", headers=auth
    )
    assert allocations.status_code == 200, allocations.text
    assert allocations.json()["allocations"][0]["cost_center_code"] == "CC-OPS"

    detail = await client.get(f"{BASE}/payslips/{payslip_id}/detail", headers=auth)
    assert detail.status_code == 200, detail.text
    assert detail.json()["payslip"]["employee"]["employee_code"] == employee["employee_code"]
    exported = await client.get(f"{BASE}/payslips/{payslip_id}/export", headers=auth)
    assert exported.status_code == 200, exported.text
    assert "PS-EXT-" in exported.text

    register = await client.get(
        f"{BASE}/statutory/registers/pf", headers=auth, params={"period": "2098-04"}
    )
    assert register.status_code == 200, register.text
    assert register.json()["totals"]["employee_amount"] == "1800.00"
    form16 = await client.get(
        f"{BASE}/compliance/form16/{employee_id}/2098-99", headers=auth
    )
    assert form16.status_code == 200, form16.text
    assert form16.json()["payslip_count"] == 1
    gratuity = await client.get(f"{BASE}/statutory/gratuity/{employee_id}", headers=auth)
    assert gratuity.status_code == 200, gratuity.text

    for report_type in (
        "headcount",
        "attrition",
        "leave_liability",
        "payroll_summary",
        "recruitment_pipeline",
        "adverse_impact",
        "attendance_summary",
    ):
        response = await client.get(f"{BASE}/reports/{report_type}", headers=auth)
        assert response.status_code == 200, (report_type, response.text)
    adverse = await client.get(f"{BASE}/analytics/adverse-impact", headers=auth)
    assert adverse.status_code == 200, adverse.text


@pytest.mark.asyncio
async def test_recruitment_publishing_interviews_offers_and_ess_mss(client, auth):
    marker = uuid4().hex[:8].upper()
    manager = await _create_employee(client, auth, f"RMGR{marker}")
    report = await _create_employee(
        client, auth, f"RREP{marker}", reporting_manager_id=manager["id"]
    )
    for employee in (manager, report):
        adjusted = await client.post(
            f"{BASE}/leave-balances/adjust",
            headers=auth,
            json={
                "employee_id": employee["id"],
                "leave_type": "casual",
                "financial_year": "2098-99",
                "days": "10",
                "notes": "Opening balance",
            },
        )
        assert adjusted.status_code == 200, adjusted.text
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        manager_row = await db.get(Employee, UUID(manager["id"]))
        assert admin is not None and manager_row is not None
        manager_row.user_id = admin.id
        await db.commit()

    requisition = await client.post(
        f"{BASE}/requisitions",
        headers=auth,
        json={
            "role_title": f"Engineer {marker}",
            "headcount": 1,
            "location": "Remote",
            "job_type": "full_time",
            "budget_min": "50000.00",
            "budget_max": "100000.00",
        },
    )
    assert requisition.status_code == 201, requisition.text
    req_id = requisition.json()["id"]
    submitted = await client.post(f"{BASE}/requisitions/{req_id}/submit", headers=auth)
    assert submitted.status_code == 200, submitted.text
    approved = await client.post(
        f"{BASE}/requisitions/{req_id}/decision", headers=auth, params={"approve": "true"}, json={}
    )
    assert approved.status_code == 200, approved.text

    posting = await client.post(
        f"{BASE}/job-postings",
        headers=auth,
        json={
            "requisition_id": req_id,
            "title": f"Engineer {marker}",
            "description": "Build things",
            "location": "Remote",
            "job_type": "full_time",
            "is_public": True,
        },
    )
    assert posting.status_code == 201, posting.text
    published = await client.post(
        f"{BASE}/job-postings/{posting.json()['id']}/publish", headers=auth, json={}
    )
    assert published.status_code == 200, published.text
    slug = published.json()["slug"]
    careers = await client.get(f"{BASE}/careers")
    assert careers.status_code == 200, careers.text
    assert any(item["slug"] == slug for item in careers.json()["items"])
    applied = await client.post(
        f"{BASE}/careers/{slug}/apply",
        json={
            "first_name": "Public",
            "last_name": "Candidate",
            "email": f"public-{marker.lower()}@example.com",
            "phone": f"98{marker}",
            "consent_status": "granted",
        },
    )
    assert applied.status_code == 201, applied.text
    app_id = applied.json()["application_id"]

    candidate = await client.post(
        f"{BASE}/candidates",
        headers=auth,
        json={
            "first_name": "Recruit",
            "last_name": "Candidate",
            "email": f"recruit-{marker.lower()}@example.com",
            "phone": f"97{marker}",
        },
    )
    assert candidate.status_code == 201, candidate.text
    candidate_id = candidate.json()["id"]
    consent = await client.post(
        f"{BASE}/candidates/{candidate_id}/consent",
        headers=auth,
        json={"consent_status": "granted", "consent_text": "Explicit consent"},
    )
    assert consent.status_code == 200, consent.text
    pool = await client.post(
        f"{BASE}/candidates/{candidate_id}/talent-pool",
        headers=auth,
        json={"talent_pool": True, "skills_json": {"skills": ["python", "sql"]}},
    )
    assert pool.status_code == 200, pool.text
    duplicates = await client.get(
        f"{BASE}/recruitment/candidates/duplicates",
        headers=auth,
        params={"phone": f"97{marker}"},
    )
    assert duplicates.status_code == 200, duplicates.text
    assert duplicates.json()["total"] >= 1
    fit = await client.get(f"{BASE}/candidates/{candidate_id}/fit-score", headers=auth)
    assert fit.status_code == 200, fit.text

    first_interview = await client.post(
        f"{BASE}/interviews",
        headers=auth,
        json={
            "application_id": app_id,
            "scheduled_at": "2098-07-01T10:00:00+00:00",
            "duration_minutes": 60,
            "interviewer_ids": {"ids": ["interviewer-1"]},
            "timezone": "Asia/Kolkata",
        },
    )
    assert first_interview.status_code == 201, first_interview.text
    conflict = await client.post(
        f"{BASE}/interviews",
        headers=auth,
        json={
            "application_id": app_id,
            "scheduled_at": "2098-07-01T10:30:00+00:00",
            "duration_minutes": 60,
            "interviewer_ids": {"ids": ["interviewer-1"]},
        },
    )
    assert conflict.status_code == 409, conflict.text
    check = await client.get(
        f"{BASE}/interviews/conflicts",
        headers=auth,
        params={
            "scheduled_at": "2098-07-01T10:30:00+00:00",
            "duration_minutes": 60,
            "interviewer_ids": "interviewer-1",
        },
    )
    assert check.status_code == 200, check.text
    assert check.json()["has_conflict"] is True
    rescheduled = await client.post(
        f"{BASE}/interviews/{first_interview.json()['id']}/reschedule",
        headers=auth,
        json={
            "scheduled_at": "2098-07-01T12:00:00+00:00",
            "duration_minutes": 45,
            "reason": "Panel availability",
        },
    )
    assert rescheduled.status_code == 200, rescheduled.text
    cancelled = await client.post(
        f"{BASE}/interviews/{first_interview.json()['id']}/cancel",
        headers=auth,
        json={"reason": "Candidate request"},
    )
    assert cancelled.status_code == 200, cancelled.text

    over_budget = await client.post(
        f"{BASE}/applications/{app_id}/offers",
        headers=auth,
        json={
            "salary_json": {"gross_monthly": "120000.00"},
            "effective_date": "2098-08-01",
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        },
    )
    assert over_budget.status_code in (400, 422), over_budget.text
    offer = await client.post(
        f"{BASE}/applications/{app_id}/offers",
        headers=auth,
        json={
            "salary_json": {"gross_monthly": "75000.00"},
            "effective_date": "2098-08-01",
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
            "esignature_reference": "ESIGN-1",
        },
    )
    assert offer.status_code == 201, offer.text
    offer_id = offer.json()["id"]
    submitted_offer = await client.post(f"{BASE}/offers/{offer_id}/submit", headers=auth)
    assert submitted_offer.status_code == 200, submitted_offer.text
    approved_offer = await client.post(
        f"{BASE}/offers/{offer_id}/decision",
        headers=auth,
        params={"approve": "true"},
        json={},
    )
    assert approved_offer.status_code == 200, approved_offer.text
    sent_offer = await client.post(f"{BASE}/offers/{offer_id}/send", headers=auth)
    assert sent_offer.status_code == 200, sent_offer.text

    leave = await client.post(
        f"{BASE}/leave-requests",
        headers=auth,
        json={
            "employee_id": report["id"],
            "leave_type": "casual",
            "start_date": "2098-09-01",
            "end_date": "2098-09-01",
            "status": "pending",
            "reason": "Personal",
        },
    )
    assert leave.status_code == 201, leave.text

    me = await client.get(f"{BASE}/ess/me", headers=auth)
    assert me.status_code == 200, me.text
    assert me.json()["id"] == manager["id"]
    profile = await client.patch(
        f"{BASE}/ess/me",
        headers=auth,
        json={"phone": "8888888888", "emergency_contact_name": "Contact"},
    )
    assert profile.status_code == 200, profile.text
    assert profile.json()["phone"] == "8888888888"
    ess_leave = await client.post(
        f"{BASE}/ess/leave-requests",
        headers=auth,
        json={
            "employee_id": manager["id"],
            "leave_type": "casual",
            "start_date": "2098-09-10",
            "end_date": "2098-09-10",
            "status": "pending",
            "reason": "Self request",
        },
    )
    assert ess_leave.status_code == 201, ess_leave.text
    assert ess_leave.json()["employee_id"] == manager["id"]
    for path in (
        "/ess/leave-balances",
        "/ess/leave-requests",
        "/ess/attendance",
    ):
        response = await client.get(f"{BASE}{path}", headers=auth)
        assert response.status_code == 200, (path, response.text)

    team = await client.get(f"{BASE}/mss/team", headers=auth)
    assert team.status_code == 200, team.text
    assert any(item["id"] == report["id"] for item in team.json()["items"])
    approvals = await client.get(f"{BASE}/mss/approvals", headers=auth)
    assert approvals.status_code == 200, approvals.text
    assert any(item["id"] == leave.json()["id"] for item in approvals.json()["items"])
    approved_leave = await client.post(
        f"{BASE}/mss/leave-requests/{leave.json()['id']}/approve",
        headers=auth,
        json={"reason": "Approved by manager"},
    )
    assert approved_leave.status_code == 200, approved_leave.text
    assert approved_leave.json()["status"] == "approved"
    exceptions = await client.get(f"{BASE}/mss/attendance-exceptions", headers=auth)
    assert exceptions.status_code == 200, exceptions.text


@pytest.mark.asyncio
async def test_hr_generic_lists_return_fields_and_apply_filters(client, auth):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(
        client,
        auth,
        f"LST{marker}",
        address="12 Residency Road, Bengaluru",
        middle_name="Kumar",
    )
    assert employee["address"] == "12 Residency Road, Bengaluru"
    assert employee["middle_name"] == "Kumar"

    rule_set = await client.post(
        f"{BASE}/statutory-rule-sets",
        headers=auth,
        json={
            "code": f"RS-{marker}",
            "financial_year": "2098-99",
            "effective_from": "2098-04-01",
            "effective_to": "2099-03-31",
            "state_code": "KA",
            "compliance_reviewer": "Compliance Lead",
        },
    )
    assert rule_set.status_code == 201, rule_set.text
    assert rule_set.json()["status"] == "draft"

    listed = await client.get(
        f"{BASE}/statutory-rule-sets",
        headers=auth,
        params={"status": "draft", "size": 100},
    )
    assert listed.status_code == 200, listed.text
    rows = listed.json()["items"]
    row = next(item for item in rows if item["id"] == rule_set.json()["id"])
    assert row["code"] == f"RS-{marker}"
    assert row["financial_year"] == "2098-99"
    assert row["state_code"] == "KA"
    assert row["effective_from"].startswith("2098-04-01")
    assert row["compliance_reviewer"] == "Compliance Lead"
    assert all(item["status"] == "draft" for item in rows)

    active = await client.get(
        f"{BASE}/statutory-rule-sets",
        headers=auth,
        params={"status": "active", "size": 100},
    )
    assert active.status_code == 200, active.text
    assert all(item["id"] != rule_set.json()["id"] for item in active.json()["items"])


@pytest.mark.asyncio
async def test_ess_and_mss_without_linked_employee_return_empty_state(client, auth):
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        employees = (await db.scalars(select(Employee).where(Employee.user_id == admin.id))).all()
        for employee in employees:
            employee.user_id = None
        await db.commit()

    profile = await client.get(f"{BASE}/ess/me", headers=auth)
    assert profile.status_code == 200, profile.text
    assert profile.json() is None
    for path in (
        "/ess/payslips",
        "/ess/leave-balances",
        "/ess/leave-requests",
        "/ess/attendance",
    ):
        response = await client.get(f"{BASE}{path}", headers=auth)
        assert response.status_code == 200, (path, response.text)
        assert response.json()["items"] == []
    form16 = await client.get(f"{BASE}/ess/form16/2026-27", headers=auth)
    assert form16.status_code == 200, form16.text
    assert form16.json()["payslip_count"] == 0

    team = await client.get(f"{BASE}/mss/team", headers=auth)
    assert team.status_code == 200, team.text
    assert team.json()["items"] == []
    for path in ("/mss/approvals", "/mss/attendance-exceptions"):
        response = await client.get(f"{BASE}{path}", headers=auth)
        assert response.status_code == 200, (path, response.text)
        assert response.json()["items"] == []

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.db.session import AsyncSessionLocal
from app.modules.hr import attendance as attendance_service
from app.modules.hr.models import (
    AttendanceImportBatch,
    Employee,
    EmployeeDocument,
    TaxDeclaration,
)
from app.modules.hr.tax import payroll_declaration
from app.modules.identity.models import User

BASE = "/api/v1/hr"


async def _create_employee(client, auth, marker: str, **extra):
    payload = {
        "employee_code": f"P1-{marker}",
        "first_name": "P1",
        "last_name": "Employee",
        "email": f"p1-{marker.lower()}@example.com",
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


async def _provision_ess(client, auth, employee_id: str, marker: str) -> dict[str, str]:
    response = await client.post(
        f"{BASE}/employees/{employee_id}/provision-user",
        headers=auth,
        json={
            "email": f"ess-{marker.lower()}@example.com",
            "menu_keys": ["hr"],
        },
    )
    assert response.status_code == 200, response.text
    login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": response.json()["email"],
            "password": response.json()["temporary_password"],
        },
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_tax_declaration_workflow_proofs_rejection_verification_and_payroll(
    client, auth
):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(client, auth, marker)
    employee_id = UUID(employee["id"])
    ess_headers = await _provision_ess(client, auth, employee["id"], marker)

    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        employee_row = await db.get(Employee, employee_id)
        assert admin is not None and employee_row is not None
        proof = EmployeeDocument(
            tenant_id=admin.tenant_id,
            created_by_id=admin.id,
            employee_id=employee_id,
            document_type="tax_proof",
            document_id=uuid4(),
            status="verified",
        )
        db.add(proof)
        await db.commit()
        proof_id = str(proof.id)

    empty_list = await client.get(f"{BASE}/ess/tax-declarations", headers=ess_headers)
    assert empty_list.status_code == 200, empty_list.text
    assert empty_list.json()["total"] == 0

    draft = await client.put(
        f"{BASE}/ess/tax-declarations/2098-99",
        headers=ess_headers,
        json={
            "regime": "old",
            "declaration_json": {"section_80c": "200000", "hra_exemption": "10000"},
            "proof_document_ids": {},
        },
    )
    assert draft.status_code == 200, draft.text
    assert draft.json()["status"] == "draft"

    missing_proof = await client.post(
        f"{BASE}/ess/tax-declarations/2098-99/submit", headers=ess_headers
    )
    assert missing_proof.status_code in (400, 422), missing_proof.text

    invalid_fy = await client.put(
        f"{BASE}/ess/tax-declarations/2098-00",
        headers=ess_headers,
        json={"regime": "new", "declaration_json": {}},
    )
    assert invalid_fy.status_code in (400, 422), invalid_fy.text

    saved = await client.put(
        f"{BASE}/ess/tax-declarations/2098-99",
        headers=ess_headers,
        json={
            "regime": "old",
            "declaration_json": {"section_80c": "200000", "hra_exemption": "10000"},
            "proof_document_ids": {"form16": [proof_id]},
        },
    )
    assert saved.status_code == 200, saved.text
    declaration_id = saved.json()["id"]
    submitted = await client.post(
        f"{BASE}/ess/tax-declarations/2098-99/submit", headers=ess_headers
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"
    assert submitted.json()["submitted_by_id"] is not None

    pending = await client.get(f"{BASE}/tax-declarations/pending", headers=auth)
    assert pending.status_code == 200, pending.text
    assert any(item["id"] == declaration_id for item in pending.json()["items"])

    rejected = await client.post(
        f"{BASE}/tax-declarations/{declaration_id}/reject",
        headers=auth,
        json={"reason": "HRA proof is incomplete", "proof_status": {"hra": "missing"}},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["rejection_reason"] == "HRA proof is incomplete"

    resaved = await client.put(
        f"{BASE}/ess/tax-declarations/2098-99",
        headers=ess_headers,
        json={
            "regime": "old",
            "declaration_json": {"section_80c": "200000", "hra_exemption": "10000"},
            "proof_document_ids": {"form16": [proof_id]},
        },
    )
    assert resaved.status_code == 200, resaved.text
    assert resaved.json()["status"] == "draft"
    resubmitted = await client.post(
        f"{BASE}/ess/tax-declarations/2098-99/submit", headers=ess_headers
    )
    assert resubmitted.status_code == 200, resubmitted.text

    verified = await client.post(
        f"{BASE}/tax-declarations/{declaration_id}/verify",
        headers=auth,
        json={
            "verified_declaration_json": {
                "section_80c": "150000",
                "hra_exemption": "20000",
            },
            "proof_status": {"form16": "accepted"},
        },
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"
    assert verified.json()["verification_json"]["approved_declaration_json"] == {
        "section_80c": "150000",
        "hra_exemption": "20000",
    }

    async with AsyncSessionLocal() as db:
        employee_row = await db.get(Employee, employee_id)
        assert employee_row is not None
        assert employee_row.tax_regime == "old"
        declaration = await db.get(TaxDeclaration, UUID(declaration_id))
        assert declaration is not None
        effective = payroll_declaration(declaration)
        assert effective["regime"] == "old"
        assert effective["section_80c"] == "150000"
        assert effective["hra_exemption"] == "20000"

    immutable = await client.put(
        f"{BASE}/ess/tax-declarations/2098-99",
        headers=ess_headers,
        json={"regime": "new", "declaration_json": {}},
    )
    assert immutable.status_code == 409, immutable.text
    bypass = await client.post(
        f"{BASE}/tax-declarations",
        headers=auth,
        json={"employee_id": employee["id"], "financial_year": "2098-99"},
    )
    assert bypass.status_code in (404, 405), bypass.text


@pytest.mark.asyncio
async def test_attendance_csv_async_batch_and_essl_retry(client, auth, monkeypatch):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(client, auth, f"CSV{marker}")
    work_date = "2098-12-02"
    csv_text = (
        "employee_code,work_date,punch_time,punch_type,external_id,device_id\n"
        f"{employee['employee_code']},{work_date},09:00:00,in,CSV-{marker},DEV-1\n"
        f"UNKNOWN-{marker},{work_date},09:05:00,in,CSV-U-{marker},DEV-2\n"
    )
    queued = await client.post(
        f"{BASE}/attendance/import/csv",
        headers=auth,
        json={"csv_text": csv_text, "source": "csv", "async_processing": True},
    )
    assert queued.status_code == 200, queued.text
    assert queued.json()["status"] == "queued"
    csv_batch_id = queued.json()["batch_id"]

    async with AsyncSessionLocal() as db:
        result = await attendance_service.process_due_import_batches(db, limit=50)
        await db.commit()
    assert result["processed"] >= 1
    detail = await client.get(
        f"{BASE}/attendance/import/batches/{csv_batch_id}", headers=auth
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "completed", body
    assert body["rows_received"] == 2
    assert body["punches_created"] == 1
    assert body["rows_failed"] == 1
    assert body["summaries_reconciled"] >= 1
    assert body["errors"]["items"][0]["error"] == "employee_not_found"

    batches = await client.get(f"{BASE}/attendance/import/batches", headers=auth)
    assert batches.status_code == 200, batches.text
    assert any(item["id"] == csv_batch_id for item in batches.json()["items"])

    async def _settings(db, *, tenant_id=None):
        return {
            "hr.essl.app_key": "test-app-key",
            "hr.essl.device_base_url": "https://essl.example.test",
        }

    monkeypatch.setattr(attendance_service.settings_service, "resolve_all", _settings)
    calls = {"count": 0}

    async def _flaky_fetch(base_url, app_key, start_date, end_date, timeout_seconds):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("device timeout")
        return [
            {
                "EmpCode": employee["employee_code"],
                "PunchTime": "2098-12-03T09:00:00+00:00",
                "PunchType": "in",
                "PunchID": f"ESSL-{marker}",
                "DeviceID": "ESSL-1",
            }
        ]

    monkeypatch.setattr(attendance_service, "_fetch_essl_rows", _flaky_fetch)
    imported = await client.post(
        f"{BASE}/attendance/import/essl",
        headers=auth,
        json={
            "start_date": "2098-12-03",
            "end_date": "2098-12-03",
            "device_base_url": "https://essl.example.test",
            "app_key": "test-app-key",
            "retries": 1,
            "retry_backoff_seconds": 0,
            "reconcile": False,
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["status"] == "completed"
    assert imported.json()["attempts"] == 2
    assert imported.json()["rows_received"] == 1
    assert imported.json()["punches_created"] == 1

    async def _always_fail(base_url, app_key, start_date, end_date, timeout_seconds):
        raise RuntimeError("ESSL unavailable")

    monkeypatch.setattr(attendance_service, "_fetch_essl_rows", _always_fail)
    queued_failed = await client.post(
        f"{BASE}/attendance/import/essl",
        headers=auth,
        json={
            "start_date": "2098-12-04",
            "end_date": "2098-12-04",
            "device_base_url": "https://essl.example.test",
            "app_key": "test-app-key",
            "retries": 0,
            "reconcile": False,
            "async_processing": True,
        },
    )
    assert queued_failed.status_code == 200, queued_failed.text
    failed_batch_id = queued_failed.json()["batch_id"]
    async with AsyncSessionLocal() as db:
        await attendance_service.process_due_import_batches(db, limit=50)
        await db.commit()
    failed = await client.get(
        f"{BASE}/attendance/import/batches/{failed_batch_id}", headers=auth
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "failed"
    assert "ESSL unavailable" in failed.json()["last_error"]

    async def _now_available(base_url, app_key, start_date, end_date, timeout_seconds):
        return [
            {
                "EmpCode": employee["employee_code"],
                "PunchTime": "2098-12-04T09:10:00+00:00",
                "PunchType": "in",
                "PunchID": f"ESSL-RETRY-{marker}",
                "DeviceID": "ESSL-1",
            }
        ]

    monkeypatch.setattr(attendance_service, "_fetch_essl_rows", _now_available)
    retried = await client.post(
        f"{BASE}/attendance/import/batches/{failed_batch_id}/retry", headers=auth
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "completed"
    assert retried.json()["punches_created"] == 1
    assert retried.json()["errors"] == {}


@pytest.mark.asyncio
async def test_offer_esign_request_callback_send_guard_and_accept(client, auth):
    marker = uuid4().hex[:8].upper()
    requisition = await client.post(
        f"{BASE}/requisitions",
        headers=auth,
        json={
            "role_title": f"ESign Engineer {marker}",
            "headcount": 1,
            "location": "Remote",
            "job_type": "full_time",
            "budget_min": "50000.00",
            "budget_max": "100000.00",
        },
    )
    assert requisition.status_code == 201, requisition.text
    req_id = requisition.json()["id"]
    assert (
        await client.post(f"{BASE}/requisitions/{req_id}/submit", headers=auth)
    ).status_code == 200
    assert (
        await client.post(
            f"{BASE}/requisitions/{req_id}/decision",
            headers=auth,
            params={"approve": "true"},
            json={},
        )
    ).status_code == 200

    candidate = await client.post(
        f"{BASE}/candidates",
        headers=auth,
        json={
            "first_name": "ESign",
            "last_name": "Candidate",
            "email": f"esign-{marker.lower()}@example.com",
            "phone": f"96{marker}",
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

    application = await client.post(
        f"{BASE}/applications",
        headers=auth,
        json={
            "candidate_id": candidate_id,
            "requisition_id": req_id,
            "source": "test",
            "status": "interview",
        },
    )
    assert application.status_code == 201, application.text
    app_id = application.json()["id"]

    offer = await client.post(
        f"{BASE}/applications/{app_id}/offers",
        headers=auth,
        json={
            "salary_json": {"gross_monthly": "75000.00"},
            "effective_date": "2098-08-01",
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        },
    )
    assert offer.status_code == 201, offer.text
    offer_id = offer.json()["id"]
    assert (await client.post(f"{BASE}/offers/{offer_id}/submit", headers=auth)).status_code == 200
    assert (
        await client.post(
            f"{BASE}/offers/{offer_id}/decision",
            headers=auth,
            params={"approve": "true"},
            json={},
        )
    ).status_code == 200

    requested = await client.post(
        f"{BASE}/offers/{offer_id}/esign/request",
        headers=auth,
        json={
            "provider": "docusign",
            "sign_url": "https://sign.example.test/offer",
            "notify_candidate": True,
        },
    )
    assert requested.status_code == 200, requested.text
    requested_body = requested.json()
    assert requested_body["esign_status"] == "requested"
    assert requested_body["esign_provider"] == "docusign"
    reference = requested_body["esignature_reference"]
    assert reference
    blocked_send = await client.post(f"{BASE}/offers/{offer_id}/send", headers=auth)
    assert blocked_send.status_code == 409, blocked_send.text

    unknown = await client.post(
        f"{BASE}/recruitment/esign/callback",
        json={"reference": "UNKNOWN-REF", "event": "signed"},
    )
    assert unknown.status_code in (400, 404, 422), unknown.text

    signed = await client.post(
        f"{BASE}/recruitment/esign/callback",
        json={"reference": reference, "event": "signed", "signer_name": "ESign Candidate"},
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["esign_status"] == "signed"
    duplicate = await client.post(
        f"{BASE}/recruitment/esign/callback",
        json={"reference": reference, "event": "signed"},
    )
    assert duplicate.status_code == 200, duplicate.text

    sent = await client.post(f"{BASE}/offers/{offer_id}/send", headers=auth)
    assert sent.status_code == 200, sent.text
    accepted = await client.post(
        f"{BASE}/offers/{offer_id}/accept",
        headers=auth,
        json={"employee_code": f"ES-{marker}", "date_of_joining": "2098-08-01"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["employee_code"] == f"ES-{marker}"


@pytest.mark.asyncio
async def test_positions_assignment_cycle_guards_and_org_chart(client, auth):
    marker = uuid4().hex[:8].upper()
    parent_dept = await client.post(
        f"{BASE}/departments",
        headers=auth,
        json={"name": f"Platform {marker}", "code": f"PLAT-{marker}"},
    )
    assert parent_dept.status_code == 201, parent_dept.text
    child_dept = await client.post(
        f"{BASE}/departments",
        headers=auth,
        json={
            "name": f"Payments {marker}",
            "code": f"PAY-{marker}",
            "parent_department_id": parent_dept.json()["id"],
        },
    )
    assert child_dept.status_code == 201, child_dept.text
    assert child_dept.json()["parent_department_id"] == parent_dept.json()["id"]

    parent_position = await client.post(
        f"{BASE}/positions",
        headers=auth,
        json={
            "code": f"DIR-{marker}",
            "title": "Engineering Director",
            "department_id": parent_dept.json()["id"],
            "grade": "M3",
            "min_salary": "100000.00",
            "max_salary": "200000.00",
        },
    )
    assert parent_position.status_code == 201, parent_position.text
    parent_position_id = parent_position.json()["id"]
    duplicate = await client.post(
        f"{BASE}/positions",
        headers=auth,
        json={"code": f"DIR-{marker}", "title": "Duplicate"},
    )
    assert duplicate.status_code == 409, duplicate.text
    child_position = await client.post(
        f"{BASE}/positions",
        headers=auth,
        json={
            "code": f"ENG-{marker}",
            "title": "Senior Engineer",
            "department_id": child_dept.json()["id"],
            "reports_to_position_id": parent_position_id,
            "grade": "L4",
        },
    )
    assert child_position.status_code == 201, child_position.text
    cycle = await client.patch(
        f"{BASE}/positions/{parent_position_id}",
        headers=auth,
        json={"reports_to_position_id": child_position.json()["id"]},
    )
    assert cycle.status_code in (400, 422), cycle.text

    first = await _create_employee(client, auth, f"POSA{marker}")
    second = await _create_employee(client, auth, f"POSB{marker}")
    assigned = await client.post(
        f"{BASE}/employees/{first['id']}/assignment",
        headers=auth,
        json={
            "effective_date": "2098-04-01",
            "position_code": f"ENG-{marker}",
            "reason": "Initial placement",
        },
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["employee"]["department_id"] == child_dept.json()["id"]
    assert assigned.json()["employee"]["designation"] == "Senior Engineer"
    assert assigned.json()["employee"]["position_code"] == f"ENG-{marker}"
    assert assigned.json()["movement"]["movement_type"] in ("transfer", "position_change")

    manager_one = await client.post(
        f"{BASE}/employees/{first['id']}/assignment",
        headers=auth,
        json={
            "effective_date": "2098-04-02",
            "reporting_manager_id": second["id"],
            "reason": "Manager assignment",
        },
    )
    assert manager_one.status_code == 200, manager_one.text
    assert manager_one.json()["movement"]["movement_type"] == "manager_change"
    manager_cycle = await client.post(
        f"{BASE}/employees/{second['id']}/assignment",
        headers=auth,
        json={
            "effective_date": "2098-04-03",
            "reporting_manager_id": first["id"],
            "reason": "Would create cycle",
        },
    )
    assert manager_cycle.status_code in (400, 422), manager_cycle.text

    chart = await client.get(f"{BASE}/org-chart", headers=auth)
    assert chart.status_code == 200, chart.text
    chart_body = chart.json()
    assert any(item["id"] == child_dept.json()["id"] for item in chart_body["departments"])
    assert any(item["code"] == f"ENG-{marker}" for item in chart_body["positions"])
    assert any(
        line["id"] == first["id"] and line["reporting_manager_id"] == second["id"]
        for line in chart_body["reporting_lines"]
    )
    assert any(item["id"] == second["id"] for item in chart_body["unassigned_employees"])
    assert any(
        node["id"] == child_dept.json()["id"]
        for root in chart_body["department_tree"]
        for node in root.get("children", [])
    )

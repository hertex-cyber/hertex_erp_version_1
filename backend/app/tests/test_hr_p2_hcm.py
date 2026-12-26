from datetime import date
from uuid import uuid4

import pytest

BASE = "/api/v1/hr"


async def _create_employee(client, auth, marker: str, **extra):
    payload = {
        "employee_code": f"P2-{marker}",
        "first_name": "P2",
        "last_name": "Employee",
        "email": f"p2-{marker.lower()}@example.com",
        "salary": "60000.00",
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
            "email": f"p2-ess-{marker.lower()}@example.com",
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
async def test_performance_goals_benefits_loans_and_learning_workflows(client, auth):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(client, auth, f"A{marker}")
    reviewer = await _create_employee(client, auth, f"B{marker}")
    ess_headers = await _provision_ess(client, auth, employee["id"], marker)

    cycle = await client.post(
        f"{BASE}/review-cycles",
        headers=auth,
        json={
            "name": f"Annual {marker}",
            "cycle_type": "annual",
            "description": "P2 cycle",
            "start_date": "2098-01-01",
            "end_date": "2098-12-31",
        },
    )
    assert cycle.status_code in (200, 201), cycle.text
    cycle_id = cycle.json()["id"]
    activated = await client.post(
        f"{BASE}/review-cycles/{cycle_id}/decision",
        headers=auth,
        json={"action": "activate", "notes": "Cycle launched"},
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"

    launch = await client.post(
        f"{BASE}/review-cycles/{cycle_id}/launch",
        headers=auth,
        json={"employee_ids": [employee["id"]], "reviewer_id": reviewer["id"]},
    )
    assert launch.status_code == 200, launch.text
    assert launch.json()["created"] == 1
    review_id = launch.json()["items"][0]
    rel_launch = await client.post(
        f"{BASE}/review-cycles/{cycle_id}/launch",
        headers=auth,
        json={"employee_ids": [employee["id"]], "reviewer_id": reviewer["id"]},
    )
    assert rel_launch.status_code == 200, rel_launch.text
    assert rel_launch.json()["created"] == 0

    self_review = await client.post(
        f"{BASE}/performance-reviews/{review_id}/self-review",
        headers=auth,
        json={"self_comments": "Delivered all goals", "overall_rating": "4.00"},
    )
    assert self_review.status_code == 200, self_review.text
    assert self_review.json()["status"] == "self_submitted"
    manager_review = await client.post(
        f"{BASE}/performance-reviews/{review_id}/manager-review",
        headers=auth,
        json={"manager_comments": "Strong year", "overall_rating": "4.50"},
    )
    assert manager_review.status_code == 200, manager_review.text
    assert manager_review.json()["status"] == "manager_submitted"
    completed = await client.post(
        f"{BASE}/performance-reviews/{review_id}/complete", headers=auth
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"

    goal = await client.post(
        f"{BASE}/goals",
        headers=auth,
        json={
            "employee_id": employee["id"],
            "review_cycle_id": cycle_id,
            "title": f"Ship HCM {marker}",
            "goal_type": "okr",
            "weight": "40.00",
            "due_date": "2098-06-30",
        },
    )
    assert goal.status_code == 200, goal.text
    goal_id = goal.json()["id"]
    updated_goal = await client.patch(
        f"{BASE}/goals/{goal_id}",
        headers=auth,
        json={"weight": "50.00", "category": "Delivery"},
    )
    assert updated_goal.status_code == 200, updated_goal.text
    progress = await client.post(
        f"{BASE}/goals/{goal_id}/progress",
        headers=auth,
        json={"progress": 100, "note": "Done"},
    )
    assert progress.status_code == 200, progress.text
    assert progress.json()["status"] == "completed"

    feedback = await client.post(
        f"{BASE}/feedback",
        headers=auth,
        json={
            "subject_employee_id": employee["id"],
            "reviewer_employee_id": reviewer["id"],
            "review_cycle_id": cycle_id,
            "relationship": "peer",
        },
    )
    assert feedback.status_code == 200, feedback.text
    feedback_id = feedback.json()["id"]
    submitted_feedback = await client.post(
        f"{BASE}/feedback/{feedback_id}/submit",
        headers=auth,
        json={"rating": "4.00", "comments": "Great collaborator"},
    )
    assert submitted_feedback.status_code == 200, submitted_feedback.text
    acknowledged = await client.post(
        f"{BASE}/feedback/{feedback_id}/acknowledge", headers=auth
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["status"] == "acknowledged"

    plan = await client.post(
        f"{BASE}/benefit-plans",
        headers=auth,
        json={
            "code": f"MED-{marker}",
            "name": "Employee Medical",
            "plan_type": "health_insurance",
            "coverage_amount": "500000.00",
            "employer_contribution": "1500.00",
            "employee_contribution": "500.00",
            "status": "active",
            "effective_from": "2098-01-01",
            "effective_to": "2098-12-31",
        },
    )
    assert plan.status_code in (200, 201), plan.text
    plan_id = plan.json()["id"]
    enrollment = await client.post(
        f"{BASE}/benefit-enrollments",
        headers=auth,
        json={
            "plan_id": plan_id,
            "employee_id": employee["id"],
            "coverage_start": "2098-01-01",
            "dependents_json": {"spouse": True},
        },
    )
    assert enrollment.status_code == 200, enrollment.text
    assert enrollment.json()["status"] == "pending"
    enrollment_id = enrollment.json()["id"]
    approved_enrollment = await client.post(
        f"{BASE}/benefit-enrollments/{enrollment_id}/decision",
        headers=auth,
        json={"action": "approve", "notes": "Approved"},
    )
    assert approved_enrollment.status_code == 200, approved_enrollment.text
    assert approved_enrollment.json()["status"] == "active"
    ess_benefits = await client.get(f"{BASE}/ess/benefits", headers=ess_headers)
    assert ess_benefits.status_code == 200, ess_benefits.text
    assert any(item["id"] == enrollment_id for item in ess_benefits.json()["items"])
    terminated_enrollment = await client.post(
        f"{BASE}/benefit-enrollments/{enrollment_id}/decision",
        headers=auth,
        json={"action": "terminate", "notes": "Coverage ended"},
    )
    assert terminated_enrollment.status_code == 200, terminated_enrollment.text
    assert terminated_enrollment.json()["status"] == "terminated"

    claim = await client.post(
        f"{BASE}/reimbursement-claims",
        headers=auth,
        json={
            "employee_id": employee["id"],
            "claim_type": "travel",
            "amount": "1500.50",
            "expense_date": "2098-02-10",
            "description": "Client visit",
            "submit": True,
        },
    )
    assert claim.status_code == 200, claim.text
    claim_id = claim.json()["id"]
    assert claim.json()["status"] == "submitted"
    approved_claim = await client.post(
        f"{BASE}/reimbursement-claims/{claim_id}/decision",
        headers=auth,
        json={"action": "approve"},
    )
    assert approved_claim.status_code == 200, approved_claim.text
    assert approved_claim.json()["status"] == "approved"
    paid_claim = await client.post(
        f"{BASE}/reimbursement-claims/{claim_id}/pay",
        headers=auth,
        json={"payment_reference": f"PAY-{marker}"},
    )
    assert paid_claim.status_code == 200, paid_claim.text
    assert paid_claim.json()["status"] == "paid"

    ess_claim = await client.post(
        f"{BASE}/ess/reimbursements",
        headers=ess_headers,
        json={
            "claim_type": "food",
            "amount": "250.00",
            "expense_date": date.today().isoformat(),
            "description": "Team lunch",
        },
    )
    assert ess_claim.status_code == 201, ess_claim.text
    assert ess_claim.json()["status"] == "submitted"
    ess_claims = await client.get(f"{BASE}/ess/reimbursements", headers=ess_headers)
    assert ess_claims.status_code == 200, ess_claims.text
    assert any(item["id"] == ess_claim.json()["id"] for item in ess_claims.json()["items"])

    loan = await client.post(
        f"{BASE}/employee-loans",
        headers=auth,
        json={
            "employee_id": employee["id"],
            "loan_type": "advance",
            "principal": "12000.00",
            "installment_count": 3,
            "purpose": "Relocation",
        },
    )
    assert loan.status_code == 201, loan.text
    loan_id = loan.json()["id"]
    assert loan.json()["status"] == "requested"
    approved_loan = await client.post(
        f"{BASE}/employee-loans/{loan_id}/decision",
        headers=auth,
        json={"action": "approve"},
    )
    assert approved_loan.status_code == 200, approved_loan.text
    disbursed_loan = await client.post(
        f"{BASE}/employee-loans/{loan_id}/decision",
        headers=auth,
        json={"action": "disburse"},
    )
    assert disbursed_loan.status_code == 200, disbursed_loan.text
    assert disbursed_loan.json()["status"] == "active"
    repayment = await client.post(
        f"{BASE}/employee-loans/{loan_id}/repayment",
        headers=auth,
        json={"amount": "4000.00", "payment_reference": f"REPAY-{marker}"},
    )
    assert repayment.status_code == 200, repayment.text
    assert repayment.json()["status"] == "active"
    final_repayment = await client.post(
        f"{BASE}/employee-loans/{loan_id}/repayment",
        headers=auth,
        json={"amount": "8000.00"},
    )
    assert final_repayment.status_code == 200, final_repayment.text
    assert final_repayment.json()["status"] == "closed"

    course = await client.post(
        f"{BASE}/courses",
        headers=auth,
        json={
            "code": f"POSH-{marker}",
            "title": "POSH Awareness",
            "course_type": "self_paced",
            "category": "compliance",
            "duration_hours": "1.50",
            "mandatory": True,
            "validity_months": 12,
            "content_url": "https://training.example.com/posh",
            "status": "published",
        },
    )
    assert course.status_code in (200, 201), course.text
    course_id = course.json()["id"]
    assignment = await client.post(
        f"{BASE}/course-assignments",
        headers=auth,
        json={
            "course_id": course_id,
            "employee_ids": [employee["id"]],
            "due_date": "2098-12-31",
        },
    )
    assert assignment.status_code == 201, assignment.text
    assert assignment.json()["created"] == 1
    assignment_id = assignment.json()["items"][0]["id"]
    course_progress = await client.post(
        f"{BASE}/course-assignments/{assignment_id}/progress",
        headers=auth,
        json={
            "progress": 100,
            "score": "95.00",
            "certificate_reference": f"CERT-{marker}",
            "certified_until": "2099-12-31",
            "complete": True,
        },
    )
    assert course_progress.status_code == 200, course_progress.text
    assert course_progress.json()["status"] == "completed"
    compliance = await client.get(f"{BASE}/learning/compliance-summary", headers=auth)
    assert compliance.status_code == 200, compliance.text
    summary_item = next(
        (item for item in compliance.json()["items"] if item["course_id"] == course_id),
        None,
    )
    assert summary_item is not None
    assert summary_item["completion_rate"] == 100.0
    ess_learning = await client.get(f"{BASE}/ess/learning", headers=ess_headers)
    assert ess_learning.status_code == 200, ess_learning.text
    assert any(item["id"] == assignment_id for item in ess_learning.json()["items"])
    ess_goals = await client.get(f"{BASE}/ess/goals", headers=ess_headers)
    assert ess_goals.status_code == 200, ess_goals.text
    assert any(item["id"] == goal_id for item in ess_goals.json()["items"])


@pytest.mark.asyncio
async def test_employee_relations_workforce_benchmark_and_analytics(client, auth):
    marker = uuid4().hex[:8].upper()
    employee = await _create_employee(
        client,
        auth,
        f"C{marker}",
        grade="L4",
        work_location="Mumbai",
        salary="60000.00",
    )

    case = await client.post(
        f"{BASE}/employee-cases",
        headers=auth,
        json={
            "case_type": "posh",
            "title": f"POSH case {marker}",
            "description": "Confidential complaint",
            "complainant_employee_id": employee["id"],
            "confidentiality": "restricted",
            "priority": "high",
            "due_date": "2098-05-01",
        },
    )
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]
    assert case.json()["status"] == "open"
    action = await client.post(
        f"{BASE}/employee-cases/{case_id}/actions",
        headers=auth,
        json={"action_type": "interview", "notes": "Initial statement recorded"},
    )
    assert action.status_code == 201, action.text
    investigating = await client.get(f"{BASE}/employee-cases/{case_id}", headers=auth)
    assert investigating.status_code == 200, investigating.text
    assert investigating.json()["status"] == "investigating"
    assigned = await client.post(
        f"{BASE}/employee-cases/{case_id}/assign",
        headers=auth,
        json={"priority": "critical"},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["priority"] == "critical"
    closed_case = await client.post(
        f"{BASE}/employee-cases/{case_id}/close",
        headers=auth,
        json={
            "status": "closed",
            "findings": "Policy breach confirmed",
            "resolution": "Corrective action taken",
        },
    )
    assert closed_case.status_code == 200, closed_case.text
    assert closed_case.json()["status"] == "closed"
    action_after_close = await client.post(
        f"{BASE}/employee-cases/{case_id}/actions",
        headers=auth,
        json={"action_type": "note", "notes": "Late entry"},
    )
    assert action_after_close.status_code == 409, action_after_close.text

    headcount = await client.post(
        f"{BASE}/headcount-plans",
        headers=auth,
        json={
            "title": f"FY98 Hiring {marker}",
            "position_code": f"ENG-{marker}",
            "financial_year": "2098-99",
            "planned_headcount": 5,
            "current_headcount": 3,
            "budget_amount": "5000000.00",
        },
    )
    assert headcount.status_code == 201, headcount.text
    headcount_id = headcount.json()["id"]
    updated_headcount = await client.patch(
        f"{BASE}/headcount-plans/{headcount_id}",
        headers=auth,
        json={"planned_headcount": 6, "current_headcount": 4},
    )
    assert updated_headcount.status_code == 200, updated_headcount.text
    approved_headcount = await client.post(
        f"{BASE}/headcount-plans/{headcount_id}/decision",
        headers=auth,
        json={"action": "approve"},
    )
    assert approved_headcount.status_code == 200, approved_headcount.text
    active_headcount = await client.post(
        f"{BASE}/headcount-plans/{headcount_id}/decision",
        headers=auth,
        json={"action": "activate"},
    )
    assert active_headcount.status_code == 200, active_headcount.text
    assert active_headcount.json()["status"] == "active"
    locked_headcount = await client.patch(
        f"{BASE}/headcount-plans/{headcount_id}",
        headers=auth,
        json={"planned_headcount": 10},
    )
    assert locked_headcount.status_code == 409, locked_headcount.text
    closed_headcount = await client.post(
        f"{BASE}/headcount-plans/{headcount_id}/decision",
        headers=auth,
        json={"action": "close"},
    )
    assert closed_headcount.status_code == 200, closed_headcount.text
    assert closed_headcount.json()["status"] == "closed"

    succession = await client.post(
        f"{BASE}/succession-plans",
        headers=auth,
        json={
            "position_code": f"LEAD-{marker}",
            "incumbent_employee_id": employee["id"],
            "criticality": "high",
            "notes": "Critical engineering role",
        },
    )
    assert succession.status_code == 201, succession.text
    succession_id = succession.json()["id"]
    active_succession = await client.post(
        f"{BASE}/succession-plans/{succession_id}/decision",
        headers=auth,
        json={"action": "activate"},
    )
    assert active_succession.status_code == 200, active_succession.text
    assert active_succession.json()["status"] == "active"
    candidate = await client.post(
        f"{BASE}/succession-plans/{succession_id}/candidates",
        headers=auth,
        json={
            "employee_id": employee["id"],
            "readiness": "ready_now",
            "rating": "4.50",
            "development_notes": "Ready for next role",
        },
    )
    assert candidate.status_code == 201, candidate.text
    candidate_id = candidate.json()["id"]
    duplicate_candidate = await client.post(
        f"{BASE}/succession-plans/{succession_id}/candidates",
        headers=auth,
        json={"employee_id": employee["id"]},
    )
    assert duplicate_candidate.status_code == 409, duplicate_candidate.text
    updated_candidate = await client.patch(
        f"{BASE}/succession-candidates/{candidate_id}",
        headers=auth,
        json={"readiness": "1_year", "rating": "4.00"},
    )
    assert updated_candidate.status_code == 200, updated_candidate.text
    assert updated_candidate.json()["readiness"] == "1_year"
    closed_succession = await client.post(
        f"{BASE}/succession-plans/{succession_id}/decision",
        headers=auth,
        json={"action": "close"},
    )
    assert closed_succession.status_code == 200, closed_succession.text
    candidate_after_close = await client.post(
        f"{BASE}/succession-plans/{succession_id}/candidates",
        headers=auth,
        json={"employee_id": employee["id"]},
    )
    assert candidate_after_close.status_code == 409, candidate_after_close.text

    benchmark = await client.post(
        f"{BASE}/compensation-benchmarks",
        headers=auth,
        json={
            "job_family": f"Engineering-{marker}",
            "grade": "L4",
            "location": "Mumbai",
            "source": f"Survey-{marker}",
            "currency": "INR",
            "p25": "50000.00",
            "p50": "70000.00",
            "p75": "90000.00",
            "p90": "110000.00",
            "effective_date": date.today().isoformat(),
            "status": "active",
        },
    )
    assert benchmark.status_code in (200, 201), benchmark.text
    benchmark_id = benchmark.json()["id"]
    analysis = await client.get(
        f"{BASE}/compensation/benchmarks/analysis",
        headers=auth,
        params={"employee_id": employee["id"]},
    )
    assert analysis.status_code == 200, analysis.text
    analysis_data = analysis.json()
    assert analysis_data["benchmark"]["id"] == benchmark_id
    assert analysis_data["assessment"] == "in_range"
    assert analysis_data["compa_ratio"] == round(60000 / 70000, 4)
    assert analysis_data["range_position"] == 0.25

    summary = await client.get(f"{BASE}/analytics/summary", headers=auth)
    assert summary.status_code == 200, summary.text
    summary_data = summary.json()
    for key in ("workforce", "performance", "benefits", "learning", "employee_relations", "workforce_planning"):
        assert key in summary_data
    assert summary_data["workforce"]["active_employees"] >= 1
    assert summary_data["employee_relations"]["cases_by_status"].get("closed", 0) >= 1
    assert summary_data["workforce_planning"]["active_benchmarks"] >= 1

    for dataset in ("employees", "performance", "learning", "benefits", "cases", "compensation"):
        exported = await client.get(
            f"{BASE}/analytics/export",
            headers=auth,
            params={"dataset": dataset},
        )
        assert exported.status_code == 200, exported.text
        assert exported.headers["content-type"].startswith("text/csv")
        assert exported.text.splitlines()[0]
    employee_export = await client.get(
        f"{BASE}/analytics/export",
        headers=auth,
        params={"dataset": "employees"},
    )
    assert employee["employee_code"] in employee_export.text
    invalid_export = await client.get(
        f"{BASE}/analytics/export",
        headers=auth,
        params={"dataset": "invalid"},
    )
    assert invalid_export.status_code == 422, invalid_export.text

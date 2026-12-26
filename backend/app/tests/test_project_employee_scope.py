from datetime import date, timedelta
from uuid import uuid4

import pytest

HR = "/api/v1/hr"
PM = "/api/v1/projects"


async def _create_employee(client, auth, marker):
    response = await client.post(
        f"{HR}/employees",
        headers=auth,
        json={
            "employee_code": f"SCOPE-{marker}",
            "first_name": "Scope",
            "last_name": marker,
            "email": f"scope-{marker.lower()}@example.com",
            "salary": "40000.00",
            "status": "active",
            "pf_eligible": False,
            "esi_eligible": False,
            "pt_state": "NA",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_project(client, auth, marker):
    response = await client.post(
        PM,
        headers=auth,
        json={
            "name": f"Scoped Project {marker}",
            "code": f"SCOPE-{marker}",
            "start_date": "2020-01-01",
            "end_date": "2099-12-31",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_task(client, auth, project_id, employee_id, marker):
    response = await client.post(
        f"{PM}/work-items",
        headers=auth,
        json={
            "project_id": project_id,
            "title": f"Scoped Task {marker}",
            "employee_id": employee_id,
            "status": "backlog",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _provision_employee(client, auth, employee):
    response = await client.post(
        f"{HR}/employees/{employee['id']}/provision-user",
        headers=auth,
        json={"email": employee["email"]},
    )
    assert response.status_code == 200, response.text
    provisioned = response.json()
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": provisioned["email"], "password": provisioned["temporary_password"]},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_team_member_projects_tasks_and_timeline_are_employee_scoped(client, auth):
    marker = uuid4().hex[:6].upper()
    employee_a = await _create_employee(client, auth, f"A{marker}")
    employee_b = await _create_employee(client, auth, f"B{marker}")
    project_a = await _create_project(client, auth, f"A{marker}")
    project_b = await _create_project(client, auth, f"B{marker}")
    task_a = await _create_task(client, auth, project_a["id"], employee_a["id"], f"A{marker}")
    task_b = await _create_task(client, auth, project_b["id"], employee_b["id"], f"B{marker}")

    today = date.today()
    entry_a = await client.post(
        f"{PM}/time-entries",
        headers=auth,
        json={
            "work_item_id": task_a["id"],
            "employee_id": employee_a["id"],
            "entry_date": today.isoformat(),
            "hours": "2.5",
            "description": "Employee A work",
        },
    )
    assert entry_a.status_code == 201, entry_a.text
    entry_b = await client.post(
        f"{PM}/time-entries",
        headers=auth,
        json={
            "work_item_id": task_b["id"],
            "employee_id": employee_b["id"],
            "entry_date": today.isoformat(),
            "hours": "3.0",
            "description": "Employee B work",
        },
    )
    assert entry_b.status_code == 201, entry_b.text

    for employee in (employee_a, employee_b):
        timesheet = await client.post(
            f"{PM}/timesheets",
            headers=auth,
            json={
                "employee_id": employee["id"],
                "week_start": (today - timedelta(days=today.weekday())).isoformat(),
            },
        )
        assert timesheet.status_code == 201, timesheet.text

    milestone_a = await client.post(
        f"{PM}/milestones",
        headers=auth,
        json={
            "project_id": project_a["id"],
            "name": f"Milestone A {marker}",
            "due_date": (today + timedelta(days=5)).isoformat(),
        },
    )
    assert milestone_a.status_code == 201, milestone_a.text
    milestone_b = await client.post(
        f"{PM}/milestones",
        headers=auth,
        json={
            "project_id": project_b["id"],
            "name": f"Milestone B {marker}",
            "due_date": (today + timedelta(days=6)).isoformat(),
        },
    )
    assert milestone_b.status_code == 201, milestone_b.text

    employee_headers = await _provision_employee(client, auth, employee_a)

    projects = await client.get(PM, headers=employee_headers, params={"size": 100})
    assert projects.status_code == 200, projects.text
    visible_project_ids = {item["id"] for item in projects.json()["items"]}
    assert project_a["id"] in visible_project_ids
    assert project_b["id"] not in visible_project_ids

    hidden_project = await client.get(f"{PM}/projects/{project_b['id']}", headers=employee_headers)
    assert hidden_project.status_code == 404

    work_items = await client.get(f"{PM}/work-items", headers=employee_headers, params={"size": 100})
    assert work_items.status_code == 200, work_items.text
    visible_task_ids = {item["id"] for item in work_items.json()["items"]}
    assert task_a["id"] in visible_task_ids
    assert task_b["id"] not in visible_task_ids

    tasks = await client.get(f"{PM}/tasks", headers=employee_headers, params={"size": 100})
    assert tasks.status_code == 200, tasks.text
    assert {item["id"] for item in tasks.json()["items"]} == {task_a["id"]}

    milestones = await client.get(f"{PM}/milestones", headers=employee_headers, params={"size": 100})
    assert milestones.status_code == 200, milestones.text
    visible_milestone_ids = {item["id"] for item in milestones.json()["items"]}
    assert milestone_a.json()["id"] in visible_milestone_ids
    assert milestone_b.json()["id"] not in visible_milestone_ids

    time_entries = await client.get(f"{PM}/time-entries", headers=employee_headers, params={"size": 100})
    assert time_entries.status_code == 200, time_entries.text
    visible_entry_ids = {item["id"] for item in time_entries.json()["items"]}
    assert entry_a.json()["id"] in visible_entry_ids
    assert entry_b.json()["id"] not in visible_entry_ids

    timesheets = await client.get(f"{PM}/timesheets", headers=employee_headers, params={"size": 100})
    assert timesheets.status_code == 200, timesheets.text
    assert timesheets.json()["total"] == 1
    assert timesheets.json()["items"][0]["employee_id"] == employee_a["id"]

    timeline = await client.get(f"{PM}/my-timeline", headers=employee_headers)
    assert timeline.status_code == 200, timeline.text
    body = timeline.json()
    assert body["employee"]["id"] == employee_a["id"]
    assert {item["id"] for item in body["projects"]} == {project_a["id"]}
    assert {item["id"] for item in body["tasks"]} == {task_a["id"]}
    assert {item["id"] for item in body["milestones"]} == {milestone_a.json()["id"]}
    assert {item["id"] for item in body["time_entries"]} == {entry_a.json()["id"]}
    assert body["summary"]["projects"] == 1
    assert body["summary"]["logged_hours"] == 2.5

    # Privileged workspace roles keep full project visibility.
    admin_projects = await client.get(PM, headers=auth, params={"size": 100})
    assert admin_projects.status_code == 200, admin_projects.text
    admin_ids = {item["id"] for item in admin_projects.json()["items"]}
    assert {project_a["id"], project_b["id"]}.issubset(admin_ids)

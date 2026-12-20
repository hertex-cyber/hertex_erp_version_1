from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import (
    Activity,
    Journey,
    JourneyEnrollment,
    JourneyStepExecution,
    OutboxEvent,
)
from app.modules.integrations.models import ChannelMessage


def _lead_payload(marker, **extra):
    payload = {
        "name": f"Journey Lead {marker[:6]}",
        "email": f"journey-{marker}-{uuid4().hex[:8]}@example.com",
        "phone": f"9197{uuid4().int % 10**8:08d}",
        "source": "manual",
        "utm_campaign": marker,
    }
    payload.update(extra)
    return payload


async def _create_journey(client, auth, marker, steps, **extra):
    payload = {
        "name": f"Journey {marker[:8]}",
        "trigger_event": "lead.created",
        "conditions": {"utm_campaign": marker},
        "steps": steps,
        "status": "active",
        **extra,
    }
    response = await client.post("/api/v1/crm/journeys", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_lead(client, auth, marker, **extra):
    response = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker, **extra)
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _capture_consent(client, auth, subject_id, channel, status="opted_in"):
    response = await client.post(
        "/api/v1/crm/consent",
        headers=auth,
        json={
            "subject_type": "lead",
            "subject_id": subject_id,
            "channel": channel,
            "purpose": "marketing",
            "status": status,
            "source": "test",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _process(client, auth):
    response = await client.post("/api/v1/crm/journeys/process", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


async def _enrollments(journey_id, lead_id=None):
    async with AsyncSessionLocal() as db:
        query = select(JourneyEnrollment).where(JourneyEnrollment.journey_id == UUID(journey_id))
        if lead_id:
            query = query.where(JourneyEnrollment.lead_id == UUID(lead_id))
        query = query.order_by(JourneyEnrollment.created_at.asc())
        return list((await db.scalars(query)).all())


async def _executions(enrollment_id):
    async with AsyncSessionLocal() as db:
        query = (
            select(JourneyStepExecution)
            .where(JourneyStepExecution.enrollment_id == UUID(str(enrollment_id)))
            .order_by(JourneyStepExecution.step_index.asc(), JourneyStepExecution.created_at.asc())
        )
        return list((await db.scalars(query)).all())


async def _set_enrollment_due_now(enrollment_id):
    async with AsyncSessionLocal() as db:
        enrollment = await db.get(JourneyEnrollment, UUID(str(enrollment_id)))
        enrollment.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        await db.commit()


async def _activities(marker):
    async with AsyncSessionLocal() as db:
        query = select(Activity).where(Activity.subject.like(f"%{marker}%"))
        return list((await db.scalars(query)).all())


async def _messages(lead_id):
    async with AsyncSessionLocal() as db:
        query = select(ChannelMessage).where(
            ChannelMessage.module == "crm", ChannelMessage.related_id == UUID(str(lead_id))
        )
        return list((await db.scalars(query)).all())


@pytest.mark.asyncio
async def test_invalid_steps_rejected_and_edit_while_enrolled_uses_snapshot(client, auth):
    marker = uuid4().hex[:10]
    bad = await client.post(
        "/api/v1/crm/journeys",
        headers=auth,
        json={
            "name": "Bad Journey",
            "trigger_event": "lead.created",
            "conditions": {"utm_campaign": marker},
            "steps": [{"action": "teleport"}],
            "status": "active",
        },
    )
    assert bad.status_code == 422, bad.text

    journey = await _create_journey(
        client,
        auth,
        marker,
        steps=[
            {"action": "wait", "seconds": 3600},
            {"action": "create_activity", "subject": f"Original task {marker}"},
        ],
    )
    assert journey["version"] == 1
    assert journey["published_version"] == 1
    validated = await client.post(
        f"/api/v1/crm/journeys/{journey['id']}/validate", headers=auth
    )
    assert validated.status_code == 200, validated.text
    assert validated.json() == {"valid": True, "errors": []}

    lead = await _create_lead(client, auth, marker)
    enrollments = await _enrollments(journey["id"], lead["id"])
    assert len(enrollments) == 1
    assert enrollments[0].journey_version == 1
    await _process(client, auth)
    enrollments = await _enrollments(journey["id"], lead["id"])
    assert enrollments[0].status == "waiting"
    assert enrollments[0].current_step == 1

    updated = await client.patch(
        f"/api/v1/crm/journeys/{journey['id']}",
        headers=auth,
        json={"steps": [{"action": "create_activity", "subject": f"Edited task {marker}"}]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    assert updated.json()["published_version"] == 2

    versions = await client.get(f"/api/v1/crm/journeys/{journey['id']}/versions", headers=auth)
    assert versions.status_code == 200, versions.text
    assert sorted(item["version"] for item in versions.json()) == [1, 2]

    await _set_enrollment_due_now(enrollments[0].id)
    await _process(client, auth)
    enrollments = await _enrollments(journey["id"], lead["id"])
    assert enrollments[0].status == "completed"
    subjects = {item.subject for item in await _activities(marker)}
    assert f"Original task {marker}" in subjects
    assert f"Edited task {marker}" not in subjects

    second_lead = await _create_lead(client, auth, marker)
    second_enrollments = await _enrollments(journey["id"], second_lead["id"])
    assert second_enrollments[0].journey_version == 2
    await _process(client, auth)
    assert f"Edited task {marker}" in {item.subject for item in await _activities(marker)}


@pytest.mark.asyncio
async def test_branch_exit_goal_and_reentry(client, auth):
    marker = uuid4().hex[:10]
    journey = await _create_journey(
        client,
        auth,
        marker,
        reentry=True,
        steps=[
            {
                "key": "split",
                "action": "branch",
                "conditions": {"min_value": 100},
                "on_true": "won_goal",
                "on_false": "too_small",
            },
            {"key": "won_goal", "action": "goal", "name": "qualified_goal"},
            {"key": "too_small", "action": "exit", "reason": "too_small"},
        ],
    )
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(Journey).where(Journey.id == UUID(journey["id"])).values(trigger_event="lead.qualified")
        )
        await db.commit()

    small = await _create_lead(client, auth, marker, estimated_value=50)
    big = await _create_lead(client, auth, marker, estimated_value=500)
    for lead in (small, big):
        response = await client.patch(
            f"/api/v1/crm/leads/{lead['id']}",
            headers=auth,
            json={"status": "qualified"},
        )
        assert response.status_code == 200, response.text
    await _process(client, auth)

    small_enrollments = await _enrollments(journey["id"], small["id"])
    big_enrollments = await _enrollments(journey["id"], big["id"])
    assert small_enrollments[0].status == "exited"
    assert small_enrollments[0].exit_reason == "too_small"
    assert big_enrollments[0].status == "completed"
    assert big_enrollments[0].exit_reason == "goal_met"

    reset = await client.patch(
        f"/api/v1/crm/leads/{big['id']}",
        headers=auth,
        json={"status": "nurturing"},
    )
    assert reset.status_code == 200, reset.text
    again = await client.patch(
        f"/api/v1/crm/leads/{big['id']}",
        headers=auth,
        json={"status": "qualified"},
    )
    assert again.status_code == 200, again.text
    big_enrollments = await _enrollments(journey["id"], big["id"])
    assert len(big_enrollments) == 2
    assert big_enrollments[1].status == "active"


@pytest.mark.asyncio
async def test_repeated_processing_does_not_duplicate_steps(client, auth):
    marker = uuid4().hex[:10]
    journey = await _create_journey(
        client,
        auth,
        marker,
        steps=[{"action": "create_activity", "subject": f"Once only {marker}"}],
    )
    lead = await _create_lead(client, auth, marker)
    await _process(client, auth)
    await _process(client, auth)
    await _process(client, auth)
    activities = [item for item in await _activities(marker) if item.subject == f"Once only {marker}"]
    assert len(activities) == 1
    enrollments = await _enrollments(journey["id"], lead["id"])
    assert len(enrollments) == 1
    assert enrollments[0].status == "completed"
    executions = await _executions(enrollments[0].id)
    assert len(executions) == 1
    assert executions[0].status == "completed"
    assert executions[0].attempt_count == 1
    history = await client.get(
        f"/api/v1/crm/journeys/executions?enrollment_id={enrollments[0].id}",
        headers=auth,
    )
    assert history.status_code == 200, history.text
    assert [item["id"] for item in history.json()] == [str(executions[0].id)]
    manual = await client.post(
        f"/api/v1/crm/journeys/{journey['id']}/enroll",
        headers=auth,
        json={"lead_id": lead["id"]},
    )
    assert manual.status_code == 201, manual.text
    assert manual.json()["id"] == str(enrollments[0].id)
    assert manual.json()["status"] == "completed"


@pytest.mark.asyncio
async def test_failed_send_backs_off_dead_letters_and_replays(client, auth, monkeypatch):
    marker = uuid4().hex[:10]
    journey = await _create_journey(
        client,
        auth,
        marker,
        channel_rules={"retry_backoff_seconds": 0},
        steps=[
            {
                "action": "send_whatsapp",
                "body": f"Hello {marker}",
                "max_attempts": 2,
            }
        ],
    )
    lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, lead["id"], "whatsapp")
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]

    from app.modules.integrations.adapters import WhatsAppCloudAdapter

    async def failing_send(self, *, to, body, template=None):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(WhatsAppCloudAdapter, "send", failing_send)
    await _process(client, auth)
    executions = await _executions(enrollment.id)
    assert len(executions) == 1
    assert executions[0].status == "failed"
    assert executions[0].attempt_count == 1
    assert "provider unavailable" in (executions[0].last_error or "")
    assert await _messages(lead["id"]) == []

    await _process(client, auth)
    executions = await _executions(enrollment.id)
    assert executions[0].status == "dead_letter"
    assert executions[0].attempt_count == 2
    assert executions[0].dead_lettered_at is not None
    assert await _messages(lead["id"]) == []
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    assert enrollment.status == "dead_letter"

    replay = await client.post(
        f"/api/v1/crm/journeys/executions/{executions[0].id}/replay", headers=auth
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "pending"
    assert replay.json()["replay_count"] == 1

    monkeypatch.undo()
    await _process(client, auth)
    executions = await _executions(enrollment.id)
    assert executions[0].status == "completed"
    messages = await _messages(lead["id"])
    assert len(messages) == 1
    assert messages[0].channel == "whatsapp"
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    assert enrollment.status == "completed"


@pytest.mark.asyncio
async def test_opt_out_mid_journey_exits_without_message(client, auth):
    marker = uuid4().hex[:10]
    journey = await _create_journey(
        client,
        auth,
        marker,
        steps=[
            {"action": "wait", "seconds": 3600},
            {"action": "send_email", "subject": f"Offer {marker}", "body": "Hello"},
        ],
    )
    lead = await _create_lead(client, auth, marker)
    consent = await _capture_consent(client, auth, lead["id"], "email")
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    await _process(client, auth)
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    assert enrollment.status == "waiting"

    revoke = await client.post(
        f"/api/v1/crm/consent/{consent['id']}/revoke", headers=auth, json={"reason": "opted out"}
    )
    assert revoke.status_code in {200, 201}, revoke.text
    await _set_enrollment_due_now(enrollment.id)
    await _process(client, auth)
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    assert enrollment.status == "exited"
    assert enrollment.exit_reason == "consent_revoked"
    assert await _messages(lead["id"]) == []


@pytest.mark.asyncio
async def test_quiet_hours_defer_send(client, auth):
    marker = uuid4().hex[:10]
    journey = await _create_journey(
        client,
        auth,
        marker,
        quiet_hours={"start": "00:00", "end": "23:59", "timezone": "UTC"},
        steps=[{"action": "send_email", "subject": f"Quiet {marker}", "body": "Hello"}],
    )
    lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, lead["id"], "email")
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    await _process(client, auth)
    executions = await _executions(enrollment.id)
    assert executions[0].status == "pending"
    assert executions[0].next_attempt_at is not None
    assert await _messages(lead["id"]) == []
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    assert enrollment.status == "waiting"


@pytest.mark.asyncio
async def test_worker_restart_recovers_stale_running_step(client, auth):
    marker = uuid4().hex[:10]
    journey = await _create_journey(
        client,
        auth,
        marker,
        steps=[{"action": "send_email", "subject": f"Recover {marker}", "body": "Hello"}],
    )
    lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, lead["id"], "email")
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    stale = JourneyStepExecution(
        tenant_id=enrollment.tenant_id,
        journey_id=UUID(journey["id"]),
        enrollment_id=enrollment.id,
        step_index=0,
        action_key="send_email",
        action="send_email",
        status="running",
        attempt_count=1,
        max_attempts=3,
        locked_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        lock_owner="dead-worker",
        idempotency_key=f"journey:{enrollment.id}:0:send_email",
        payload={},
    )
    async with AsyncSessionLocal() as db:
        db.add(stale)
        await db.commit()
        stale_id = stale.id

    await _process(client, auth)
    executions = await _executions(enrollment.id)
    assert len(executions) == 1
    execution = executions[0]
    assert execution.id == stale_id
    assert execution.status == "completed"
    assert execution.attempt_count == 2
    messages = await _messages(lead["id"])
    assert len(messages) == 1
    enrollment = (await _enrollments(journey["id"], lead["id"]))[0]
    assert enrollment.status == "completed"


@pytest.mark.asyncio
async def test_task_reminders_and_overdue_escalation_are_idempotent(client, auth):
    marker = uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    reminder_response = await client.post(
        "/api/v1/crm/activities",
        headers=auth,
        json={
            "activity_type": "task",
            "subject": f"Reminder task {marker}",
            "due_at": (now + timedelta(minutes=30)).isoformat(),
        },
    )
    assert reminder_response.status_code == 201, reminder_response.text
    overdue_response = await client.post(
        "/api/v1/crm/activities",
        headers=auth,
        json={
            "activity_type": "task",
            "subject": f"Overdue task {marker}",
            "due_at": (now - timedelta(hours=2)).isoformat(),
        },
    )
    assert overdue_response.status_code == 201, overdue_response.text

    first = await client.post("/api/v1/crm/journeys/tasks/process", headers=auth)
    assert first.status_code == 200, first.text
    assert first.json()["reminders_sent"] >= 1
    assert first.json()["escalated"] >= 1
    second = await client.post("/api/v1/crm/journeys/tasks/process", headers=auth)
    assert second.status_code == 200, second.text

    async with AsyncSessionLocal() as db:
        reminder = await db.get(Activity, UUID(reminder_response.json()["id"]))
        overdue = await db.get(Activity, UUID(overdue_response.json()["id"]))
        assert reminder.reminder_sent_at is not None
        assert overdue.escalated_at is not None
        events = list(
            (
                await db.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.entity_id.in_([reminder.id, overdue.id])
                    )
                )
            ).all()
        )
        reminder_events = [
            e for e in events if e.event_type == "activity.reminder" and e.entity_id == reminder.id
        ]
        overdue_events = [
            e for e in events if e.event_type == "activity.overdue.escalated" and e.entity_id == overdue.id
        ]
        assert len(reminder_events) == 1
        assert len(overdue_events) == 1
        total_reminders = await db.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(
                OutboxEvent.entity_id == reminder.id,
                OutboxEvent.event_type == "activity.reminder",
            )
        )
        assert total_reminders == 1

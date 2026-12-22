import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.models import CallingOutboxEvent
from app.modules.ai_calling.worker import dispatch_due_jobs
from app.modules.crm.automation_models import (
    CrmCallActionAudit,
    CrmCallFollowUp,
    CrmCallScoreEvidence,
)
from app.modules.crm.call_automation import process_due_follow_up_escalations
from app.modules.crm.models import Activity, Lead, OutboxEvent, ScoreFact
from app.modules.identity.models import User

BASE = "/api/v1/ai-calling"
CRM = "/api/v1/crm"
ENABLED_KEY = "features.module.ai_calling.enabled"
CRM_ENABLED_KEY = "ai_calling.integration.crm.enabled"
AUTO_DIAL_KEY = "ai_calling.integration.crm.auto_dial"
AGENT_ID_KEY = "ai_calling.integration.crm.agent_id"
SANDBOX_SECRET = "phase7-sandbox-secret"


async def _register_tenant(client, label: str) -> tuple[dict[str, str], UUID]:
    marker = uuid4().hex
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{label}-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": f"{label.title()} Owner",
            "tenant_name": f"{label.title()} Tenant {marker}",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, UUID(body["user"]["tenant_id"])


async def _set(client, headers, key: str, value) -> None:
    response = await client.put(
        f"/api/v1/settings/values/{key}",
        headers=headers,
        json={"value": value, "scope": "tenant"},
    )
    assert response.status_code == 200, response.text


async def _setup_provider_and_agent(client, headers) -> dict:
    connection = await client.put(
        f"{BASE}/providers/sandbox/connection",
        headers=headers,
        json={
            "name": "Sandbox",
            "config": {"webhook_base_url": "http://hertex.test"},
            "credentials": {"webhook_secret": SANDBOX_SECRET},
        },
    )
    assert connection.status_code == 200, connection.text
    validated = await client.post(f"{BASE}/providers/sandbox/validate", headers=headers)
    assert validated.status_code == 200, validated.text
    agent = await client.post(
        f"{BASE}/agents",
        headers=headers,
        json={
            "name": "Phase 7 Agent",
            "config": {
                "business_name": "Hertex Industries",
                "identity_disclosure": "This is an AI assistant from Hertex Industries.",
                "calling_objective": "Qualify inbound leads",
            },
        },
    )
    assert agent.status_code == 201, agent.text
    agent_id = agent.json()["id"]
    published = await client.post(f"{BASE}/agents/{agent_id}/publish", headers=headers, json={})
    assert published.status_code == 200, published.text
    return {"connection": validated.json(), "agent_id": agent_id}


async def _create_crm_lead(client, headers, phone: str) -> dict:
    response = await client.post(
        f"{CRM}/leads",
        headers=headers,
        json={
            "name": "CRM Lead",
            "phone": phone,
            "email": f"lead-{uuid4().hex[:8]}@example.com",
            "source": "website",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _consent_voice(client, headers, lead_id: str) -> None:
    response = await client.post(
        f"{CRM}/consent",
        headers=headers,
        json={
            "subject_type": "lead",
            "subject_id": lead_id,
            "channel": "voice",
            "purpose": "marketing",
            "status": "opted_in",
            "source": "phase7_test",
        },
    )
    assert response.status_code == 201, response.text


async def _dispatch_and_complete(
    client, headers, connection_id: str, call_id: str
) -> None:
    async with AsyncSessionLocal() as db:
        summary = await dispatch_due_jobs(db)
        assert summary.dispatched >= 1
    dispatched = await client.get(f"{BASE}/calls/{call_id}", headers=headers)
    assert dispatched.status_code == 200, dispatched.text
    provider_call_id = dispatched.json()["provider_call_id"]
    payload = json.dumps(
        {"provider_call_id": provider_call_id, "status": "completed", "sequence": 201},
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(SANDBOX_SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    webhook = await client.post(
        f"{BASE}/webhooks/sandbox?connection_id={connection_id}",
        content=payload,
        headers={"content-type": "application/json", "x-sandbox-signature": signature},
    )
    assert webhook.status_code == 200, webhook.text


async def _create_direct_call(
    client, headers, agent_id: str, lead_id: str, phone: str
) -> dict:
    created = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "destination_phone": phone,
            "provider": "sandbox",
            "context": {"crm_lead_id": lead_id, "source": "phase7-test"},
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def _transcript_payload() -> dict:
    return {
        "source": "manual_test",
        "segments": [
            {
                "sequence": 1,
                "speaker": "customer",
                "start_ms": 0,
                "end_ms": 4200,
                "text": "We need 500 metres of organic cotton fabric for delivery in 30 days.",
                "confidence": 0.93,
            },
            {
                "sequence": 2,
                "speaker": "agent",
                "start_ms": 4300,
                "end_ms": 7000,
                "text": "Would you like a quotation for that requirement?",
                "confidence": 0.97,
            },
            {
                "sequence": 3,
                "speaker": "customer",
                "start_ms": 7100,
                "end_ms": 10200,
                "text": "Yes, please send pricing and implementation support details.",
                "confidence": 0.91,
            },
            {
                "sequence": 4,
                "speaker": "agent",
                "start_ms": 10300,
                "end_ms": 12000,
                "text": "Our team will follow up today.",
                "confidence": 0.95,
            },
        ],
    }


def _assessment_payload(
    *,
    outcome: str = "qualified",
    qualification_score: int = 82,
    low_confidence: bool = False,
    callback_at: datetime | None = None,
) -> dict:
    signal_confidence = 0.45 if low_confidence else 0.95
    return {
        "outcome": outcome,
        "qualification_score": qualification_score,
        "signals": [
            {
                "name": "purchase_intent",
                "value": "high",
                "confidence": signal_confidence,
                "evidence": [
                    {
                        "segment_sequences": [1],
                        "quote": "We need 500 metres of organic cotton fabric",
                    }
                ],
            },
            {
                "name": "quotation_request",
                "value": "yes",
                "confidence": signal_confidence,
                "evidence": [
                    {
                        "segment_sequences": [3],
                        "quote": "Yes, please send pricing and implementation support details",
                    }
                ],
            },
        ],
        "requirements": [
            {
                "text": "Organic cotton fabric",
                "evidence": [{"segment_sequences": [1], "quote": "organic cotton fabric"}],
            }
        ],
        "objections": [],
        "summary": "Buyer has a clear fabric requirement and requested a quotation.",
        "recommended_next_action": (
            "schedule_callback" if outcome == "callback_requested" else "sales_follow_up"
        ),
        "callback_at": callback_at.isoformat() if callback_at else None,
    }


async def _prepare_call(
    client, headers, *, integration_enabled: bool, auto_dial: bool, phone: str
) -> dict:
    await _set(client, headers, ENABLED_KEY, True)
    ctx = await _setup_provider_and_agent(client, headers)
    if integration_enabled:
        await _set(client, headers, CRM_ENABLED_KEY, True)
        if auto_dial:
            await _set(client, headers, AUTO_DIAL_KEY, True)
            await _set(client, headers, AGENT_ID_KEY, str(ctx["agent_id"]))
    lead = await _create_crm_lead(client, headers, phone)
    if integration_enabled and auto_dial:
        await _consent_voice(client, headers, lead["id"])
        processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
        assert processed.status_code == 200, processed.text
        calls = (await client.get(f"{BASE}/calls", headers=headers)).json()
        call = calls[0]
        assert call["context"]["crm_lead_id"] == lead["id"]
    else:
        await _consent_voice(client, headers, lead["id"])
        call = await _create_direct_call(client, headers, ctx["agent_id"], lead["id"], phone)
    await _dispatch_and_complete(client, headers, ctx["connection"]["id"], call["id"])
    return {"ctx": ctx, "lead": lead, "call": call}


@pytest.mark.asyncio
async def test_assessment_policy_updates_crm_score_and_stage_idempotently(client):
    headers, tenant_id = await _register_tenant(client, "phase7apply")
    prep = await _prepare_call(
        client,
        headers,
        integration_enabled=True,
        auto_dial=True,
        phone="+919855500001",
    )
    call_id = prep["call"]["id"]
    lead_id = prep["lead"]["id"]

    transcript = await client.post(
        f"{BASE}/calls/{call_id}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert transcript.status_code == 201, transcript.text
    assessment = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json=_assessment_payload(),
    )
    assert assessment.status_code == 201, assessment.text
    assert assessment.json()["status"] == "validated"

    policy = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={
            "name": "Qualified leads",
            "outcome": "qualified",
            "min_confidence": 0.8,
            "min_qualification_score": 70,
            "target_lead_status": "qualified",
            "add_score_evidence": True,
        },
    )
    assert policy.status_code == 201, policy.text

    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text
    assert processed.json()["outbox"]["dispatched"] == 2

    refreshed = await client.get(f"{CRM}/leads/{lead_id}", headers=headers)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["status"] == "qualified"

    actions = await client.get(
        f"{BASE}/integrations/crm/actions", headers=headers, params={"lead_id": lead_id}
    )
    assert actions.status_code == 200, actions.text
    assert len(actions.json()) == 3
    actions_by_type = {action["action_type"]: action for action in actions.json()}
    action = actions_by_type["assessment_policy"]
    assert action["status"] == "applied"
    assert action["lead_status_before"] == "new"
    assert action["lead_status_after"] == "qualified"
    assert action["details"]["score_evidence_added"] is True

    async with AsyncSessionLocal() as db:
        evidence = await db.scalar(
            select(CrmCallScoreEvidence).where(
                CrmCallScoreEvidence.tenant_id == tenant_id,
                CrmCallScoreEvidence.assessment_id == UUID(assessment.json()["id"]),
            )
        )
        assert evidence is not None
        assert evidence.added_to_score is True
        fact = await db.scalar(
            select(ScoreFact).where(
                ScoreFact.tenant_id == tenant_id,
                ScoreFact.source_event_id == f"calling:assessment:{assessment.json()['id']}",
            )
        )
        assert fact is not None
        outbox = await db.scalar(
            select(CallingOutboxEvent).where(
                CallingOutboxEvent.tenant_id == tenant_id,
                CallingOutboxEvent.event_type == "calling.call.assessed",
            )
        )
        assert outbox is not None
        assert outbox.status == "dispatched"

        outbox.status = "pending"
        outbox.attempts = 0
        outbox.lease_owner = None
        outbox.lease_expires_at = None
        outbox.available_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()

    replay = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json()["outbox"]["dispatched"] == 1

    async with AsyncSessionLocal() as db:
        action_count = await db.scalar(
            select(func.count())
            .select_from(CrmCallActionAudit)
            .where(CrmCallActionAudit.tenant_id == tenant_id)
        )
        fact_count = await db.scalar(
            select(func.count())
            .select_from(ScoreFact)
            .where(
                ScoreFact.tenant_id == tenant_id,
                ScoreFact.source_event_id == f"calling:assessment:{assessment.json()['id']}",
            )
        )
        lead = await db.scalar(select(Lead).where(Lead.id == UUID(lead_id)))
        assert action_count == 3
        assert fact_count == 1
        assert lead is not None
        assert lead.status == "qualified"


@pytest.mark.asyncio
async def test_low_confidence_assessment_review_queue_gates_crm_actions(client):
    headers, _tenant_id = await _register_tenant(client, "phase7review")
    prep = await _prepare_call(
        client,
        headers,
        integration_enabled=False,
        auto_dial=False,
        phone="+919855500002",
    )
    await _set(client, headers, CRM_ENABLED_KEY, True)
    call_id = prep["call"]["id"]
    lead_id = prep["lead"]["id"]

    policy = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={
            "name": "Reviewed qualified leads",
            "outcome": "qualified",
            "min_confidence": 0.9,
            "target_lead_status": "qualified",
        },
    )
    assert policy.status_code == 201, policy.text

    transcript = await client.post(
        f"{BASE}/calls/{call_id}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert transcript.status_code == 201, transcript.text
    assessment = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json=_assessment_payload(low_confidence=True),
    )
    assert assessment.status_code == 201, assessment.text
    assert assessment.json()["status"] == "needs_review"
    assert assessment.json()["low_confidence"] is True

    queue = await client.get(
        f"{BASE}/assessments", headers=headers, params={"status": "needs_review"}
    )
    assert queue.status_code == 200, queue.text
    queued_ids = [row["id"] for row in queue.json()]
    assert assessment.json()["id"] in queued_ids

    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text
    assert processed.json()["outbox"]["dispatched"] == 1
    unchanged = await client.get(f"{CRM}/leads/{lead_id}", headers=headers)
    assert unchanged.json()["status"] == "new"
    actions = await client.get(
        f"{BASE}/integrations/crm/actions", headers=headers, params={"lead_id": lead_id}
    )
    assert actions.json() == []

    review = await client.post(
        f"{BASE}/calls/{call_id}/assessment/review",
        headers=headers,
        json={"decision": "approved", "notes": "Verified by sales manager."},
    )
    assert review.status_code == 200, review.text
    assert review.json()["status"] == "reviewed"

    processed_after = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed_after.status_code == 200, processed_after.text
    assert processed_after.json()["outbox"]["dispatched"] == 1
    updated = await client.get(f"{CRM}/leads/{lead_id}", headers=headers)
    assert updated.json()["status"] == "qualified"
    actions = await client.get(
        f"{BASE}/integrations/crm/actions", headers=headers, params={"lead_id": lead_id}
    )
    assert len(actions.json()) == 3
    policy_action = next(
        row for row in actions.json() if row["action_type"] == "assessment_policy"
    )
    assert policy_action["status"] == "applied"
    assert policy_action["details"]["human_reviewed"] is True


@pytest.mark.asyncio
async def test_policy_thresholds_validation_and_skipped_actions(client):
    headers, _tenant_id = await _register_tenant(client, "phase7threshold")
    prep = await _prepare_call(
        client,
        headers,
        integration_enabled=False,
        auto_dial=False,
        phone="+919855500003",
    )
    await _set(client, headers, CRM_ENABLED_KEY, True)
    call_id = prep["call"]["id"]
    lead_id = prep["lead"]["id"]

    bad_target = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={
            "name": "Bad stage",
            "outcome": "qualified",
            "target_lead_status": "won",
        },
    )
    assert bad_target.status_code == 422, bad_target.text
    policy = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={
            "name": "Interested high score",
            "outcome": "interested",
            "min_qualification_score": 90,
            "target_lead_status": "qualified",
        },
    )
    assert policy.status_code == 201, policy.text
    duplicate = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={"name": "Duplicate", "outcome": "interested"},
    )
    assert duplicate.status_code == 409, duplicate.text

    patched = await client.patch(
        f"{BASE}/integrations/crm/policies/{policy.json()['id']}",
        headers=headers,
        json={"description": "Requires strong qualification score"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["description"] == "Requires strong qualification score"

    transcript = await client.post(
        f"{BASE}/calls/{call_id}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert transcript.status_code == 201, transcript.text
    assessment = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json=_assessment_payload(outcome="interested", qualification_score=50),
    )
    assert assessment.status_code == 201, assessment.text
    assert assessment.json()["status"] == "validated"

    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text
    refreshed = await client.get(f"{CRM}/leads/{lead_id}", headers=headers)
    assert refreshed.json()["status"] == "new"
    actions = await client.get(
        f"{BASE}/integrations/crm/actions", headers=headers, params={"lead_id": lead_id}
    )
    assert len(actions.json()) == 1
    assert actions.json()[0]["status"] == "skipped"
    assert actions.json()[0]["reason"] == "policy_qualification_score_threshold"

    deleted = await client.delete(
        f"{BASE}/integrations/crm/policies/{policy.json()['id']}", headers=headers
    )
    assert deleted.status_code == 204, deleted.text
    listed = await client.get(f"{BASE}/integrations/crm/policies", headers=headers)
    assert listed.status_code == 200
    assert listed.json() == []


@pytest.mark.asyncio
async def test_follow_up_assignment_status_and_tenant_isolation(client):
    headers, tenant_id = await _register_tenant(client, "phase8followup")
    prep = await _prepare_call(
        client,
        headers,
        integration_enabled=False,
        auto_dial=False,
        phone="+919855500004",
    )
    await _set(client, headers, CRM_ENABLED_KEY, True)
    lead_id = prep["lead"]["id"]
    call_id = prep["call"]["id"]

    async with AsyncSessionLocal() as db:
        lead = await db.scalar(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.id == UUID(lead_id))
        )
        owner = await db.scalar(select(User).where(User.tenant_id == tenant_id))
        assert lead is not None
        assert owner is not None
        lead.owner_id = owner.id
        await db.commit()

    policy = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={
            "name": "Qualified lead follow-up",
            "outcome": "callback_requested",
            "auto_assign": True,
            "respect_existing_owner": True,
            "create_follow_up": True,
        },
    )
    assert policy.status_code == 201, policy.text

    transcript = await client.post(
        f"{BASE}/calls/{call_id}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert transcript.status_code == 201, transcript.text
    callback_at = datetime.now(timezone.utc) + timedelta(days=1)
    invalid_callback = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json=_assessment_payload(
            outcome="callback_requested",
            callback_at=callback_at.replace(tzinfo=None),
        ),
    )
    assert invalid_callback.status_code == 422, invalid_callback.text
    assessment = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json=_assessment_payload(
            outcome="callback_requested",
            callback_at=callback_at,
        ),
    )
    assert assessment.status_code == 201, assessment.text
    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text

    follow_ups = await client.get(
        f"{BASE}/integrations/crm/follow-ups",
        headers=headers,
        params={"lead_id": lead_id, "status": "open"},
    )
    assert follow_ups.status_code == 200, follow_ups.text
    assert len(follow_ups.json()) == 1
    follow_up = follow_ups.json()[0]
    assert follow_up["task_type"] == "callback"
    assert (
        datetime.fromisoformat(follow_up["callback_at"])
        == callback_at.replace(tzinfo=None)
    )
    assert follow_up["activity_id"]
    assert follow_up["assigned_to_id"] == str(owner.id)

    actions = await client.get(
        f"{BASE}/integrations/crm/actions",
        headers=headers,
        params={"lead_id": lead_id},
    )
    assert actions.status_code == 200, actions.text
    assignment_action = next(
        row for row in actions.json() if row["action_type"] == "lead_assignment"
    )
    assert assignment_action["details"]["owner_id"] == str(owner.id)
    assert assignment_action["details"]["strategy"] == "existing_owner"

    updated = await client.patch(
        f"{BASE}/integrations/crm/follow-ups/{follow_up['id']}",
        headers=headers,
        json={"status": "completed", "priority": "high", "assigned_to_id": None},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "completed"
    assert updated.json()["priority"] == "high"
    assert updated.json()["assigned_to_id"] is None

    async with AsyncSessionLocal() as db:
        stored_follow_up = await db.scalar(
            select(CrmCallFollowUp).where(
                CrmCallFollowUp.tenant_id == tenant_id,
                CrmCallFollowUp.id == UUID(follow_up["id"]),
            )
        )
        activity = await db.scalar(
            select(Activity).where(
                Activity.tenant_id == tenant_id,
                Activity.id == UUID(follow_up["activity_id"]),
            )
        )
        assert stored_follow_up is not None
        assert stored_follow_up.completed_at is not None
        assert activity is not None
        assert activity.completed is True
        assert activity.owner_id is None

    other_headers, _ = await _register_tenant(client, "phase8followupother")
    await _set(client, other_headers, ENABLED_KEY, True)
    hidden = await client.get(
        f"{BASE}/integrations/crm/follow-ups", headers=other_headers
    )
    assert hidden.status_code == 200
    assert hidden.json() == []
    cross_tenant = await client.patch(
        f"{BASE}/integrations/crm/follow-ups/{follow_up['id']}",
        headers=other_headers,
        json={"status": "completed"},
    )
    assert cross_tenant.status_code == 404


@pytest.mark.asyncio
async def test_follow_up_sla_escalation_is_idempotent(client):
    headers, tenant_id = await _register_tenant(client, "phase8escalation")
    prep = await _prepare_call(
        client,
        headers,
        integration_enabled=False,
        auto_dial=False,
        phone="+919855500005",
    )
    await _set(client, headers, CRM_ENABLED_KEY, True)
    call_id = prep["call"]["id"]
    lead_id = prep["lead"]["id"]
    policy = await client.post(
        f"{BASE}/integrations/crm/policies",
        headers=headers,
        json={
            "name": "No-answer retry",
            "outcome": "no_answer",
            "auto_assign": False,
            "create_follow_up": True,
            "follow_up_sla_minutes": 5,
            "escalation_minutes": 5,
        },
    )
    assert policy.status_code == 201, policy.text
    transcript = await client.post(
        f"{BASE}/calls/{call_id}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert transcript.status_code == 201, transcript.text
    assessment = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json=_assessment_payload(outcome="no_answer", qualification_score=0),
    )
    assert assessment.status_code == 201, assessment.text
    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text

    async with AsyncSessionLocal() as db:
        follow_up = await db.scalar(
            select(CrmCallFollowUp).where(
                CrmCallFollowUp.tenant_id == tenant_id,
                CrmCallFollowUp.lead_id == UUID(lead_id),
            )
        )
        assert follow_up is not None
        follow_up.due_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).replace(tzinfo=None)
        await db.commit()
        assert await process_due_follow_up_escalations(db) == 1
        assert await process_due_follow_up_escalations(db) == 0
        refreshed = await db.scalar(
            select(CrmCallFollowUp).where(CrmCallFollowUp.id == follow_up.id)
        )
        escalation_events = await db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.tenant_id == tenant_id,
                OutboxEvent.event_type == "lead.call_followup_sla_breached",
            )
        )
        assert refreshed is not None
        assert refreshed.status == "escalated"
        assert refreshed.escalated_at is not None
        assert len(list(escalation_events)) == 1

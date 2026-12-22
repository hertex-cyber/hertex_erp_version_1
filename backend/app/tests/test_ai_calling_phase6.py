import hashlib
import hmac
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.models import (
    CallingCall,
    CallingCrmLink,
    CallingInboxEvent,
    CallingOutboxEvent,
)
from app.modules.ai_calling.worker import dispatch_due_jobs
from app.modules.crm.models import Engagement

BASE = "/api/v1/ai-calling"
CRM = "/api/v1/crm"
ENABLED_KEY = "features.module.ai_calling.enabled"
CRM_ENABLED_KEY = "ai_calling.integration.crm.enabled"
AUTO_DIAL_KEY = "ai_calling.integration.crm.auto_dial"
AGENT_ID_KEY = "ai_calling.integration.crm.agent_id"
SANDBOX_SECRET = "phase6-sandbox-secret"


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
            "name": "Phase 6 Agent",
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
            "source": "phase6_test",
        },
    )
    assert response.status_code == 201, response.text


async def _complete_call(client, headers, connection_id: str, call_id: str) -> None:
    async with AsyncSessionLocal() as db:
        summary = await dispatch_due_jobs(db)
        assert summary.dispatched >= 1
    dispatched = await client.get(f"{BASE}/calls/{call_id}", headers=headers)
    assert dispatched.status_code == 200, dispatched.text
    provider_call_id = dispatched.json()["provider_call_id"]
    payload = json.dumps(
        {"provider_call_id": provider_call_id, "status": "completed", "sequence": 101},
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(
        SANDBOX_SECRET.encode("utf-8"), payload, hashlib.sha256
    ).hexdigest()
    webhook = await client.post(
        f"{BASE}/webhooks/sandbox?connection_id={connection_id}",
        content=payload,
        headers={"content-type": "application/json", "x-sandbox-signature": signature},
    )
    assert webhook.status_code == 200, webhook.text


@pytest.mark.asyncio
async def test_crm_connector_disabled_by_default_and_lead_creation_is_not_blocked(client):
    headers, _tenant_id = await _register_tenant(client, "phase6disabled")
    lead_before = await _create_crm_lead(client, headers, "+919833300001")
    assert lead_before["id"]

    disabled_health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert disabled_health.status_code == 403, disabled_health.text

    await _set(client, headers, ENABLED_KEY, True)
    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.status_code == 200, health.text
    assert health.json()["enabled"] is False
    assert health.json()["status"] == "disabled"
    assert health.json()["inbox_counts"]["pending"] == 0

    lead_after = await _create_crm_lead(client, headers, "+919833300002")
    assert lead_after["id"]
    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.json()["inbox_counts"]["pending"] == 0

    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text
    assert processed.json()["inbox"]["claimed"] == 0

    other_headers, _ = await _register_tenant(client, "phase6disabledother")
    await _set(client, other_headers, ENABLED_KEY, True)
    other_health = await client.get(f"{BASE}/integrations/crm/health", headers=other_headers)
    assert other_health.status_code == 200
    assert other_health.json()["inbox_counts"]["pending"] == 0


@pytest.mark.asyncio
async def test_lead_created_consumer_auto_dials_once_and_syncs_completed_call_to_crm(client):
    headers, _tenant_id = await _register_tenant(client, "phase6integrated")
    await _set(client, headers, ENABLED_KEY, True)
    ctx = await _setup_provider_and_agent(client, headers)
    await _set(client, headers, CRM_ENABLED_KEY, True)

    lead = await _create_crm_lead(client, headers, "+919844400001")
    lead_id = lead["id"]
    await _consent_voice(client, headers, lead_id)

    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.status_code == 200, health.text
    assert health.json()["enabled"] is True
    assert health.json()["auto_dial_enabled"] is False
    assert health.json()["inbox_counts"]["pending"] == 1

    disabled_auto = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert disabled_auto.status_code == 200, disabled_auto.text
    assert disabled_auto.json()["inbox"]["processed"] == 1
    assert disabled_auto.json()["inbox"]["skipped"] == 1
    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert calls.json() == []

    await _set(client, headers, AUTO_DIAL_KEY, True)
    await _set(client, headers, AGENT_ID_KEY, str(ctx["agent_id"]))
    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.json()["status"] == "healthy"

    lead_two = await _create_crm_lead(client, headers, "+919844400002")
    lead_two_id = lead_two["id"]
    await _consent_voice(client, headers, lead_two_id)
    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text
    assert processed.json()["inbox"]["processed"] == 1
    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert len(calls.json()) == 1, calls.text
    call = calls.json()[0]
    assert call["to_number"].endswith("9844400002")
    assert call["status"] == "queued"
    assert call["context"]["crm_lead_id"] == lead_two_id

    duplicate_same_key = await client.post(
        f"{BASE}/integrations/crm/lead-events",
        headers=headers,
        json={"lead_id": lead_two_id},
    )
    assert duplicate_same_key.status_code == 201, duplicate_same_key.text
    assert duplicate_same_key.json()["duplicate"] is True
    duplicate_other_key = await client.post(
        f"{BASE}/integrations/crm/lead-events",
        headers=headers,
        json={"lead_id": lead_two_id, "event_key": "lead-created-replayed"},
    )
    assert duplicate_other_key.status_code == 201, duplicate_other_key.text
    assert duplicate_other_key.json()["duplicate"] is False
    processed_duplicate = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed_duplicate.json()["inbox"]["processed"] == 1
    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert len(calls.json()) == 1, calls.text

    await _complete_call(client, headers, ctx["connection"]["id"], call["id"])
    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.json()["outbox_counts"]["pending"] == 1
    assert health.json()["link_count"] == 2

    synced = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["outbox"]["dispatched"] == 1

    refreshed_lead = await client.get(f"{CRM}/leads/{lead_two_id}", headers=headers)
    assert refreshed_lead.status_code == 200, refreshed_lead.text
    assert refreshed_lead.json()["engagement_count"] == 1

    async with AsyncSessionLocal() as db:
        outbox = await db.scalar(
            select(CallingOutboxEvent).where(CallingOutboxEvent.aggregate_id == call["id"])
        )
        assert outbox is not None
        assert outbox.status == "dispatched"
        assert outbox.result.get("lead_id") == lead_two_id
        engagement = await db.scalar(
            select(Engagement).where(
                Engagement.tenant_id == outbox.tenant_id,
                Engagement.external_ref == f"calling:call:{call['id']}:completed",
            )
        )
        assert engagement is not None
        link = await db.scalar(
            select(CallingCrmLink).where(
                CallingCrmLink.tenant_id == outbox.tenant_id,
                CallingCrmLink.local_type == "call",
                CallingCrmLink.local_id == UUID(call["id"]),
            )
        )
        assert link is not None
        assert link.remote_id == lead_two_id

    repeated = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["outbox"]["claimed"] == 0
    refreshed_lead = await client.get(f"{CRM}/leads/{lead_two_id}", headers=headers)
    assert refreshed_lead.json()["engagement_count"] == 1


@pytest.mark.asyncio
async def test_crm_event_payload_cannot_substitute_for_current_voice_consent(client):
    headers, _tenant_id = await _register_tenant(client, "phase6payloadconsent")
    await _set(client, headers, ENABLED_KEY, True)
    ctx = await _setup_provider_and_agent(client, headers)
    await _set(client, headers, CRM_ENABLED_KEY, True)
    await _set(client, headers, AUTO_DIAL_KEY, True)
    await _set(client, headers, AGENT_ID_KEY, str(ctx["agent_id"]))

    lead = await _create_crm_lead(client, headers, "+919844400003")
    injected = await client.post(
        f"{BASE}/integrations/crm/lead-events",
        headers=headers,
        json={
            "lead_id": lead["id"],
            "event_key": "unverified-consent-payload",
            "consent_status": "opted_in",
            "consent_source": "unverified_payload",
        },
    )
    assert injected.status_code == 201, injected.text
    processed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert processed.status_code == 200, processed.text
    assert processed.json()["inbox"]["processed"] == 2
    assert processed.json()["inbox"]["skipped"] == 2
    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert calls.status_code == 200, calls.text
    assert calls.json() == []


@pytest.mark.asyncio
async def test_failed_crm_event_dead_letter_is_visible_and_replay_is_safe(client):
    headers, _tenant_id = await _register_tenant(client, "phase6retry")
    await _set(client, headers, ENABLED_KEY, True)
    ctx = await _setup_provider_and_agent(client, headers)
    await _set(client, headers, CRM_ENABLED_KEY, True)
    await _set(client, headers, AUTO_DIAL_KEY, True)

    lead = await _create_crm_lead(client, headers, "+919855500001")
    lead_id = lead["id"]
    await _consent_voice(client, headers, lead_id)

    failed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert failed.status_code == 200, failed.text
    assert failed.json()["inbox"]["dead_lettered"] == 1

    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.status_code == 200, health.text
    assert health.json()["status"] == "misconfigured"
    assert health.json()["inbox_counts"]["dead_letter"] == 1
    assert health.json()["recent_failures"][0]["event_type"] == "crm.lead.created"
    assert "crm_agent_not_configured" in health.json()["recent_failures"][0]["last_error"]

    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert calls.json() == []

    await _set(client, headers, AGENT_ID_KEY, str(ctx["agent_id"]))
    replayed = await client.post(f"{BASE}/integrations/crm/events/retry", headers=headers)
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["inbox_replayed"] == 1
    assert replayed.json()["outbox_replayed"] == 0

    reprocessed = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert reprocessed.status_code == 200, reprocessed.text
    assert reprocessed.json()["inbox"]["processed"] == 1
    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert len(calls.json()) == 1
    assert calls.json()[0]["context"]["crm_lead_id"] == lead_id

    health = await client.get(f"{BASE}/integrations/crm/health", headers=headers)
    assert health.json()["status"] == "healthy"
    assert health.json()["inbox_counts"]["dead_letter"] == 0
    assert health.json()["inbox_counts"]["processed"] == 1

    again = await client.post(f"{BASE}/integrations/crm/process", headers=headers)
    assert again.json()["inbox"]["claimed"] == 0
    calls = await client.get(f"{BASE}/calls", headers=headers)
    assert len(calls.json()) == 1

    async with AsyncSessionLocal() as db:
        inbox_event = await db.scalar(
            select(CallingInboxEvent).where(CallingInboxEvent.tenant_id == _tenant_id)
        )
        assert inbox_event is not None
        assert inbox_event.status == "processed"
        assert inbox_event.attempts == 1
        call_row = await db.scalar(
            select(CallingCall).where(CallingCall.tenant_id == _tenant_id)
        )
        assert call_row is not None

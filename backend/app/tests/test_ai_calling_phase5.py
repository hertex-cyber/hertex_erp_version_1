import hashlib
import hmac
import json
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.worker import dispatch_due_jobs

BASE = "/api/v1/ai-calling"
ENABLED_KEY = "features.module.ai_calling.enabled"
SANDBOX_SECRET = "phase5-sandbox-secret"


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


async def _enable(client, headers: dict[str, str]) -> None:
    response = await client.put(
        f"/api/v1/settings/values/{ENABLED_KEY}",
        headers=headers,
        json={"value": True, "scope": "tenant"},
    )
    assert response.status_code == 200, response.text


async def _setup_base(client) -> tuple[dict[str, str], dict]:
    headers, _ = await _register_tenant(client, "phase5")
    await _enable(client, headers)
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
            "name": "Phase 5 Agent",
            "config": {
                "business_name": "Hertex Industries",
                "identity_disclosure": "This is an AI assistant from Hertex Industries.",
                "calling_objective": "Confirm interest",
            },
        },
    )
    assert agent.status_code == 201, agent.text
    agent_id = agent.json()["id"]
    published = await client.post(f"{BASE}/agents/{agent_id}/publish", headers=headers, json={})
    assert published.status_code == 200, published.text
    return headers, {
        "connection": validated.json(),
        "agent_id": agent_id,
    }


def _workflow_config() -> dict:
    return {
        "start_step": "greet",
        "fallback_step": "end",
        "steps": [
            {"key": "greet", "type": "question", "text": "Is now a good time?", "branches": [
                {"field": "answer", "operator": "equals", "value": "yes", "next_step": "qualify"},
                {"field": "answer", "operator": "equals", "value": "no", "next_step": "callback"},
            ]},
            {"key": "qualify", "type": "question", "text": "What do you need?", "next_step": "end"},
            {"key": "callback", "type": "message", "text": "We will call back later.", "next_step": "end"},
            {"key": "end", "type": "end", "text": "Goodbye."},
        ],
    }


@pytest.mark.asyncio
async def test_workflow_crud_versions_conditional_validation(client):
    headers, _ = await _setup_base(client)
    invalid = await client.post(
        f"{BASE}/workflows",
        headers=headers,
        json={
            "name": "Broken workflow",
            "config": {
                "start_step": "missing",
                "steps": [{"key": "greet", "type": "end"}],
            },
        },
    )
    assert invalid.status_code == 422, invalid.text

    created = await client.post(
        f"{BASE}/workflows",
        headers=headers,
        json={"name": "Qualification flow", "config": _workflow_config()},
    )
    assert created.status_code == 201, created.text
    workflow = created.json()
    workflow_id = workflow["id"]
    assert workflow["status"] == "draft"
    assert workflow["draft_version_number"] == 1
    assert workflow["draft_version"]["config"]["start_step"] == "greet"

    patched = await client.patch(
        f"{BASE}/workflows/{workflow_id}",
        headers=headers,
        json={
            "config": {
                **_workflow_config(),
                "fallback_step": "callback",
            }
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["draft_version"]["config"]["fallback_step"] == "callback"

    second = await client.post(
        f"{BASE}/workflows/{workflow_id}/versions",
        headers=headers,
        json={"config": _workflow_config(), "notes": "Second version"},
    )
    assert second.status_code == 201, second.text
    assert second.json()["version_number"] == 2
    versions = await client.get(f"{BASE}/workflows/{workflow_id}/versions", headers=headers)
    assert [(v["version_number"], v["status"]) for v in versions.json()] == [
        (2, "draft"),
        (1, "archived"),
    ]

    published = await client.post(
        f"{BASE}/workflows/{workflow_id}/publish", headers=headers, json={}
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "active"
    assert published.json()["published_version_number"] == 2
    assert published.json()["draft_version_number"] is None

    after_publish = await client.patch(
        f"{BASE}/workflows/{workflow_id}",
        headers=headers,
        json={"name": "Qualification flow v3", "config": {**_workflow_config(), "variables": {"region": "IN"}}},
    )
    assert after_publish.status_code == 200, after_publish.text
    assert after_publish.json()["published_version_number"] == 2
    assert after_publish.json()["draft_version_number"] == 3


@pytest.mark.asyncio
async def test_contacts_import_suppression_and_assessment_opt_out(client):
    headers, ctx = await _setup_base(client)
    imported = await client.post(
        f"{BASE}/contacts/import",
        headers=headers,
        json={
            "contacts": [
                {
                    "full_name": "Asha Rao",
                    "phone": "+919800000001",
                    "consent_status": "consented",
                    "consent_source": "web_form",
                    "consent_at": datetime.now(timezone.utc).isoformat(),
                    "attributes": {"segment": "wholesale"},
                },
                {
                    "full_name": "Vikram Shah",
                    "phone": "+919800000002",
                    "consent_status": "unknown",
                },
            ]
        },
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    assert body["created"] == 2
    assert body["updated"] == 0

    duplicate_create = await client.post(
        f"{BASE}/contacts",
        headers=headers,
        json={"full_name": "Duplicate", "phone": "+919800000001"},
    )
    assert duplicate_create.status_code == 409, duplicate_create.text

    reimport = await client.post(
        f"{BASE}/contacts/import",
        headers=headers,
        json={
            "contacts": [
                {
                    "full_name": "Asha Rao Updated",
                    "phone": "+919800000001",
                    "consent_status": "consented",
                    "consent_source": "web_form",
                    "consent_at": datetime.now(timezone.utc).isoformat(),
                }
            ]
        },
    )
    assert reimport.status_code == 201, reimport.text
    assert reimport.json()["created"] == 0
    assert reimport.json()["updated"] == 1

    suppression = await client.post(
        f"{BASE}/suppressions",
        headers=headers,
        json={"phone": "+919800000003", "reason": "manual", "notes": "Requested no calls"},
    )
    assert suppression.status_code == 201, suppression.text
    check = await client.get(
        f"{BASE}/suppressions/check", headers=headers, params={"phone": "+919800000003"}
    )
    assert check.status_code == 200, check.text
    assert check.json()["suppressed"] is True
    assert check.json()["reason"] == "manual"

    blocked = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": ctx["agent_id"],
            "destination_phone": "+919800000003",
            "provider": "sandbox",
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "phone_suppressed"

    removed = await client.delete(
        f"{BASE}/suppressions/{suppression.json()['id']}", headers=headers
    )
    assert removed.status_code == 204, removed.text
    after_remove = await client.get(
        f"{BASE}/suppressions/check", headers=headers, params={"phone": "+919800000003"}
    )
    assert after_remove.json()["suppressed"] is False
    consented_contact = await client.post(
        f"{BASE}/contacts",
        headers=headers,
        json={
            "full_name": "Consented after suppression removal",
            "phone": "+919800000004",
            "consent_status": "consented",
            "consent_source": "web_form",
            "consent_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert consented_contact.status_code == 201, consented_contact.text

    call_created = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": ctx["agent_id"],
            "contact_id": consented_contact.json()["id"],
            "destination_phone": "+919800000004",
            "provider": "sandbox",
        },
    )
    assert call_created.status_code == 201, call_created.text
    call_id = call_created.json()["id"]
    async with AsyncSessionLocal() as db:
        await dispatch_due_jobs(db)
    dispatched = await client.get(f"{BASE}/calls/{call_id}", headers=headers)
    provider_call_id = dispatched.json()["provider_call_id"]
    payload = json.dumps(
        {"provider_call_id": provider_call_id, "status": "completed", "sequence": 21},
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(
        SANDBOX_SECRET.encode("utf-8"), payload, hashlib.sha256
    ).hexdigest()
    webhook = await client.post(
        f"{BASE}/webhooks/sandbox?connection_id={ctx['connection']['id']}",
        content=payload,
        headers={"content-type": "application/json", "x-sandbox-signature": signature},
    )
    assert webhook.status_code == 200, webhook.text
    transcript = await client.post(
        f"{BASE}/calls/{call_id}/transcript",
        headers=headers,
        json={
            "source": "phase5",
            "segments": [
                {
                    "sequence": 1,
                    "speaker": "customer",
                    "start_ms": 0,
                    "end_ms": 1000,
                    "text": "Please do not call me again.",
                }
            ],
        },
    )
    assert transcript.status_code == 201, transcript.text
    assessment = await client.post(
        f"{BASE}/calls/{call_id}/assessments",
        headers=headers,
        json={
            "outcome": "opted_out",
            "qualification_score": 0,
            "signals": [
                {
                    "name": "opt_out_request",
                    "value": "explicit",
                    "confidence": 0.99,
                    "evidence": [
                        {
                            "segment_sequences": [1],
                            "quote": "Please do not call me again.",
                        }
                    ],
                }
            ],
            "summary": "Customer requested no further calls.",
            "recommended_next_action": "suppress",
        },
    )
    assert assessment.status_code == 201, assessment.text
    assert assessment.json()["status"] == "validated"
    auto_suppression = await client.get(
        f"{BASE}/suppressions/check", headers=headers, params={"phone": "+919800000004"}
    )
    assert auto_suppression.json()["suppressed"] is True
    assert auto_suppression.json()["reason"] == "opt_out"
    blocked_again = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": ctx["agent_id"],
            "destination_phone": "+919800000004",
            "provider": "sandbox",
        },
    )
    assert blocked_again.status_code == 409, blocked_again.text


@pytest.mark.asyncio
async def test_campaign_recipient_ledger_schedule_pause_resume_and_worker_sync(client):
    headers, ctx = await _setup_base(client)
    workflow = await client.post(
        f"{BASE}/workflows",
        headers=headers,
        json={"name": "Campaign workflow", "config": _workflow_config()},
    )
    assert workflow.status_code == 201, workflow.text
    workflow_id = workflow.json()["id"]
    await client.post(f"{BASE}/workflows/{workflow_id}/publish", headers=headers, json={})

    contacts = await client.post(
        f"{BASE}/contacts/import",
        headers=headers,
        json={
            "contacts": [
                {
                    "full_name": "Consent One",
                    "phone": "+919811111111",
                    "consent_status": "consented",
                    "consent_source": "web_form",
                    "consent_at": datetime.now(timezone.utc).isoformat(),
                },
                {
                    "full_name": "Consent Two",
                    "phone": "+919811111112",
                    "consent_status": "consented",
                    "consent_source": "web_form",
                    "consent_at": datetime.now(timezone.utc).isoformat(),
                },
                {"full_name": "No Consent", "phone": "+919811111113", "consent_status": "unknown"},
                {
                    "full_name": "Suppressed",
                    "phone": "+919811111114",
                    "consent_status": "consented",
                    "consent_source": "web_form",
                    "consent_at": datetime.now(timezone.utc).isoformat(),
                },
            ]
        },
    )
    assert contacts.status_code == 201, contacts.text
    contact_ids = contacts.json()["contact_ids"]
    await client.post(
        f"{BASE}/suppressions",
        headers=headers,
        json={"phone": "+919811111114", "reason": "do_not_call"},
    )

    campaign = await client.post(
        f"{BASE}/campaigns",
        headers=headers,
        json={
            "name": "October outreach",
            "agent_id": ctx["agent_id"],
            "workflow_id": workflow_id,
            "provider": "sandbox",
            "settings": {"max_concurrency": 2},
        },
    )
    assert campaign.status_code == 201, campaign.text
    campaign_id = campaign.json()["id"]
    assert campaign.json()["status"] == "draft"

    added = await client.post(
        f"{BASE}/campaigns/{campaign_id}/recipients",
        headers=headers,
        json={"contact_ids": contact_ids},
    )
    assert added.status_code == 201, added.text
    add_body = added.json()
    assert add_body["received"] == 4
    assert add_body["created"] == 4
    assert add_body["skipped_suppressed"] == 1
    assert add_body["skipped_consent"] == 1
    status_by_phone = {r["phone"]: r["status"] for r in add_body["recipients"]}
    assert status_by_phone["+919811111111"] == "pending"
    assert status_by_phone["+919811111112"] == "pending"
    assert status_by_phone["+919811111113"] == "skipped"
    assert status_by_phone["+919811111114"] == "suppressed"

    duplicate_add = await client.post(
        f"{BASE}/campaigns/{campaign_id}/recipients",
        headers=headers,
        json={"contact_ids": contact_ids},
    )
    assert duplicate_add.status_code == 201, duplicate_add.text
    assert duplicate_add.json()["created"] == 0
    assert duplicate_add.json()["skipped_existing"] == 4

    scheduled = await client.post(
        f"{BASE}/campaigns/{campaign_id}/schedule",
        headers=headers,
        json={},
    )
    assert scheduled.status_code == 200, scheduled.text
    assert scheduled.json()["status"] == "running"
    recipients = await client.get(
        f"{BASE}/campaigns/{campaign_id}/recipients", headers=headers
    )
    by_phone = {r["phone"]: r for r in recipients.json()}
    assert by_phone["+919811111111"]["status"] == "queued"
    assert by_phone["+919811111112"]["status"] == "queued"
    first_call_id = by_phone["+919811111111"]["call_id"]
    first_call = await client.get(f"{BASE}/calls/{first_call_id}", headers=headers)
    assert first_call.json()["status"] == "queued"
    assert first_call.json()["attempt_number"] == 1

    schedule_again = await client.post(
        f"{BASE}/campaigns/{campaign_id}/schedule",
        headers=headers,
        json={},
    )
    assert schedule_again.status_code == 200
    calls_before_pause = await client.get(f"{BASE}/calls", headers=headers)
    assert len(calls_before_pause.json()) == 2

    paused = await client.post(f"{BASE}/campaigns/{campaign_id}/pause", headers=headers)
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    paused_call = await client.get(f"{BASE}/calls/{first_call_id}", headers=headers)
    assert paused_call.json()["status"] == "cancelled"
    recipients_paused = await client.get(
        f"{BASE}/campaigns/{campaign_id}/recipients", headers=headers
    )
    paused_pending = {
        r["phone"]: r for r in recipients_paused.json() if r["phone"] in {"+919811111111", "+919811111112"}
    }
    assert all(r["status"] == "pending" and r["call_id"] is None for r in paused_pending.values())
    pause_again = await client.post(f"{BASE}/campaigns/{campaign_id}/pause", headers=headers)
    assert pause_again.status_code == 200

    resumed = await client.post(f"{BASE}/campaigns/{campaign_id}/resume", headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "running"
    recipients_resumed = await client.get(
        f"{BASE}/campaigns/{campaign_id}/recipients", headers=headers
    )
    resumed_by_phone = {r["phone"]: r for r in recipients_resumed.json()}
    second_call_id = resumed_by_phone["+919811111111"]["call_id"]
    assert second_call_id != first_call_id
    assert resumed_by_phone["+919811111111"]["attempt_count"] == 2
    second_call = await client.get(f"{BASE}/calls/{second_call_id}", headers=headers)
    assert second_call.json()["status"] == "queued"
    assert second_call.json()["attempt_number"] == 2

    calls_after_resume = await client.get(f"{BASE}/calls", headers=headers)
    assert len(calls_after_resume.json()) == 4
    async with AsyncSessionLocal() as db:
        summary = await dispatch_due_jobs(db)
        assert summary.dispatched >= 2
    recipients_calling = await client.get(
        f"{BASE}/campaigns/{campaign_id}/recipients", headers=headers
    )
    calling_by_phone = {r["phone"]: r for r in recipients_calling.json()}
    assert calling_by_phone["+919811111111"]["status"] == "calling"
    assert calling_by_phone["+919811111112"]["status"] == "calling"
    dispatched_call = await client.get(f"{BASE}/calls/{second_call_id}", headers=headers)
    provider_call_id = dispatched_call.json()["provider_call_id"]
    payload = json.dumps(
        {"provider_call_id": provider_call_id, "status": "completed", "sequence": 55},
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(SANDBOX_SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    webhook = await client.post(
        f"{BASE}/webhooks/sandbox?connection_id={ctx['connection']['id']}",
        content=payload,
        headers={"content-type": "application/json", "x-sandbox-signature": signature},
    )
    assert webhook.status_code == 200, webhook.text
    recipients_final = await client.get(
        f"{BASE}/campaigns/{campaign_id}/recipients", headers=headers
    )
    final_by_phone = {r["phone"]: r for r in recipients_final.json()}
    assert final_by_phone["+919811111111"]["status"] == "completed"
    assert final_by_phone["+919811111112"]["status"] == "calling"

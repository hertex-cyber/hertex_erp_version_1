from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.models import CallingCall, CallingCallAssessment

BASE = "/api/v1/ai-calling"
ENABLED_KEY = "features.module.ai_calling.enabled"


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


async def _draft_agent(client, headers: dict[str, str]) -> dict:
    response = await client.post(
        f"{BASE}/agents",
        headers=headers,
        json={
            "name": "UI API Agent",
            "config": {
                "business_name": "Hertex Industries",
                "identity_disclosure": "This is an AI assistant from Hertex Industries.",
                "calling_objective": "Confirm the enquiry",
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_crm_integration_settings_require_published_agent_and_are_tenant_scoped(client):
    tenant_a, _tenant_a_id = await _register_tenant(client, "crm-settings-a")
    tenant_b, _tenant_b_id = await _register_tenant(client, "crm-settings-b")
    await _enable(client, tenant_a)
    await _enable(client, tenant_b)

    initial = await client.get(f"{BASE}/integrations/crm", headers=tenant_a)
    assert initial.status_code == 200, initial.text
    assert initial.json() == {
        "enabled": False,
        "auto_dial_enabled": False,
        "agent_id": None,
    }

    missing_agent = await client.put(
        f"{BASE}/integrations/crm",
        headers=tenant_a,
        json={"enabled": True, "auto_dial_enabled": True, "agent_id": None},
    )
    assert missing_agent.status_code == 422, missing_agent.text
    still_disabled = await client.get(f"{BASE}/integrations/crm", headers=tenant_a)
    assert still_disabled.json()["enabled"] is False

    draft_agent = await _draft_agent(client, tenant_a)
    draft_only = await client.put(
        f"{BASE}/integrations/crm",
        headers=tenant_a,
        json={"agent_id": draft_agent["id"]},
    )
    assert draft_only.status_code == 422, draft_only.text

    published = await client.post(
        f"{BASE}/agents/{draft_agent['id']}/publish", headers=tenant_a, json={}
    )
    assert published.status_code == 200, published.text
    saved = await client.put(
        f"{BASE}/integrations/crm",
        headers=tenant_a,
        json={"enabled": True, "auto_dial_enabled": True, "agent_id": draft_agent["id"]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["enabled"] is True
    assert saved.json()["auto_dial_enabled"] is True
    assert saved.json()["agent_id"] == draft_agent["id"]

    tenant_b_settings = await client.get(f"{BASE}/integrations/crm", headers=tenant_b)
    assert tenant_b_settings.status_code == 200, tenant_b_settings.text
    assert tenant_b_settings.json()["enabled"] is False
    assert tenant_b_settings.json()["agent_id"] is None

    cross_tenant_agent = await client.put(
        f"{BASE}/integrations/crm",
        headers=tenant_b,
        json={"agent_id": draft_agent["id"]},
    )
    assert cross_tenant_agent.status_code == 422, cross_tenant_agent.text

    status_a = await client.get(f"{BASE}/status", headers=tenant_a)
    status_b = await client.get(f"{BASE}/status", headers=tenant_b)
    assert status_a.json()["mode"] == "crm_integrated"
    assert status_b.json()["mode"] == "standalone"

    audit = await client.get(f"{BASE}/audit-events", headers=tenant_a, params={"limit": 50})
    assert audit.status_code == 200, audit.text
    assert any(
        event["action"] == "integration.crm.settings_updated" for event in audit.json()
    )


@pytest.mark.asyncio
async def test_calling_usage_and_compliance_settings_are_tenant_scoped(client):
    tenant_a, tenant_a_id = await _register_tenant(client, "usage-a")
    tenant_b, _tenant_b_id = await _register_tenant(client, "usage-b")
    await _enable(client, tenant_a)
    await _enable(client, tenant_b)

    empty = await client.get(f"{BASE}/usage", headers=tenant_a, params={"days": 7})
    assert empty.status_code == 200, empty.text
    empty_body = empty.json()
    assert empty_body["tenant_id"] == str(tenant_a_id)
    assert empty_body["period_days"] == 7
    assert empty_body["total_calls"] == 0
    assert empty_body["connected_minutes"] == 0
    assert empty_body["by_agent"] == []

    agent = await _draft_agent(client, tenant_a)
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        call = CallingCall(
            tenant_id=tenant_a_id,
            agent_id=UUID(agent["id"]),
            agent_version_number=1,
            provider="sandbox",
            to_number="+919812345678",
            status="completed",
            answered_at=now,
            duration_seconds=120,
            created_at=now,
        )
        call.id = uuid4()
        db.add(call)
        await db.flush()
        assessment = CallingCallAssessment(
            tenant_id=tenant_a_id,
            call_id=call.id,
            status="needs_review",
            outcome="qualified",
            confidence=0.6,
            confidence_threshold=0.75,
            low_confidence=True,
            requires_human_review=True,
            created_at=now,
        )
        db.add(assessment)
        await db.commit()

    usage = await client.get(f"{BASE}/usage", headers=tenant_a, params={"days": 30})
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["total_calls"] == 1
    assert body["completed_calls"] == 1
    assert body["connected_calls"] == 1
    assert body["active_calls"] == 0
    assert body["total_duration_seconds"] == 120
    assert body["connected_minutes"] == 2.0
    assert body["average_duration_seconds"] == 120.0
    assert body["assessment_count"] == 1
    assert body["assessments_pending_review"] == 1
    assert body["assessments_reviewed"] == 0
    assert body["by_agent"][0]["agent_name"] == "UI API Agent"
    assert body["by_agent"][0]["calls"] == 1
    assert body["by_day"][0]["calls"] == 1

    other_usage = await client.get(f"{BASE}/usage", headers=tenant_b, params={"days": 30})
    assert other_usage.status_code == 200, other_usage.text
    assert other_usage.json()["total_calls"] == 0

    initial_settings = await client.get(f"{BASE}/settings/compliance", headers=tenant_a)
    assert initial_settings.status_code == 200, initial_settings.text
    assert initial_settings.json() == {
        "confidence_threshold": 0.75,
        "transcript_retention_days": 365,
    }

    updated = await client.put(
        f"{BASE}/settings/compliance",
        headers=tenant_a,
        json={"confidence_threshold": 0.9, "transcript_retention_days": 90},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "confidence_threshold": 0.9,
        "transcript_retention_days": 90,
    }

    other_settings = await client.get(f"{BASE}/settings/compliance", headers=tenant_b)
    assert other_settings.status_code == 200, other_settings.text
    assert other_settings.json() == {
        "confidence_threshold": 0.75,
        "transcript_retention_days": 365,
    }

    invalid = await client.put(
        f"{BASE}/settings/compliance",
        headers=tenant_a,
        json={"confidence_threshold": 1.5},
    )
    assert invalid.status_code == 422, invalid.text

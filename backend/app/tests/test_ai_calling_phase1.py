from uuid import UUID, uuid4

import pytest

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.service import record_calling_audit

BASE = "/api/v1/ai-calling"
ENABLED_KEY = "features.module.ai_calling.enabled"
CRM_ENABLED_KEY = "ai_calling.integration.crm.enabled"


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


async def _set_bool(client, headers: dict[str, str], key: str, value: bool = True) -> None:
    response = await client.put(
        f"/api/v1/settings/values/{key}",
        headers=headers,
        json={"value": value, "scope": "tenant"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["applied"] is True


@pytest.mark.asyncio
async def test_ai_calling_entitlement_is_tenant_scoped_and_works_standalone(client, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_LIVE_CALLS_ENABLED", False)
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", False)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    tenant_a, tenant_a_id = await _register_tenant(client, "calling-a")
    tenant_b, tenant_b_id = await _register_tenant(client, "calling-b")

    for headers in (tenant_a, tenant_b):
        denied = await client.get(f"{BASE}/status", headers=headers)
        assert denied.status_code == 403, denied.text
        assert "not enabled" in denied.json()["detail"]

    await _set_bool(client, tenant_a, ENABLED_KEY)

    status_a = await client.get(f"{BASE}/status", headers=tenant_a)
    assert status_a.status_code == 200, status_a.text
    assert status_a.json() == {
        "module": "ai_calling",
        "tenant_id": str(tenant_a_id),
        "enabled": True,
        "crm_integration_enabled": False,
        "mode": "standalone",
        "live_calling_enabled": False,
        "live_calling_blockers": [
            "Live calls are disabled by the deployment operator",
            "The voice runtime has not passed privacy and compliance approval",
            "Add a Gemini Live API key in AI Calling settings",
        ],
    }

    still_denied = await client.get(f"{BASE}/status", headers=tenant_b)
    assert still_denied.status_code == 403, still_denied.text

    await _set_bool(client, tenant_a, CRM_ENABLED_KEY)
    integrated = await client.get(f"{BASE}/status", headers=tenant_a)
    assert integrated.status_code == 200, integrated.text
    assert integrated.json()["crm_integration_enabled"] is True
    assert integrated.json()["mode"] == "crm_integrated"

    await _set_bool(client, tenant_b, ENABLED_KEY)
    status_b = await client.get(f"{BASE}/status", headers=tenant_b)
    assert status_b.status_code == 200, status_b.text
    assert status_b.json()["tenant_id"] == str(tenant_b_id)
    assert status_b.json()["crm_integration_enabled"] is False
    assert status_b.json()["mode"] == "standalone"

    perms_a = await client.get("/api/v1/auth/permissions", headers=tenant_a)
    perms_b = await client.get("/api/v1/auth/permissions", headers=tenant_b)
    assert perms_a.json()["feature_flags"][ENABLED_KEY] is True
    assert perms_b.json()["feature_flags"][ENABLED_KEY] is True
    assert "ai_calling.setting.read" in perms_a.json()["permissions"]


@pytest.mark.asyncio
async def test_ai_calling_audit_events_are_tenant_isolated(client):
    tenant_a, tenant_a_id = await _register_tenant(client, "audit-a")
    tenant_b, tenant_b_id = await _register_tenant(client, "audit-b")
    await _set_bool(client, tenant_a, ENABLED_KEY)
    await _set_bool(client, tenant_b, ENABLED_KEY)

    marker = uuid4().hex
    async with AsyncSessionLocal() as db:
        event_a = await record_calling_audit(
            db,
            tenant_id=tenant_a_id,
            action="phase1.audit",
            entity_type="module",
            payload={"marker": marker, "tenant": "a"},
        )
        event_b = await record_calling_audit(
            db,
            tenant_id=tenant_b_id,
            action="phase1.audit",
            entity_type="module",
            payload={"marker": marker, "tenant": "b"},
        )
        await db.commit()
        event_a_id = str(event_a.id)
        event_b_id = str(event_b.id)

    events_a = await client.get(f"{BASE}/audit-events", headers=tenant_a)
    assert events_a.status_code == 200, events_a.text
    assert [item["id"] for item in events_a.json()] == [event_a_id]
    assert events_a.json()[0]["tenant_id"] == str(tenant_a_id)
    assert events_a.json()[0]["payload"]["tenant"] == "a"

    events_b = await client.get(f"{BASE}/audit-events", headers=tenant_b)
    assert events_b.status_code == 200, events_b.text
    assert [item["id"] for item in events_b.json()] == [event_b_id]
    assert events_b.json()[0]["tenant_id"] == str(tenant_b_id)
    assert events_b.json()[0]["payload"]["tenant"] == "b"

from uuid import UUID, uuid4

import pytest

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


def _agent_payload(name: str = "Lead Qualification Agent") -> dict:
    return {
        "name": name,
        "description": "Calls inbound leads and captures qualification data",
        "config": {
            "business_name": "Hertex Industries",
            "identity_disclosure": "This is an AI assistant calling from Hertex Industries.",
            "primary_language": "en",
            "languages": ["en", "hi"],
            "voice": "warm-female",
            "system_instructions": "Qualify the lead politely and never invent prices.",
            "calling_objective": "Qualify the enquiry and schedule a callback",
            "questions": [
                {
                    "key": "requirement",
                    "prompt": "What product are you looking for?",
                    "required": True,
                },
                {
                    "key": "timeline",
                    "prompt": "When do you need delivery?",
                    "field_type": "choice",
                    "choices": ["immediate", "30_days", "90_days"],
                },
            ],
            "required_data_fields": ["requirement", "timeline"],
            "knowledge_base": [
                {"title": "Product catalogue", "content": "Fabric and garment categories."}
            ],
            "objection_handling": [
                {"objection": "Too expensive", "response": "We can share volume pricing."}
            ],
            "human_handoff": {
                "enabled": True,
                "triggers": ["requested_human"],
                "destination_phone": "+919876543210",
            },
            "max_call_duration_seconds": 240,
            "silence_timeout_seconds": 10,
            "recording": {"enabled": False, "consent_message": ""},
            "compliance": {
                "consent_required": True,
                "calling_hours_start": "09:00",
                "calling_hours_end": "20:00",
                "timezone": "Asia/Kolkata",
            },
        },
    }


@pytest.mark.asyncio
async def test_agent_builder_versioning_publish_rollback_and_test_call(client):
    tenant, _ = await _register_tenant(client, "agent-builder")
    await _enable(client, tenant)

    created = await client.post(f"{BASE}/agents", headers=tenant, json=_agent_payload())
    assert created.status_code == 201, created.text
    agent = created.json()
    agent_id = agent["id"]
    assert agent["status"] == "draft"
    assert agent["latest_version_number"] == 1
    assert agent["draft_version_number"] == 1
    assert agent["published_version_number"] is None
    assert agent["published_version"] is None
    assert agent["draft_version"]["config"]["max_call_duration_seconds"] == 240
    assert agent["draft_version"]["config"]["questions"][0]["key"] == "requirement"

    patched = await client.patch(
        f"{BASE}/agents/{agent_id}",
        headers=tenant,
        json={
            "name": "Lead Qualification Agent Updated",
            "config": {**_agent_payload()["config"], "voice": "calm-male"},
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["draft_version_number"] == 1
    assert patched.json()["draft_version"]["config"]["voice"] == "calm-male"

    version_two = await client.post(
        f"{BASE}/agents/{agent_id}/versions",
        headers=tenant,
        json={
            "config": {
                **_agent_payload()["config"],
                "voice": "calm-male",
                "calling_objective": "Confirm appointment and answer product questions",
            },
            "notes": "Appointment confirmation variant",
        },
    )
    assert version_two.status_code == 201, version_two.text
    assert version_two.json()["version_number"] == 2
    assert version_two.json()["status"] == "draft"

    versions = await client.get(f"{BASE}/agents/{agent_id}/versions", headers=tenant)
    assert versions.status_code == 200, versions.text
    assert [(item["version_number"], item["status"]) for item in versions.json()] == [
        (2, "draft"),
        (1, "archived"),
    ]

    published = await client.post(
        f"{BASE}/agents/{agent_id}/publish",
        headers=tenant,
        json={"notes": "Publish appointment variant"},
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "active"
    assert published.json()["published_version_number"] == 2
    assert published.json()["draft_version_number"] is None
    assert published.json()["published_version"]["status"] == "published"
    assert (
        published.json()["published_version"]["config"]["calling_objective"]
        == "Confirm appointment and answer product questions"
    )

    version_one = await client.get(
        f"{BASE}/agents/{agent_id}/versions/1", headers=tenant
    )
    assert version_one.status_code == 200, version_one.text
    assert version_one.json()["status"] == "archived"
    rollback_unpublished = await client.post(
        f"{BASE}/agents/{agent_id}/rollback",
        headers=tenant,
        json={"version_number": 1, "reason": "Trying an unpublished version"},
    )
    assert rollback_unpublished.status_code == 422, rollback_unpublished.text

    patched_after_publish = await client.patch(
        f"{BASE}/agents/{agent_id}",
        headers=tenant,
        json={
            "config": {
                **_agent_payload()["config"],
                "voice": "calm-male",
                "max_call_duration_seconds": 330,
            }
        },
    )
    assert patched_after_publish.status_code == 200, patched_after_publish.text
    assert patched_after_publish.json()["published_version_number"] == 2
    assert patched_after_publish.json()["draft_version_number"] == 3
    assert (
        patched_after_publish.json()["published_version"]["config"][
            "max_call_duration_seconds"
        ]
        == 240
    )
    assert (
        patched_after_publish.json()["draft_version"]["config"][
            "max_call_duration_seconds"
        ]
        == 330
    )

    published_three = await client.post(
        f"{BASE}/agents/{agent_id}/publish", headers=tenant, json={}
    )
    assert published_three.status_code == 200, published_three.text
    assert published_three.json()["published_version_number"] == 3
    archived_two = await client.get(
        f"{BASE}/agents/{agent_id}/versions/2", headers=tenant
    )
    assert archived_two.status_code == 200
    assert archived_two.json()["status"] == "archived"
    assert archived_two.json()["config"]["max_call_duration_seconds"] == 240

    rolled_back = await client.post(
        f"{BASE}/agents/{agent_id}/rollback",
        headers=tenant,
        json={"version_number": 2, "reason": "Emergency rollback to approved copy"},
    )
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["published_version_number"] == 2
    assert rolled_back.json()["published_version"]["config"]["voice"] == "calm-male"
    assert rolled_back.json()["published_version"]["status"] == "published"

    test_call = await client.post(
        f"{BASE}/agents/{agent_id}/test-call",
        headers=tenant,
        json={"destination_phone": "+919812345678", "version_number": 2, "dry_run": True},
    )
    assert test_call.status_code == 200, test_call.text
    assert test_call.json()["status"] == "ready"
    assert test_call.json()["version_number"] == 2
    assert test_call.json()["version_status"] == "published"
    assert test_call.json()["dry_run"] is True
    assert test_call.json()["configuration_summary"]["max_call_duration_seconds"] == 240

    audit = await client.get(f"{BASE}/audit-events", headers=tenant)
    assert audit.status_code == 200, audit.text
    actions = [item["action"] for item in audit.json()]
    assert "agent.created" in actions
    assert "agent.version.created" in actions
    assert "agent.published" in actions
    assert "agent.rolled_back" in actions
    assert "agent.test_call.ready" in actions


@pytest.mark.asyncio
async def test_agent_builder_tenant_isolation_crud_and_validation(client):
    tenant_a, _ = await _register_tenant(client, "agent-tenant-a")
    tenant_b, _ = await _register_tenant(client, "agent-tenant-b")
    await _enable(client, tenant_a)
    await _enable(client, tenant_b)

    created_a = await client.post(
        f"{BASE}/agents", headers=tenant_a, json=_agent_payload("Tenant A Agent")
    )
    assert created_a.status_code == 201, created_a.text
    agent_a_id = created_a.json()["id"]

    denied_b = await client.get(f"{BASE}/agents/{agent_a_id}", headers=tenant_b)
    assert denied_b.status_code == 404, denied_b.text
    list_b = await client.get(f"{BASE}/agents", headers=tenant_b)
    assert list_b.status_code == 200, list_b.text
    assert list_b.json() == []
    versions_b = await client.get(
        f"{BASE}/agents/{agent_a_id}/versions", headers=tenant_b
    )
    assert versions_b.status_code == 404, versions_b.text

    created_b = await client.post(
        f"{BASE}/agents", headers=tenant_b, json=_agent_payload("Tenant A Agent")
    )
    assert created_b.status_code == 201, created_b.text
    assert created_b.json()["id"] != agent_a_id
    assert created_b.json()["tenant_id"] != created_a.json()["tenant_id"]

    deleted = await client.delete(
        f"{BASE}/agents/{created_b.json()['id']}", headers=tenant_b
    )
    assert deleted.status_code == 204, deleted.text
    missing = await client.get(
        f"{BASE}/agents/{created_b.json()['id']}", headers=tenant_b
    )
    assert missing.status_code == 404, missing.text

    invalid_config = _agent_payload()
    invalid_config["config"]["max_call_duration_seconds"] = 5
    invalid = await client.post(f"{BASE}/agents", headers=tenant_a, json=invalid_config)
    assert invalid.status_code == 422, invalid.text

    unknown_field = _agent_payload()
    unknown_field["config"]["unexpected_setting"] = "nope"
    rejected = await client.post(f"{BASE}/agents", headers=tenant_a, json=unknown_field)
    assert rejected.status_code == 422, rejected.text

    invalid_phone = await client.post(
        f"{BASE}/agents/{agent_a_id}/test-call",
        headers=tenant_a,
        json={"destination_phone": "123"},
    )
    assert invalid_phone.status_code == 422, invalid_phone.text

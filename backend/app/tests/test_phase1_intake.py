from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import Lead, LeadIntakeEvent, LeadTouchpoint


@pytest.mark.asyncio
async def test_canonical_intake_is_idempotent_by_provider_event(client, auth):
    event_id = f"evt-{uuid4().hex}"
    payload = {
        "version": "1.0",
        "provider": "website",
        "source": "landing_page",
        "external_event_id": event_id,
        "name": "Idempotent Lead",
        "email": f"{event_id}@example.com",
        "phone": f"9191{uuid4().int % 10**8:08d}",
        "utm_source": "google",
        "utm_campaign": "winter",
    }
    first = await client.post("/api/v1/crm/intake/leads", headers=auth, json=payload)
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["created"] is True
    assert first_body["duplicate"] is False

    second = await client.post("/api/v1/crm/intake/leads", headers=auth, json=payload)
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["created"] is False
    assert second_body["duplicate"] is True
    assert second_body["lead"]["id"] == first_body["lead"]["id"]
    assert second_body["intake_event_id"] == first_body["intake_event_id"]

    async with AsyncSessionLocal() as db:
        count = await db.scalar(
            select(func.count(LeadIntakeEvent.id)).where(
                LeadIntakeEvent.external_event_id == event_id
            )
        )
        assert count == 1


@pytest.mark.asyncio
async def test_manual_intake_deduplicates_and_preserves_first_touch(client, auth):
    marker = uuid4().hex[:8]
    email = f"FirstTouch-{marker}@Example.com"
    phone = f"+91 98{marker[:6]} 0001"
    first = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": "First Touch",
            "email": email,
            "phone": phone,
            "source": "manual",
            "utm_source": "referral",
            "utm_campaign": "launch",
        },
    )
    assert first.status_code == 201, first.text
    lead_id = first.json()["id"]
    assert first.json()["email"] == email.lower()

    second = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": "First Touch",
            "email": email.upper(),
            "phone": f"91{marker[:6]}0001",
            "source": "manual",
            "utm_source": "newsletter",
            "utm_campaign": "retarget",
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["id"] == lead_id

    touchpoints = await client.get(
        f"/api/v1/crm/leads/{lead_id}/touchpoints", headers=auth
    )
    assert touchpoints.status_code == 200, touchpoints.text
    rows = touchpoints.json()["items"]
    assert len(rows) == 2
    assert rows[0]["first_touch"] is True
    assert rows[0]["source"] == "manual"
    assert rows[1]["first_touch"] is False
    assert rows[1]["campaign"] == "retarget"


@pytest.mark.asyncio
async def test_same_phone_is_isolated_across_tenants(client, auth):
    marker = uuid4().hex
    phone = f"9193{uuid4().int % 10**8:08d}"
    admin_lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": "Admin Tenant", "phone": phone},
    )
    assert admin_lead.status_code == 201, admin_lead.text

    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"intake-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Other Tenant User",
            "tenant_name": f"Intake Tenant {marker}",
        },
    )
    assert registered.status_code == 201, registered.text
    other_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    other_lead = await client.post(
        "/api/v1/crm/leads",
        headers=other_auth,
        json={"name": "Other Tenant", "phone": phone},
    )
    assert other_lead.status_code == 201, other_lead.text
    assert other_lead.json()["id"] != admin_lead.json()["id"]


@pytest.mark.asyncio
async def test_public_form_token_origin_honeypot_and_rate_limit(client, auth):
    form = await client.post(
        "/api/v1/crm/intake/forms",
        headers=auth,
        json={
            "name": f"Website Form {uuid4().hex[:6]}",
            "source": "website",
            "settings": {
                "allowed_origins": ["https://forms.example"],
                "rate_limit_per_minute": 1,
            },
        },
    )
    assert form.status_code == 201, form.text
    token = form.json()["token"]

    wrong_origin = await client.post(
        f"/api/v1/crm/intake/public/{token}",
        headers={"Origin": "https://evil.example"},
        json={"provider": "website", "name": "Blocked", "email": "blocked@example.com"},
    )
    assert wrong_origin.status_code == 403

    honeypot = await client.post(
        f"/api/v1/crm/intake/public/{token}",
        headers={"Origin": "https://forms.example"},
        json={
            "provider": "website",
            "name": "Bot",
            "email": "bot@example.com",
            "honeypot": "filled",
        },
    )
    assert honeypot.status_code == 422

    valid = await client.post(
        f"/api/v1/crm/intake/public/{token}",
        headers={"Origin": "https://forms.example"},
        json={
            "provider": "website",
            "source": "website",
            "name": "Public Lead",
            "email": f"public-{uuid4().hex}@example.com",
            "phone": f"9194{uuid4().int % 10**8:08d}",
            "landing_page": "/campaign",
        },
    )
    assert valid.status_code == 201, valid.text
    assert valid.json()["created"] is True

    limited = await client.post(
        f"/api/v1/crm/intake/public/{token}",
        headers={"Origin": "https://forms.example"},
        json={
            "provider": "website",
            "name": "Second Public Lead",
            "email": f"public-{uuid4().hex}@example.com",
        },
    )
    assert limited.status_code == 429


@pytest.mark.asyncio
async def test_import_preview_duplicate_report_and_commit(client, auth):
    marker = uuid4().hex[:8]
    existing = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": "Existing Import Lead",
            "email": f"existing-{marker}@example.com",
            "phone": f"9195{uuid4().int % 10**8:08d}",
        },
    )
    assert existing.status_code == 201, existing.text
    existing_id = existing.json()["id"]

    batch_key = f"import-{uuid4().hex}"
    payload = {
        "filename": "leads.csv",
        "idempotency_key": batch_key,
        "rows": [
            {
                "name": "Imported New",
                "email": f"new-{marker}@example.com",
                "phone": f"9196{uuid4().int % 10**8:08d}",
                "utm_source": "csv",
            },
            {
                "name": "Duplicate Existing",
                "email": f"existing-{marker}@example.com",
            },
            {
                "name": "Duplicate In File",
                "email": f"new-{marker}@example.com",
            },
            {"name": ""},
        ],
    }
    preview = await client.post(
        "/api/v1/crm/intake/import/preview", headers=auth, json=payload
    )
    assert preview.status_code == 201, preview.text
    body = preview.json()
    assert body["row_count"] == 4
    assert body["invalid_count"] == 1
    assert body["duplicate_count"] == 2
    assert body["valid_count"] == 1
    statuses = [row["status"] for row in body["rows"]]
    assert statuses == ["valid", "duplicate", "duplicate", "invalid"]
    assert body["rows"][1]["duplicate_lead_id"] == existing_id

    repeat = await client.post(
        "/api/v1/crm/intake/import/preview", headers=auth, json=payload
    )
    assert repeat.status_code == 201
    assert repeat.json()["batch_id"] == body["batch_id"]

    committed = await client.post(
        "/api/v1/crm/intake/import/commit",
        headers=auth,
        json={"batch_id": body["batch_id"]},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["status"] == "committed"
    assert committed.json()["committed_count"] == 3

    repeated_commit = await client.post(
        "/api/v1/crm/intake/import/commit",
        headers=auth,
        json={"batch_id": body["batch_id"]},
    )
    assert repeated_commit.status_code == 200
    assert repeated_commit.json()["committed_count"] == 3

    async with AsyncSessionLocal() as db:
        imported = await db.scalar(
            select(Lead).where(Lead.email == f"new-{marker}@example.com")
        )
        assert imported is not None
        touchpoints = await db.scalar(
            select(func.count(LeadTouchpoint.id)).where(LeadTouchpoint.lead_id == imported.id)
        )
        assert touchpoints == 2

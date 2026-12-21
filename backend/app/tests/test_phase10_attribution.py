from uuid import uuid4

import pytest

BASE = "/api/v1/crm"


async def _register_tenant(client) -> dict[str, str]:
    marker = uuid4().hex
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"attribution-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Attribution Owner",
            "tenant_name": f"Attribution Tenant {marker}",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_attribution_spend_conversion_deduplication_and_models(client):
    auth = await _register_tenant(client)
    lead = await client.post(
        f"{BASE}/leads",
        headers=auth,
        json={
            "name": "Attribution Lead",
            "email": f"attribution-{uuid4().hex}@example.com",
            "source": "meta_lead_ads",
            "utm_campaign": "summer-campaign",
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    spend_payload = {
        "campaign_ref": "summer-campaign",
        "provider": "meta",
        "currency": "INR",
        "period_start": "2026-12-01",
        "period_end": "2026-12-31",
        "amount": "1000.00",
        "idempotency_key": f"spend-{uuid4().hex}",
    }
    spend = await client.post(
        f"{BASE}/attribution/spend",
        headers=auth,
        json=spend_payload,
    )
    assert spend.status_code == 201, spend.text
    duplicate = await client.post(
        f"{BASE}/attribution/spend",
        headers=auth,
        json=spend_payload,
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == spend.json()["id"]

    spend_rows = await client.get(
        f"{BASE}/attribution/spend",
        headers=auth,
        params={"campaign_ref": "summer-campaign"},
    )
    assert spend_rows.status_code == 200
    assert len(spend_rows.json()) == 1

    conversion_payload = {
        "lead_id": lead_id,
        "event_type": "invoice_paid",
        "amount": "2500.00",
        "gross_profit": "1800.00",
        "currency": "INR",
        "idempotency_key": f"conversion-{uuid4().hex}",
    }
    conversion = await client.post(
        f"{BASE}/attribution/conversions",
        headers=auth,
        json=conversion_payload,
    )
    assert conversion.status_code == 201, conversion.text
    conversion_duplicate = await client.post(
        f"{BASE}/attribution/conversions",
        headers=auth,
        json=conversion_payload,
    )
    assert conversion_duplicate.status_code == 201
    assert conversion_duplicate.json()["id"] == conversion.json()["id"]

    report = await client.get(
        f"{BASE}/attribution/report",
        headers=auth,
        params={"model": "linear"},
    )
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["model"] == "linear"
    assert body["model_version"] == "attribution-v1"
    assert body["traceable_conversions"] == 1
    assert body["total_spend"] == 1000.0
    assert body["attributed_gross_profit"] == 1800.0

    operations = await client.get(f"{BASE}/operations/health", headers=auth)
    assert operations.status_code == 200, operations.text

    last_touch = await client.get(
        f"{BASE}/attribution/report",
        headers=auth,
        params={"model": "last_touch"},
    )
    assert last_touch.status_code == 200
    unsupported = await client.get(
        f"{BASE}/attribution/report",
        headers=auth,
        params={"model": "made_up"},
    )
    assert unsupported.status_code == 422

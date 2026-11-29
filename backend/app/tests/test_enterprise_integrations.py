import hashlib
import hmac
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.exceptions import ValidationError, register_exception_handlers
from app.db.session import AsyncSessionLocal
from app.modules.identity.models import User
from app.modules.integrations.enterprise_router import router as enterprise_router
from app.modules.integrations.enterprise_router import webhook_router as webhook_router
from app.modules.integrations.external_adapters import SapAdapter
from app.modules.integrations.external_router import router as external_router
from app.modules.integrations.models import ChannelBinding, WebhookEvent
from app.modules.integrations.service import record_webhook_event


@pytest_asyncio.fixture
async def enterprise_client(auth):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(external_router, prefix="/api/v1")
    app.include_router(enterprise_router, prefix="/api/v1")
    app.include_router(webhook_router, prefix="/api/v1")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://hertex.test"
    ) as async_client:
        yield async_client, auth


async def _tenant_id() -> object:
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert user is not None
        return user.tenant_id


async def _bind(provider: str, external_ref: str) -> None:
    async with AsyncSessionLocal() as db:
        db.add(
            ChannelBinding(
                tenant_id=await _tenant_id(),
                provider=provider,
                external_ref=external_ref,
                label=f"{provider} test binding",
                metadata_json={},
            )
        )
        await db.commit()


@pytest.mark.asyncio
async def test_enterprise_providers_are_registered_and_safe_by_default(enterprise_client):
    client, auth = enterprise_client

    response = await client.get("/api/v1/integrations/external/providers", headers=auth)
    assert response.status_code == 200, response.text
    providers = {item["provider"]: item for item in response.json()}

    assert providers["zoho_books"]["required_fields"] == [
        "client_id",
        "client_secret",
        "refresh_token",
        "organization_id",
        "data_center",
        "webhook_secret",
    ]
    assert providers["zoho_inventory"]["label"] == "Zoho Inventory"
    assert providers["sap_s4hana"]["required_fields"] == [
        "base_url",
        "token_url",
        "client_id",
        "client_secret",
        "webhook_secret",
    ]
    assert all(
        providers[key]["adapter_mode"] == "live_http"
        and providers[key]["live_calls_enabled"] is False
        for key in ("zoho_books", "zoho_inventory", "sap_s4hana")
    )

    check = await client.post(
        "/api/v1/integrations/external/providers/sap_s4hana/test-connection",
        headers=auth,
    )
    assert check.status_code == 200, check.text
    assert check.json()["status"] == "degraded_simulated"


@pytest.mark.asyncio
async def test_simulated_sync_is_idempotent_and_stores_reconciliation_records(enterprise_client):
    client, auth = enterprise_client
    marker = uuid4().hex[:8]
    credentials = {
        "client_id": f"zoho-client-{marker}",
        "client_secret": f"zoho-secret-{marker}",
        "refresh_token": f"zoho-refresh-{marker}",
        "organization_id": f"org-{marker}",
        "data_center": "com",
        "webhook_secret": f"zoho-webhook-{marker}",
    }
    stored = await client.put(
        "/api/v1/integrations/external/providers/zoho_books/credentials",
        headers=auth,
        json={"credentials": credentials, "reason": "enterprise sync test"},
    )
    assert stored.status_code == 200, stored.text

    payload = {
        "provider": "zoho_books",
        "operation": "contacts",
        "max_records": 10,
        "idempotency_key": f"sync-{marker}",
    }
    first = await client.post("/api/v1/integrations/enterprise/sync", headers=auth, json=payload)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["status"] == "completed"
    assert first_body["records_processed"] == 1
    assert first_body["records_created"] == 1

    second = await client.post("/api/v1/integrations/enterprise/sync", headers=auth, json=payload)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first_body["id"]
    assert second.json()["records_created"] == 1

    records = await client.get(
        "/api/v1/integrations/enterprise/records",
        headers=auth,
        params={"provider": "zoho_books", "external_type": "contacts"},
    )
    assert records.status_code == 200, records.text
    assert len(records.json()) == 1

    reconciliation = await client.get(
        "/api/v1/integrations/enterprise/reconciliation", headers=auth
    )
    assert reconciliation.status_code == 200, reconciliation.text
    assert reconciliation.json()["total_records"] >= 1

    runs = await client.get(
        "/api/v1/integrations/enterprise/sync-runs", headers=auth
    )
    assert runs.status_code == 200, runs.text
    assert any(run["id"] == first_body["id"] for run in runs.json())


@pytest.mark.asyncio
async def test_zoho_webhook_requires_token_and_deduplicates(enterprise_client):
    client, auth = enterprise_client
    marker = uuid4().hex[:8]
    organization_id = f"org-wh-{marker}"
    token = f"zoho-token-{marker}"
    await _bind("zoho_books", organization_id)
    stored = await client.put(
        "/api/v1/integrations/external/providers/zoho_books/credentials",
        headers=auth,
        json={"credentials": {"webhook_secret": token}},
    )
    assert stored.status_code == 200, stored.text

    body = {
        "event_id": f"evt-{marker}",
        "event_type": "invoice.created",
        "organization_id": organization_id,
    }
    rejected = await client.post(
        "/api/v1/integrations/zoho/webhook",
        json=body,
        headers={"X-Hertex-Webhook-Token": "wrong"},
    )
    assert rejected.status_code == 403

    accepted = await client.post(
        "/api/v1/integrations/zoho/webhook",
        json=body,
        headers={"X-Hertex-Webhook-Token": token},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["received"] == 1

    duplicate = await client.post(
        "/api/v1/integrations/zoho/webhook",
        json=body,
        headers={"X-Hertex-Webhook-Token": token},
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["duplicates"] == 1

    async with AsyncSessionLocal() as db:
        events = (
            await db.scalars(
                select(WebhookEvent).where(WebhookEvent.external_event_id == body["event_id"])
            )
        ).all()
    assert len(events) == 1


@pytest.mark.asyncio
async def test_sap_webhook_requires_hmac_and_accepts_signed_payload(enterprise_client):
    client, auth = enterprise_client
    marker = uuid4().hex[:8]
    company_code = f"CC{marker[:4]}"
    secret = f"sap-webhook-{marker}"
    await _bind("sap_s4hana", company_code)
    stored = await client.put(
        "/api/v1/integrations/external/providers/sap_s4hana/credentials",
        headers=auth,
        json={"credentials": {"webhook_secret": secret}},
    )
    assert stored.status_code == 200, stored.text

    body = {
        "id": f"sap-evt-{marker}",
        "type": "sap.s4.beh.businesspartner.v1.BusinessPartner.Created.v1",
        "companyCode": company_code,
    }
    raw = json.dumps(body, separators=(",", ":")).encode()
    timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()

    rejected = await client.post(
        "/api/v1/integrations/sap/webhook",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hertex-Timestamp": timestamp,
            "X-Hertex-Signature": "sha256=bad",
        },
    )
    assert rejected.status_code == 403

    accepted = await client.post(
        "/api/v1/integrations/sap/webhook",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hertex-Timestamp": timestamp,
            "X-Hertex-Signature": signature,
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["provider"] == "sap_s4hana"
    assert accepted.json()["received"] == 1


@pytest.mark.asyncio
async def test_webhook_deduplication_is_tenant_scoped():
    tenant_a = uuid4()
    tenant_b = uuid4()
    event_id = f"shared-{uuid4().hex[:8]}"

    async with AsyncSessionLocal() as db:
        for tenant_id in (tenant_a, tenant_b):
            event = await record_webhook_event(
                db,
                tenant_id=tenant_id,
                provider="zoho_books",
                event_type="invoice.created",
                external_event_id=event_id,
                payload={"event_id": event_id},
                signature_valid=True,
            )
            assert event is not None
        await db.commit()

    async with AsyncSessionLocal() as db:
        count = await db.scalar(
            select(func.count(WebhookEvent.id)).where(
                WebhookEvent.external_event_id == event_id
            )
        )
    assert count == 2


@pytest.mark.asyncio
async def test_sap_adapter_rejects_private_configuration():
    with pytest.raises(ValidationError):
        SapAdapter(
            provider="sap_s4hana",
            required_fields=("base_url",),
            credentials={"base_url": "http://localhost:50000"},
        )
    with pytest.raises(ValidationError):
        SapAdapter(
            provider="sap_s4hana",
            required_fields=("base_url",),
            credentials={"base_url": "https://169.254.169.254"},
        )

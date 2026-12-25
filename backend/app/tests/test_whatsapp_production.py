from uuid import uuid4

import httpx
import pytest

from app.modules.integrations.adapters import DeliveryResult, WhatsAppCloudAdapter


def _mock_adapter(handler):
    return WhatsAppCloudAdapter(
        token="EAAG-production-test",
        phone_number_id="pn-production",
        api_base="https://graph.test",
        api_version="v23.0",
        simulated=False,
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_whatsapp_adapter_success_payload_and_retry_contract():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if "retry" in str(request.url):
            return httpx.Response(429, json={"error": {"message": "Rate limited", "code": 131056}}, headers={"retry-after": "12"})
        return httpx.Response(200, json={"messages": [{"id": "wamid.production.ok"}]})

    adapter = _mock_adapter(handler)
    result = await adapter.send_template(
        to="919900000001",
        name="order_ready",
        language="en_US",
        components=[{"type": "body", "parameters": [{"type": "text", "text": "Asha"}]}],
    )
    assert result == DeliveryResult(
        status="sent",
        external_id="wamid.production.ok",
        detail="Delivered to WhatsApp Cloud API",
    )
    assert len(requests) == 1
    sent = requests[0]
    assert str(sent.url) == "https://graph.test/v23.0/pn-production/messages"
    assert sent.headers["authorization"] == "Bearer EAAG-production-test"
    body = sent.read().decode()
    assert '"messaging_product":"whatsapp"' in body
    assert '"name":"order_ready"' in body
    assert '"to":"919900000001"' in body
    assert "Asha" in body


@pytest.mark.asyncio
async def test_whatsapp_adapter_maps_429_and_graph_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(400, json={"error": {"message": "Invalid token", "code": 190}})
        return httpx.Response(429, json={"error": {"message": "Rate limited", "code": 131056}}, headers={"retry-after": "12.7"})

    adapter = _mock_adapter(handler)
    result = await adapter.send(template="order_ready", to="919900000001")
    assert result.status == "failed"
    assert result.retryable is True
    assert result.retry_after_seconds == 12
    assert result.error_code == "131056"
    assert adapter.last_error_code == "131056"
    assert adapter.last_retryable is True

    with pytest.raises(RuntimeError, match="Invalid token"):
        await adapter.graph_request("GET", "waba-id/message_templates")


@pytest.mark.asyncio
async def test_whatsapp_adapter_network_failure_is_retryable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    adapter = _mock_adapter(handler)
    result = await adapter.send_template(to="919900000001", name="order_ready")
    assert result.status == "failed"
    assert result.error_code == "network_error"
    assert result.retryable is True
    assert result.retry_after_seconds is None


@pytest.mark.asyncio
async def test_readiness_endpoint_reports_database_and_redis(client):
    response = await client.get("/health/ready")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["redis"] in {"ok", "unavailable"}
    assert body["version"]


@pytest.mark.asyncio
async def test_readiness_fails_when_required_redis_is_down(client, monkeypatch):
    from app.core.config import settings
    import redis.asyncio as redis_asyncio

    monkeypatch.setattr(settings, "READINESS_REQUIRE_REDIS", True)
    def unavailable(*args, **kwargs):
        raise ConnectionError("redis down")
    monkeypatch.setattr(redis_asyncio, "from_url", unavailable)
    response = await client.get("/health/ready")
    assert response.status_code == 503, response.text
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["redis"] == "error"


@pytest.mark.asyncio
async def test_marketing_worker_is_registered_and_dispatches_both_sweeps(monkeypatch):
    from app.tasks import marketing_sweeps
    from app.workers.celery_app import celery_app

    assert "hertex.marketing.dispatch" in celery_app.tasks
    assert celery_app.conf.beat_schedule["marketing-campaign-dispatch"]["task"] == "hertex.marketing.dispatch"

    calls = []

    async def fake_launch(db):
        calls.append("launch")

    async def fake_process(db):
        calls.append("process")
        return {"campaigns": 1, "processed": 2, "sent": 2}

    monkeypatch.setattr(marketing_sweeps, "launch_due_campaigns", fake_launch)
    monkeypatch.setattr(marketing_sweeps, "process_due_campaigns", fake_process)
    result = await marketing_sweeps._run_dispatch()
    assert calls == ["launch", "process"]
    assert result["sent"] == 2


@pytest.mark.asyncio
async def test_whatsapp_manual_account_bindings_prevent_cross_tenant_connect_and_resolve_webhook(
    client, auth, monkeypatch
):
    import hashlib
    import hmac
    import json

    from sqlalchemy import select

    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.modules.integrations.models import WhatsAppAccount
    from app.modules.integrations.service import resolve_tenant_id

    marker = uuid4().hex[:10]
    phone_number_id = f"pn-prod-{marker}"
    waba_id = f"waba-prod-{marker}"
    connected = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=auth,
        json={
            "phone_number_id": phone_number_id,
            "waba_id": waba_id,
            "display_phone_number": "+91 90000 00003",
            "verified_name": f"Production {marker[:4]}",
            "access_token": "EAAG-production-binding-token",
            "is_default": True,
        },
    )
    assert connected.status_code == 201, connected.text
    account_id = connected.json()["id"]

    async with AsyncSessionLocal() as db:
        account_row = await db.scalar(
            select(WhatsAppAccount).where(WhatsAppAccount.phone_number_id == phone_number_id)
        )
        assert account_row is not None
        tenant_id = account_row.tenant_id
        assert await resolve_tenant_id(db, "whatsapp", phone_number_id) == tenant_id
        assert await resolve_tenant_id(db, "whatsapp_waba", waba_id) == tenant_id

    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"binding-other-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Other Binding User",
            "tenant_name": f"Other Binding Tenant {marker}",
        },
    )
    assert registered.status_code == 201, registered.text
    other = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    duplicate = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=other,
        json={
            "phone_number_id": phone_number_id,
            "waba_id": waba_id,
            "display_phone_number": "+91 90000 00003",
            "verified_name": "Cross Tenant Attempt",
            "access_token": "EAAG-other-tenant-secret",
            "is_default": True,
        },
    )
    assert duplicate.status_code == 409, duplicate.text

    phone = f"9197{uuid4().int % 10**8:08d}"
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": f"Production Webhook Lead {marker}", "phone": phone, "whatsapp_opt_in": True},
    )
    assert lead.status_code == 201, lead.text
    payload = {
        "entry": [
            {
                "id": waba_id,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": phone_number_id},
                            "contacts": [{"profile": {"name": "Production Lead"}}],
                            "messages": [
                                {
                                    "id": f"wamid.prod.{marker}",
                                    "from": phone,
                                    "type": "text",
                                    "text": {"body": "STOP"},
                                    "timestamp": "1766700000",
                                }
                            ],
                        },
                    }
                ],
            }
        ]
    }
    raw = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"pytest-secret", raw, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "META_APP_SECRET", "pytest-secret")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    response = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={"X-Hub-Signature-256": signature, "Content-Type": "application/json"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["received"] == 1
    assert response.json()["opt_outs"] == 1
    disconnected = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account_id}/disconnect",
        headers=auth,
    )
    assert disconnected.status_code == 200, disconnected.text


@pytest.mark.asyncio
async def test_whatsapp_webhooks_reject_missing_invalid_and_unconfigured_secrets(client):
    raw = b'{"entry": []}'
    missing = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 403, missing.text
    invalid = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=" + "0" * 64,
        },
    )
    assert invalid.status_code == 403, invalid.text
    tenantless = await client.post(
        f"/api/v1/integrations/whatsapp/webhook/{uuid4()}",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert tenantless.status_code == 403, tenantless.text


@pytest.mark.asyncio
async def test_whatsapp_accounts_are_tenant_isolated_and_token_is_write_only(client, auth):
    marker = uuid4().hex[:10]
    phone_number_id = f"pn-isolation-{marker}"
    connected = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=auth,
        json={
            "phone_number_id": phone_number_id,
            "waba_id": f"waba-isolation-{marker}",
            "display_phone_number": "+91 90000 00002",
            "verified_name": f"Isolation {marker[:4]}",
            "access_token": "EAAG-isolation-secret-token",
            "is_default": True,
        },
    )
    assert connected.status_code == 201, connected.text
    account = connected.json()
    assert "access_token" not in account
    assert "encrypted_access_token" not in account
    assert "EAAG-isolation-secret-token" not in connected.text

    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"isolation-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Isolation User",
            "tenant_name": f"Isolation Tenant {marker}",
        },
    )
    assert registered.status_code == 201, registered.text
    other = {"Authorization": f"Bearer {registered.json()['access_token']}"}

    listed = await client.get("/api/v1/integrations/whatsapp/accounts", headers=other)
    if listed.status_code == 200:
        assert all(item["id"] != account["id"] for item in listed.json()["items"])
    else:
        assert listed.status_code == 403

    for path in (
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/refresh",
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/validate",
    ):
        denied = await client.post(path, headers=other)
        assert denied.status_code in {403, 404}, (path, denied.status_code, denied.text)
    disconnected = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/disconnect",
        headers=auth,
    )
    assert disconnected.status_code == 200, disconnected.text

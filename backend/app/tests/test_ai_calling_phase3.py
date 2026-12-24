import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.exceptions import ValidationError
from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.models import CallingCallJob, CallingProviderConnection
from app.modules.ai_calling.provider_contract import (
    CallingProvider,
    ProviderCallRequest,
    ProviderError,
)
from app.modules.ai_calling.provider_service import _validate_twilio_urls
from app.modules.ai_calling.providers_twilio import TwilioProvider
from app.modules.ai_calling.worker import dispatch_due_jobs

BASE = "/api/v1/ai-calling"
ENABLED_KEY = "features.module.ai_calling.enabled"
SANDBOX_SECRET = "sandbox-test-secret"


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


async def _configure_sandbox(
    client,
    headers: dict[str, str],
    *,
    secret: str = SANDBOX_SECRET,
    validate: bool = True,
) -> dict:
    response = await client.put(
        f"{BASE}/providers/sandbox/connection",
        headers=headers,
        json={
            "name": "Sandbox provider",
            "config": {"webhook_base_url": "http://hertex.test"},
            "credentials": {"webhook_secret": secret},
        },
    )
    assert response.status_code == 200, response.text
    if validate:
        validated = await client.post(
            f"{BASE}/providers/sandbox/validate", headers=headers
        )
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "active"
        return validated.json()
    return response.json()


async def _create_published_agent(client, headers: dict[str, str]) -> str:
    created = await client.post(
        f"{BASE}/agents",
        headers=headers,
        json={
            "name": "Phase 3 Calling Agent",
            "description": "Used for standalone call lifecycle tests",
            "config": {
                "business_name": "Hertex Industries",
                "identity_disclosure": "This is an AI assistant from Hertex Industries.",
                "calling_objective": "Confirm the enquiry",
                "compliance": {"consent_required": True},
            },
        },
    )
    assert created.status_code == 201, created.text
    agent_id = created.json()["id"]
    published = await client.post(
        f"{BASE}/agents/{agent_id}/publish", headers=headers, json={}
    )
    assert published.status_code == 200, published.text
    return agent_id


async def _consented_contact_id(client, headers: dict[str, str], phone: str) -> str:
    listed = await client.get(
        f"{BASE}/contacts",
        headers=headers,
        params={"q": phone},
    )
    assert listed.status_code == 200, listed.text
    for contact in listed.json():
        if contact["phone"] == phone:
            return contact["id"]
    created = await client.post(
        f"{BASE}/contacts",
        headers=headers,
        json={
            "full_name": "Consent-backed test contact",
            "phone": phone,
            "consent_status": "consented",
            "consent_source": "test fixture",
            "consent_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def _create_call(
    client,
    headers: dict[str, str],
    agent_id: str,
    *,
    provider: str | None = "sandbox",
    idempotency_key: str | None = None,
    scheduled_at: str | None = None,
) -> dict:
    phone = "+919812345678"
    payload = {
        "agent_id": agent_id,
        "contact_id": await _consented_contact_id(client, headers, phone),
        "destination_phone": phone,
        "context": {"source": "phase3-test"},
    }
    if provider is not None:
        payload["provider"] = provider
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key
    if scheduled_at:
        payload["scheduled_at"] = scheduled_at
    response = await client.post(f"{BASE}/calls", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _run_worker() -> dict:
    async with AsyncSessionLocal() as db:
        summary = await dispatch_due_jobs(db)
    return summary.model_dump()


async def _webhook_post(
    client,
    *,
    connection_id: str,
    provider_call_id: str,
    status: str,
    secret: str = SANDBOX_SECRET,
    sequence: int = 0,
    event_key: str | None = None,
    provider: str = "sandbox",
):
    payload = {
        "provider_call_id": provider_call_id,
        "status": status,
        "sequence": sequence,
    }
    if event_key:
        payload["event_key"] = event_key
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return await client.post(
        f"{BASE}/webhooks/{provider}?connection_id={connection_id}",
        content=body,
        headers={"content-type": "application/json", "x-sandbox-signature": signature},
    )


@pytest.mark.asyncio
async def test_provider_connection_standalone_call_worker_and_signed_callbacks(client):
    headers, _ = await _register_tenant(client, "phase3-lifecycle")
    await _enable(client, headers)
    connection = await _configure_sandbox(client, headers)
    agent_id = await _create_published_agent(client, headers)

    catalog = await client.get(f"{BASE}/providers", headers=headers)
    assert catalog.status_code == 200, catalog.text
    sandbox = next(item for item in catalog.json() if item["name"] == "sandbox")
    assert sandbox["available"] is True
    assert sandbox["connection"]["status"] == "active"
    assert sandbox["connection"]["credentials_configured"] is True
    assert "webhook_secret" not in json.dumps(sandbox)

    call = await _create_call(
        client, headers, agent_id, idempotency_key=f"idem-{uuid4().hex}"
    )
    assert call["status"] == "queued"
    assert call["provider"] == "sandbox"
    assert call["provider_call_id"] is None
    assert call["scheduled_at"] is None

    job = await client.get(f"{BASE}/calls/{call['id']}/job", headers=headers)
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "queued"
    assert job.json()["attempts"] == 0

    summary = await _run_worker()
    assert summary["claimed"] >= 1
    assert summary["dispatched"] >= 1

    dispatched = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert dispatched.status_code == 200, dispatched.text
    dispatched_body = dispatched.json()
    assert dispatched_body["status"] == "ringing"
    assert dispatched_body["provider_call_id"].startswith("sbx_")
    assert dispatched_body["started_at"] is not None
    job_after = await client.get(f"{BASE}/calls/{call['id']}/job", headers=headers)
    assert job_after.json()["status"] == "completed"
    assert job_after.json()["attempts"] == 1

    provider_call_id = dispatched_body["provider_call_id"]
    in_progress = await _webhook_post(
        client,
        connection_id=connection["id"],
        provider_call_id=provider_call_id,
        status="in_progress",
        sequence=1,
    )
    assert in_progress.status_code == 200, in_progress.text
    assert in_progress.json()["applied"] is True
    assert in_progress.json()["status"] == "in_progress"

    duplicate = await _webhook_post(
        client,
        connection_id=connection["id"],
        provider_call_id=provider_call_id,
        status="in_progress",
        sequence=1,
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["applied"] is False

    out_of_order = await _webhook_post(
        client,
        connection_id=connection["id"],
        provider_call_id=provider_call_id,
        status="ringing",
        sequence=2,
    )
    assert out_of_order.status_code == 200, out_of_order.text
    assert out_of_order.json()["applied"] is False
    assert out_of_order.json()["status"] == "in_progress"

    bad_signature = await _webhook_post(
        client,
        connection_id=connection["id"],
        provider_call_id=provider_call_id,
        status="completed",
        secret="wrong-secret",
    )
    assert bad_signature.status_code == 403, bad_signature.text

    completed = await _webhook_post(
        client,
        connection_id=connection["id"],
        provider_call_id=provider_call_id,
        status="completed",
        sequence=3,
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["applied"] is True
    assert completed.json()["status"] == "completed"

    final = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert final.json()["status"] == "completed"
    assert final.json()["answered_at"] is not None
    assert final.json()["ended_at"] is not None

    late = await _webhook_post(
        client,
        connection_id=connection["id"],
        provider_call_id=provider_call_id,
        status="failed",
        sequence=4,
    )
    assert late.status_code == 200, late.text
    assert late.json()["applied"] is False
    assert late.json()["status"] == "completed"

    events = await client.get(f"{BASE}/calls/{call['id']}/events", headers=headers)
    assert events.status_code == 200, events.text
    states = [(event["from_state"], event["to_state"], event["applied"]) for event in events.json()]
    assert (None, "queued", True) in states
    assert ("queued", "dispatching", True) in states
    assert ("dispatching", "ringing", True) in states
    assert ("ringing", "in_progress", True) in states
    assert ("in_progress", "completed", True) in states
    assert any(event["applied"] is False for event in events.json())


@pytest.mark.asyncio
async def test_call_idempotency_cancel_retry_schedule_and_tenant_isolation(client):
    headers_a, _ = await _register_tenant(client, "phase3-a")
    headers_b, _ = await _register_tenant(client, "phase3-b")
    await _enable(client, headers_a)
    await _enable(client, headers_b)
    await _configure_sandbox(client, headers_a)
    agent_a = await _create_published_agent(client, headers_a)

    idem = f"same-{uuid4().hex}"
    first = await _create_call(client, headers_a, agent_a, idempotency_key=idem)
    second = await _create_call(client, headers_a, agent_a, idempotency_key=idem)
    assert second["id"] == first["id"]
    jobs = await client.get(f"{BASE}/calls/{first['id']}/job", headers=headers_a)
    assert jobs.json()["status"] == "queued"

    queued_cancel = await client.post(
        f"{BASE}/calls/{first['id']}/cancel",
        headers=headers_a,
        json={"reason": "No longer required"},
    )
    assert queued_cancel.status_code == 200, queued_cancel.text
    assert queued_cancel.json()["status"] == "cancelled"
    job_cancelled = await client.get(f"{BASE}/calls/{first['id']}/job", headers=headers_a)
    assert job_cancelled.json()["status"] == "cancelled"
    summary = await _run_worker()
    assert summary["dispatched"] == 0

    retried = await client.post(
        f"{BASE}/calls/{first['id']}/retry", headers=headers_a
    )
    assert retried.status_code == 201, retried.text
    retried_body = retried.json()
    assert retried_body["attempt_number"] == 2
    assert retried_body["retry_of_call_id"] == first["id"]
    assert retried_body["status"] == "queued"

    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    scheduled = await _create_call(
        client, headers_a, agent_a, scheduled_at=future
    )
    assert scheduled["status"] == "scheduled"
    scheduled_job = await client.get(f"{BASE}/calls/{scheduled['id']}/job", headers=headers_a)
    assert scheduled_job.json()["status"] == "scheduled"

    other_get = await client.get(f"{BASE}/calls/{first['id']}", headers=headers_b)
    assert other_get.status_code == 404, other_get.text
    other_cancel = await client.post(
        f"{BASE}/calls/{first['id']}/cancel",
        headers=headers_b,
        json={"reason": "Cross tenant attempt"},
    )
    assert other_cancel.status_code == 404, other_cancel.text
    other_retry = await client.post(
        f"{BASE}/calls/{first['id']}/retry", headers=headers_b
    )
    assert other_retry.status_code == 404, other_retry.text

    other_agent = await _create_published_agent(client, headers_b)
    other_contact_id = await _consented_contact_id(
        client, headers_b, "+919812345678"
    )
    no_provider = await client.post(
        f"{BASE}/calls",
        headers=headers_b,
        json={
            "agent_id": other_agent,
            "contact_id": other_contact_id,
            "destination_phone": "+919812345678",
            "provider": "sandbox",
        },
    )
    assert no_provider.status_code == 422, no_provider.text
    assert "not configured" in no_provider.json()["detail"]

    bad_validation = await client.put(
        f"{BASE}/providers/sandbox/connection",
        headers=headers_b,
        json={
            "config": {"webhook_base_url": "http://hertex.test"},
            "credentials": {"webhook_secret": "short"},
        },
    )
    assert bad_validation.status_code == 200, bad_validation.text
    failed_validation = await client.post(
        f"{BASE}/providers/sandbox/validate", headers=headers_b
    )
    assert failed_validation.status_code == 200, failed_validation.text
    assert failed_validation.json()["status"] == "error"
    assert failed_validation.json()["last_error"]


@pytest.mark.asyncio
async def test_manual_outbound_call_requires_recorded_matching_contact_consent(client):
    headers, _ = await _register_tenant(client, "phase3-consent")
    await _enable(client, headers)
    await _configure_sandbox(client, headers)
    agent_id = await _create_published_agent(client, headers)

    missing_contact = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "destination_phone": "+919812345678",
            "provider": "sandbox",
        },
    )
    assert missing_contact.status_code == 409, missing_contact.text
    assert missing_contact.json()["code"] == "voice_consent_required"

    contact = await client.post(
        f"{BASE}/contacts",
        headers=headers,
        json={"full_name": "Consent pending", "phone": "+919812345678"},
    )
    assert contact.status_code == 201, contact.text
    contact_id = contact.json()["id"]
    unconsented = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "contact_id": contact_id,
            "destination_phone": "+919812345678",
            "provider": "sandbox",
        },
    )
    assert unconsented.status_code == 409, unconsented.text
    assert unconsented.json()["code"] == "voice_consent_required"

    updated = await client.patch(
        f"{BASE}/contacts/{contact_id}",
        headers=headers,
        json={
            "consent_status": "consented",
            "consent_source": "recorded_test_consent",
            "consent_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert updated.status_code == 200, updated.text
    wrong_destination = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "contact_id": contact_id,
            "destination_phone": "+919812345679",
            "provider": "sandbox",
        },
    )
    assert wrong_destination.status_code == 422, wrong_destination.text

    created = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "contact_id": contact_id,
            "destination_phone": "+919812345678",
            "provider": "sandbox",
        },
    )
    assert created.status_code == 201, created.text


@pytest.mark.asyncio
async def test_live_provider_dispatch_is_held_when_operator_disables_live_calls(client, monkeypatch):
    headers, _tenant_id = await _register_tenant(client, "phase3-live-gate")
    await _enable(client, headers)
    agent_id = await _create_published_agent(client, headers)
    monkeypatch.setattr(settings, "INTEGRATION_LIVE_CALLS_ENABLED", False)
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", False)
    connection = await client.put(
        f"{BASE}/providers/twilio/connection",
        headers=headers,
        json={
            "name": "Twilio test connection",
            "config": {
                "from_number": "+14155550100",
                "voice_url": "https://voice.example.com/agent",
                "webhook_base_url": "https://erp.example.com",
            },
            "credentials": {"account_sid": "AC123", "auth_token": "test-token"},
        },
    )
    assert connection.status_code == 200, connection.text
    async with AsyncSessionLocal() as db:
        row = await db.get(CallingProviderConnection, UUID(connection.json()["id"]))
        assert row is not None
        row.status = "active"
        await db.commit()

    phone = "+919812345678"
    contact_id = await _consented_contact_id(client, headers, phone)
    blocked = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "contact_id": contact_id,
            "destination_phone": phone,
            "provider": "twilio",
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "live_calling_disabled"

    monkeypatch.setattr(settings, "INTEGRATION_LIVE_CALLS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", True)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "mocked-server-key")
    call = await _create_call(client, headers, agent_id, provider="twilio")
    monkeypatch.setattr(settings, "INTEGRATION_LIVE_CALLS_ENABLED", False)
    summary = await _run_worker()
    assert summary["held"] == 1

    stored = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert stored.status_code == 200, stored.text
    assert stored.json()["status"] == "queued"
    assert stored.json()["provider_call_id"] is None
    status = await client.get(f"{BASE}/status", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["live_calling_enabled"] is False
    assert status.json()["live_calling_blockers"]


@pytest.mark.asyncio
async def test_worker_retry_dead_letter_and_lease_recovery(client, monkeypatch):
    headers, _ = await _register_tenant(client, "phase3-retry")
    await _enable(client, headers)
    await _configure_sandbox(client, headers)
    agent_id = await _create_published_agent(client, headers)

    class FailingProvider(CallingProvider):
        name = "sandbox"
        label = "Failing sandbox"

        async def validate_credentials(self, credentials, config):
            return {"ok": True}

        async def initiate_call(self, request):
            raise ProviderError(
                "Provider temporarily unavailable",
                code="provider_unavailable",
                transient=True,
            )

        async def get_call_status(self, provider_call_id):
            raise NotImplementedError

        async def terminate_call(self, provider_call_id):
            raise NotImplementedError

        def parse_webhook(self, *, body, headers, url, form=None):
            raise NotImplementedError

    import app.modules.ai_calling.worker as worker_module

    monkeypatch.setattr(
        worker_module,
        "build_provider_for_connection",
        lambda connection: FailingProvider(),
    )
    call = await _create_call(client, headers, agent_id)
    base_now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        first = await dispatch_due_jobs(db, now=base_now)
        assert first.retried >= 1
        second = await dispatch_due_jobs(db, now=base_now + timedelta(seconds=5))
        assert second.retried >= 1
        third = await dispatch_due_jobs(db, now=base_now + timedelta(seconds=30))
        assert third.dead_lettered >= 1

    dead = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert dead.status_code == 200, dead.text
    assert dead.json()["status"] == "failed"
    assert dead.json()["error_code"] == "provider_unavailable"
    dead_job = await client.get(f"{BASE}/calls/{call['id']}/job", headers=headers)
    assert dead_job.json()["status"] == "dead_letter"
    assert dead_job.json()["attempts"] == 3
    events = await client.get(f"{BASE}/calls/{call['id']}/events", headers=headers)
    assert any(event["reason"] == "dispatch_retry_scheduled" for event in events.json())
    assert any(event["reason"] == "dispatch_dead_letter" for event in events.json())

    retried = await client.post(f"{BASE}/calls/{call['id']}/retry", headers=headers)
    assert retried.status_code == 201, retried.text
    assert retried.json()["attempt_number"] == 2

    monkeypatch.undo()
    async with AsyncSessionLocal() as db:
        job = await db.scalar(
            select(CallingCallJob).where(CallingCallJob.call_id == UUID(retried.json()["id"]))
        )
        assert job is not None
        job.status = "leased"
        job.attempts = 1
        job.lease_owner = "dead-worker"
        job.lease_expires_at = base_now - timedelta(seconds=1)
        await db.commit()
    async with AsyncSessionLocal() as db:
        recovered = await dispatch_due_jobs(db, now=base_now)
        assert recovered.recovered >= 1
        assert recovered.dispatched >= 1
    after_recovery = await client.get(
        f"{BASE}/calls/{retried.json()['id']}", headers=headers
    )
    assert after_recovery.json()["status"] == "ringing"
    assert after_recovery.json()["provider_call_id"].startswith("sbx_")


def test_twilio_webhook_signature_and_status_mapping():
    provider = TwilioProvider(
        {"account_sid": "AC123", "auth_token": "twilio-auth-token"},
        {"from_number": "+15005550006"},
    )
    params = {
        "CallSid": "CA123456",
        "CallStatus": "completed",
        "CallDuration": "42",
    }
    url = "https://erp.example.com/api/v1/ai-calling/webhooks/twilio?connection_id=x"
    signature = provider._signature("twilio-auth-token", url, params)
    event = provider.parse_webhook(
        body=b"",
        headers={"X-Twilio-Signature": signature},
        url=url,
        form=params,
    )
    assert event.provider_call_id == "CA123456"
    assert event.status == "completed"
    assert event.event_key == "twilio:CA123456:completed"

    with pytest.raises(ProviderError) as exc_info:
        provider.parse_webhook(
            body=b"",
            headers={"X-Twilio-Signature": "invalid"},
            url=url,
            form=params,
        )
    assert exc_info.value.code == "webhook_signature_invalid"

    assert provider._map_status("in-progress") == "in_progress"
    assert provider._map_status("no-answer") == "no_answer"
    assert provider._map_status("canceled") == "cancelled"

    with pytest.raises(ProviderError):
        provider._map_status("made-up-status")


def test_twilio_runtime_and_callback_urls_must_be_public_https():
    _validate_twilio_urls(
        {
            "voice_url": "https://voice.example.com/agent",
            "webhook_base_url": "https://erp.example.com",
        }
    )


@pytest.mark.asyncio
async def test_production_provider_credentials_require_strong_encryption_key(client, monkeypatch):
    headers, _ = await _register_tenant(client, "phase3-secret-key")
    await _enable(client, headers)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", "")
    response = await client.put(
    f"{BASE}/providers/twilio/connection",
    headers=headers,
    json={
        "name": "Twilio",
        "config": {},
        "credentials": {"account_sid": "AC123", "auth_token": "must-not-leak"},
    },
    )
    assert response.status_code == 422, response.text
    assert "SETTINGS_ENCRYPTION_KEY" in response.json()["detail"]
    assert "must-not-leak" not in response.text
    with pytest.raises(ValidationError, match="public HTTPS"):
        _validate_twilio_urls(
            {
                "voice_url": "https://erp.example.com/agent",
                "webhook_base_url": "http://localhost",
            }
        )
    with pytest.raises(ValidationError, match="private IP"):
        _validate_twilio_urls(
            {
                "voice_url": "https://erp.example.com/agent",
                "webhook_base_url": "https://192.168.1.5",
            }
        )



@pytest.mark.asyncio
async def test_twilio_initiate_call_sends_async_form_with_callback_events(monkeypatch):
    import httpx

    captured = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        return httpx.Response(
            200,
            json={
                "sid": "CA123456",
                "status": "queued",
            },
        )

    real_async_client = httpx.AsyncClient

    def transport_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(
        "app.modules.ai_calling.providers_twilio.httpx.AsyncClient",
        transport_client,
    )
    provider = TwilioProvider(
        {"account_sid": "AC123", "auth_token": "twilio-auth-token"},
        {"from_number": "+15005550006"},
    )
    result = await provider.initiate_call(
        ProviderCallRequest(
            call_id="call-1",
            to_number="+919747913218",
            from_number="+15005550006",
            reference="calling:call-1",
            callback_url="https://erp.example.com/api/v1/ai-calling/webhooks/twilio",
            metadata={"voice_url": "https://voice.example.com/api/v1/ai-calling/voice/outbound"},
        )
    )
    assert result.provider_call_id == "CA123456"
    assert result.status == "queued"
    assert captured["url"].endswith("/Accounts/AC123/Calls.json")
    assert "StatusCallbackEvent=initiated" in captured["body"]
    assert captured["body"].count("StatusCallbackEvent=") == 4
    assert "Url=https%3A%2F%2Fvoice.example.com" in captured["body"]

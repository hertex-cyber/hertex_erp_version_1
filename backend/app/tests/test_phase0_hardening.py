import ast
import hashlib
import hmac
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.permissions_catalog import all_permission_specs
from app.core.subscribers import link_inbound_messages
from app.db.session import AsyncSessionLocal
from app.modules.crm.models import ConsentRecord, Lead, OutboxEvent
from app.modules.identity.models import Tenant
from app.modules.integrations.adapters import MetaLeadAdapter
from app.modules.integrations.models import ChannelMessage


def _sign(secret: str, raw: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_meta_webhook_fails_closed_without_secret(client, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_SECRET", None)
    response = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=b"{}",
        headers={"X-Hub-Signature-256": "sha256=00", "Content-Type": "application/json"},
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_webhook_refuses_unmapped_tenant_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_SECRET", "phase0-secret")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    payload = {"entry": [{"id": f"unmapped-{uuid4().hex}", "changes": []}]}
    raw = json.dumps(payload).encode()
    response = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={
            "X-Hub-Signature-256": _sign("phase0-secret", raw),
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_meta_lead_does_not_capture_marketing_opt_in(client, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_SECRET", "phase0-meta-secret")
    leadgen_id = f"leadgen-{uuid4().hex}"
    phone = f"9188{uuid4().int % 10**8:08d}"

    async def fake_fetch(self, external_id):
        return {
            "field_data": [
                {"name": "full_name", "values": ["Meta Consent Lead"]},
                {"name": "email", "values": [f"{leadgen_id}@example.com"]},
                {"name": "phone_number", "values": [phone]},
            ]
        }

    monkeypatch.setattr(MetaLeadAdapter, "fetch", fake_fetch)
    payload = {
        "entry": [
            {
                "id": "meta-consent-page",
                "changes": [
                    {
                        "field": "leadgen",
                        "value": {
                            "leadgen_id": leadgen_id,
                            "form_id": "form-consent",
                            "ad_id": "ad-consent",
                        },
                    }
                ],
            }
        ]
    }
    raw = json.dumps(payload).encode()
    response = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={
            "X-Hub-Signature-256": _sign("phase0-meta-secret", raw),
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["received"] == 1

    async with AsyncSessionLocal() as db:
        lead = await db.scalar(
            select(Lead).where(Lead.external_ref == leadgen_id)
        )
        assert lead is not None
        assert lead.whatsapp_opt_in is False
        consent = await db.scalar(
            select(ConsentRecord)
            .where(
                ConsentRecord.subject_type == "lead",
                ConsentRecord.subject_id == lead.id,
                ConsentRecord.channel == "whatsapp",
                ConsentRecord.purpose == "marketing",
            )
            .order_by(ConsentRecord.created_at.desc())
        )
        assert consent is not None
        assert consent.status == "unknown"


@pytest.mark.asyncio
async def test_inbound_message_is_unknown_consent_and_service_window_allows_reply(
    client, auth, monkeypatch
):
    monkeypatch.setattr(settings, "META_APP_SECRET", "phase0-inbound-secret")
    phone = f"9177{uuid4().int % 10**8:08d}"
    message_id = f"wamid.{uuid4().hex}"
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"profile": {"name": "Inbound Consent"}}],
                            "messages": [
                                {
                                    "id": message_id,
                                    "from": phone,
                                    "type": "text",
                                    "text": {"body": "Do you have this fabric?"},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(payload).encode()
    response = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={
            "X-Hub-Signature-256": _sign("phase0-inbound-secret", raw),
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 200, response.text

    async with AsyncSessionLocal() as db:
        lead = await db.scalar(select(Lead).where(Lead.phone == phone))
        assert lead is not None
        assert lead.whatsapp_opt_in is False
        consent = await db.scalar(
            select(ConsentRecord)
            .where(
                ConsentRecord.subject_type == "lead",
                ConsentRecord.subject_id == lead.id,
                ConsentRecord.channel == "whatsapp",
                ConsentRecord.purpose == "marketing",
            )
            .order_by(ConsentRecord.created_at.desc())
        )
        assert consent is not None
        assert consent.status == "unknown"

    allowed = await client.post(
        "/api/v1/integrations/send",
        headers=auth,
        json={"channel": "whatsapp", "to": phone, "body": "Yes, we can help."},
    )
    assert allowed.status_code == 200, allowed.text


@pytest.mark.asyncio
async def test_consent_purpose_isolated_from_marketing(client, auth):
    marker = uuid4().hex[:8]
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"Purpose {marker}",
            "phone": f"9166{marker}",
            "whatsapp_opt_in": True,
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    service_consent = await client.post(
        "/api/v1/crm/consent",
        headers=auth,
        json={
            "subject_type": "lead",
            "subject_id": lead_id,
            "channel": "whatsapp",
            "purpose": "service",
            "status": "unknown",
            "source": "service.ticket",
        },
    )
    assert service_consent.status_code == 201, service_consent.text

    marketing = await client.get(
        f"/api/v1/crm/consent/lead/{lead_id}",
        headers=auth,
        params={"channel": "whatsapp", "purpose": "marketing"},
    )
    service = await client.get(
        f"/api/v1/crm/consent/lead/{lead_id}",
        headers=auth,
        params={"channel": "whatsapp", "purpose": "service"},
    )
    assert marketing.json()["status"] == "opted_in"
    assert service.json()["status"] == "unknown"


@pytest.mark.asyncio
async def test_correlation_id_header_and_outbox_propagation(client, auth):
    correlation_id = f"phase0-{uuid4().hex}"
    response = await client.post(
        "/api/v1/crm/leads",
        headers={**auth, "X-Correlation-ID": correlation_id},
        json={"name": f"Correlated Lead {uuid4().hex[:6]}"},
    )
    assert response.status_code == 201, response.text
    assert response.headers.get("x-correlation-id") == correlation_id
    lead_id = response.json()["id"]

    async with AsyncSessionLocal() as db:
        event = await db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.entity_type == "Lead",
                OutboxEvent.entity_id == UUID(lead_id),
                OutboxEvent.event_type == "lead.created",
            )
        )
        assert event is not None
        assert event.correlation_id == correlation_id

    invalid = await client.get(
        "/api/v1/crm/leads",
        headers={**auth, "X-Correlation-ID": "bad value with spaces"},
    )
    assert invalid.status_code == 200
    assert invalid.headers.get("x-correlation-id") != "bad value with spaces"


@pytest.mark.asyncio
async def test_inbound_linker_does_not_cross_tenants(client, auth):
    marker = uuid4().hex[:8]
    phone = f"9155{uuid4().int % 10**6:06d}"
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": f"Tenant Lead {marker}", "phone": phone},
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    async with AsyncSessionLocal() as db:
        tenant = Tenant(name=f"Other {marker}", slug=f"other-{marker}")
        db.add(tenant)
        await db.flush()
        message = ChannelMessage(
            tenant_id=tenant.id,
            channel="whatsapp",
            direction="inbound",
            contact_phone=phone,
            payload={"text": {"body": "Cross-tenant inbound"}},
            status="received",
        )
        db.add(message)
        await db.commit()
        message_id = message.id

    await link_inbound_messages({"message_ids": [str(message_id)]})

    async with AsyncSessionLocal() as db:
        lead_row = await db.get(Lead, UUID(lead_id))
        message_row = await db.get(ChannelMessage, message_id)
        assert lead_row is not None
        assert "Cross-tenant inbound" not in (lead_row.notes or "")
        assert message_row is not None
        assert message_row.related_id is None


def test_all_route_permissions_are_in_catalog():
    catalog = {code for code, _, _, _ in all_permission_specs()}
    app_dir = Path(__file__).resolve().parents[1]
    missing: set[str] = set()
    for path in app_dir.rglob("*.py"):
        if "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name != "require_permissions":
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if arg.value not in catalog:
                        missing.add(arg.value)
    assert missing == set()

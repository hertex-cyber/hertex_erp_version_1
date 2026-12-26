import hashlib
import hmac
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import encrypt
from app.db.session import AsyncSessionLocal
from app.modules.crm.models import (
    JourneyEnrollment,
    JourneyStepExecution,
    SocialAccount,
)
from app.modules.integrations.adapters import WhatsAppCloudAdapter


def _lead_payload(marker: str, phone: str) -> dict:
    return {
        "name": f"WhatsApp Flow Lead {marker}",
        "phone": phone,
        "email": f"wa-flow-{marker}@example.com",
        "whatsapp_opt_in": True,
        "utm_campaign": marker,
    }


async def _connect_test_whatsapp(client, auth) -> None:
    created = await client.post(
        "/api/v1/crm/social/accounts",
        headers=auth,
        json={
            "channel": "whatsapp",
            "external_account_id": f"phone-{uuid4().hex[:12]}",
            "display_name": "Test WhatsApp Account",
        },
    )
    assert created.status_code == 201, created.text
    ciphertext, nonce, key_version = encrypt("pytest-whatsapp-token")
    async with AsyncSessionLocal() as db:
        account = await db.get(SocialAccount, UUID(created.json()["id"]))
        assert account is not None
        account.access_token_ciphertext = ciphertext
        account.access_token_nonce = nonce
        account.access_token_key_version = key_version
        await db.commit()


def _webhook_message(message_id: str, phone: str, payload: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "whatsapp-business-id",
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "phone-id"},
                            "contacts": [{"profile": {"name": "Flow Lead"}}],
                            "messages": [
                                {
                                    "id": message_id,
                                    "from": phone,
                                    "timestamp": "1700000000",
                                    "type": "button",
                                    "button": {"payload": payload, "text": payload.title()},
                                }
                            ],
                        }
                    }
                ],
            }
        ],
    }


def test_whatsapp_adapter_builds_carousel_and_catalogue_payloads():
    carousel = WhatsAppCloudAdapter.build_payloads(
        "919900000000",
        "",
        None,
        {
            "type": "carousel",
            "cards": [
                {"body": "First card", "button": {"id": "one", "title": "One"}},
                {"body": "Second card", "button": {"id": "two", "title": "Two"}},
            ],
        },
    )
    assert len(carousel) == 2
    assert carousel[0]["interactive"]["body"]["text"] == "First card"
    assert carousel[1]["interactive"]["action"]["buttons"][0]["reply"]["id"] == "two"

    catalogue = WhatsAppCloudAdapter.build_payloads(
        "919900000000",
        "Browse products",
        None,
        {
            "type": "catalogue",
            "catalog_id": "catalog-1",
            "products": [{"id": "sku-1", "title": "Product One"}],
        },
    )
    assert catalogue[0]["type"] == "product"
    assert catalogue[0]["product"]["product_catalog_id"] == "catalog-1"
    assert catalogue[0]["product"]["product_retailer_id"] == "sku-1"


@pytest.mark.asyncio
async def test_whatsapp_flow_builder_runs_buttons_carousel_and_catalogue(client, auth, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_SECRET", "pytest-secret")
    await _connect_test_whatsapp(client, auth)
    marker = uuid4().hex[:10]
    phone = f"9196{int(uuid4().hex[:8], 16) % 10**8:08d}"

    steps = [
        {
            "key": "ask",
            "action": "send_whatsapp",
            "channel": "whatsapp",
            "body": "What would you like to see?",
            "message": {
                "type": "buttons",
                "buttons": [
                    {"id": "catalogue", "title": "Catalogue"},
                    {"id": "support", "title": "Support"},
                ],
            },
            "wait_for_reply": True,
            "reply_routes": {"catalogue": "catalogue_step", "support": "handoff"},
        },
        {
            "key": "catalogue_step",
            "action": "send_whatsapp",
            "channel": "whatsapp",
            "body": "Here are our products",
            "message": {
                "type": "catalogue",
                "catalog_id": "catalog-1",
                "products": [{"id": "sku-1", "title": "Product One"}],
            },
        },
        {
            "key": "carousel_step",
            "action": "send_whatsapp",
            "channel": "whatsapp",
            "body": "Featured",
            "message": {
                "type": "carousel",
                "cards": [
                    {"body": "Card one", "button": {"id": "one", "title": "One"}},
                    {"body": "Card two", "button": {"id": "two", "title": "Two"}},
                ],
            },
        },
        {"key": "handoff", "action": "create_activity", "subject": f"Handoff {marker}"},
        {"key": "done", "action": "exit", "reason": "flow_complete"},
    ]

    journey = await client.post(
        "/api/v1/crm/journeys",
        headers=auth,
        json={
            "name": f"WhatsApp Flow {marker}",
            "description": "Catalogue and carousel flow",
            "trigger_event": "whatsapp_flow",
            "conditions": {"utm_campaign": marker},
            "steps": steps,
            "status": "active",
        },
    )
    assert journey.status_code == 201, journey.text
    journey_id = journey.json()["id"]

    lead = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker, phone)
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    consent = await client.post(
        "/api/v1/crm/consent",
        headers=auth,
        json={
            "subject_type": "lead",
            "subject_id": lead_id,
            "channel": "whatsapp",
            "purpose": "marketing",
            "status": "opted_in",
            "source": "test",
        },
    )
    assert consent.status_code == 201, consent.text

    enrolled = await client.post(
        f"/api/v1/crm/journeys/{journey_id}/enroll",
        headers=auth,
        json={"lead_id": lead_id},
    )
    assert enrolled.status_code == 201, enrolled.text

    processed = await client.post("/api/v1/crm/journeys/process", headers=auth)
    assert processed.status_code == 200, processed.text

    async with AsyncSessionLocal() as db:
        enrollment = await db.scalar(
            select(JourneyEnrollment).where(
                JourneyEnrollment.journey_id == UUID(journey_id),
                JourneyEnrollment.lead_id == UUID(lead_id),
            )
        )
        assert enrollment is not None
        executions = list(
            (
                await db.scalars(
                    select(JourneyStepExecution)
                    .where(JourneyStepExecution.enrollment_id == enrollment.id)
                    .order_by(JourneyStepExecution.step_index.asc())
                )
            ).all()
        )
        assert enrollment.status == "awaiting_reply", (
            f"status={enrollment.status!r} exit_reason={enrollment.exit_reason!r} "
            f"error={enrollment.error!r} "
            f"executions={[(e.step_index, e.status, e.last_error) for e in executions]!r}"
        )

    outbound = await client.get(
        "/api/v1/integrations/messages",
        headers=auth,
        params={"channel": "whatsapp", "direction": "outbound", "size": 200},
    )
    assert outbound.status_code == 200, outbound.text
    buttons_message = next(
        row
        for row in outbound.json()["items"]
        if row["contact_phone"] == phone
        and (row["payload"] or {}).get("journey_id") == journey_id
        and (row["payload"] or {}).get("message", {}).get("type") == "buttons"
    )
    assert buttons_message["payload"]["message"]["buttons"][0]["id"] == "catalogue"

    message_id = f"wamid.{uuid4().hex}"
    raw = json.dumps(_webhook_message(message_id, phone, "catalogue")).encode()
    signature = "sha256=" + hmac.new(b"pytest-secret", raw, hashlib.sha256).hexdigest()
    webhook = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={
            "X-Hub-Signature-256": signature,
            "Content-Type": "application/json",
        },
    )
    assert webhook.status_code == 200, webhook.text
    assert webhook.json()["received"] == 1

    duplicate = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={
            "X-Hub-Signature-256": signature,
            "Content-Type": "application/json",
        },
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["duplicates"] == 1

    async with AsyncSessionLocal() as db:
        enrollment = await db.scalar(
            select(JourneyEnrollment).where(JourneyEnrollment.id == enrollment.id)
        )
        assert enrollment is not None
        assert enrollment.status == "active"
        assert enrollment.current_step == 1

        executions = list(
            (
                await db.scalars(
                    select(JourneyStepExecution)
                    .where(JourneyStepExecution.enrollment_id == enrollment.id)
                    .order_by(JourneyStepExecution.step_index.asc())
                )
            ).all()
        )
        assert len(executions) == 1
        assert executions[0].status == "completed"
        assert executions[0].result["reply"] == "catalogue"
        assert executions[0].result["next_step"] == 1

    processed = await client.post("/api/v1/crm/journeys/process", headers=auth)
    assert processed.status_code == 200, processed.text

    outbound = await client.get(
        "/api/v1/integrations/messages",
        headers=auth,
        params={"channel": "whatsapp", "direction": "outbound", "size": 200},
    )
    assert outbound.status_code == 200, outbound.text
    types = {
        (row["payload"] or {}).get("message", {}).get("type")
        for row in outbound.json()["items"]
        if row["contact_phone"] == phone
        and (row["payload"] or {}).get("journey_id") == journey_id
    }
    assert {"buttons", "catalogue", "carousel"}.issubset(types)

    async with AsyncSessionLocal() as db:
        enrollment = await db.scalar(
            select(JourneyEnrollment).where(JourneyEnrollment.id == enrollment.id)
        )
        assert enrollment is not None
        assert enrollment.status == "exited"
        assert enrollment.exit_reason == "flow_complete"


@pytest.mark.asyncio
async def test_whatsapp_flow_validation_rejects_invalid_blocks(client, auth):
    bad_carousel = await client.post(
        "/api/v1/crm/journeys",
        headers=auth,
        json={
            "name": "Invalid carousel",
            "trigger_event": "whatsapp_flow",
            "steps": [
                {
                    "action": "send_whatsapp",
                    "channel": "whatsapp",
                    "body": "Hi",
                    "message": {"type": "carousel", "cards": []},
                }
            ],
        },
    )
    assert bad_carousel.status_code == 422, bad_carousel.text

    missing_routes = await client.post(
        "/api/v1/crm/journeys",
        headers=auth,
        json={
            "name": "Missing routes",
            "trigger_event": "whatsapp_flow",
            "steps": [
                {
                    "action": "send_whatsapp",
                    "channel": "whatsapp",
                    "body": "Choose",
                    "message": {"type": "buttons", "buttons": [{"id": "yes", "title": "Yes"}]},
                    "wait_for_reply": True,
                }
            ],
        },
    )
    assert missing_routes.status_code == 422, missing_routes.text

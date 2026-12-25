from uuid import uuid4

import pytest

from app.modules.integrations.adapters import DeliveryResult, WhatsAppCloudAdapter


@pytest.mark.asyncio
async def test_whatsapp_account_template_campaign_and_status_flow(client, auth, monkeypatch):
    marker = uuid4().hex[:10]
    phone_number_id = f"pn-{marker}"
    connected = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=auth,
        json={
            "phone_number_id": phone_number_id,
            "waba_id": f"waba-{marker}",
            "display_phone_number": "+91 90000 00001",
            "verified_name": f"Hertex {marker[:4]}",
            "access_token": "EAAG-test-token-secret",
            "is_default": True,
        },
    )
    assert connected.status_code == 201, connected.text
    account = connected.json()
    assert account["connected"] is True
    assert account["token_configured"] is True
    assert account["is_default"] is True

    graph_calls = []

    async def fake_graph_request(self, method, path, *, params=None, json_body=None, base_url=None):
        graph_calls.append((method, path, json_body))
        if method == "GET" and path.endswith("/message_templates"):
            return {
                "data": [
                    {
                        "id": f"meta-tpl-{marker}",
                        "name": f"order_update_{marker}",
                        "language": "en_US",
                        "status": "APPROVED",
                        "category": "UTILITY",
                        "components": [
                            {"type": "body", "text": "Hello {{1}}, your order is ready."}
                        ],
                    }
                ]
            }
        return {"id": f"meta-tpl-{marker}", "status": "PENDING"}

    monkeypatch.setattr(WhatsAppCloudAdapter, "graph_request", fake_graph_request)

    template_res = await client.post(
        "/api/v1/marketing/templates",
        headers=auth,
        json={
            "name": f"Order Update {marker}",
            "channel": "whatsapp",
            "language": "en_US",
            "body": "Hello {{name}}, your order is ready.",
            "provider_category": "utility",
            "provider_template_name": f"order_update_{marker}",
        },
    )
    assert template_res.status_code == 201, template_res.text
    template = template_res.json()
    version = template["latest_version"]
    assert version["provider_components"][0]["type"] == "body"
    assert "{{1}}" in version["provider_components"][0]["text"]
    assert version["parameter_mapping"]["body"] == ["name"]

    submitted = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version['id']}/submit",
        headers=auth,
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["provider_status"] == "pending"
    assert graph_calls and graph_calls[-1][1].endswith(f"waba-{marker}/message_templates")

    blocked = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version['id']}/approve",
        headers=auth,
        json={"provider_status": "approved"},
    )
    assert blocked.status_code == 422, blocked.text

    # Webhook template status update flips provider approval without allowing local override.
    from app.modules.integrations.whatsapp_service import process_template_status_updates
    from app.db.session import AsyncSessionLocal
    from sqlalchemy import select
    from app.modules.integrations.models import WhatsAppAccount

    async with AsyncSessionLocal() as db:
        tenant_id = (await db.scalar(select(WhatsAppAccount).where(WhatsAppAccount.phone_number_id == phone_number_id))).tenant_id
        processed = await process_template_status_updates(
            db,
            tenant_id,
            {
                "message_template_id": f"meta-tpl-{marker}",
                "message_template_name": f"order_update_{marker}",
                "message_template_language": "en_US",
                "event": "APPROVED",
                "reason": "APPROVED",
            },
        )
        await db.commit()
    assert processed["status"] in {"approved", "processed", "duplicate"}

    synced = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/sync-templates",
        headers=auth,
    )
    assert synced.status_code == 200, synced.text
    assert synced.json()["remote_count"] == 1
    assert synced.json()["created"] == 0
    assert synced.json()["updated"] >= 1

    approved = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version['id']}/approve",
        headers=auth,
        json={"provider_status": "approved"},
    )
    assert approved.status_code == 200, approved.text

    lead_res = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"WhatsApp Campaign Lead {marker}",
            "phone": f"9198{uuid4().int % 10**8:08d}",
            "whatsapp_opt_in": True,
            "utm_campaign": marker,
        },
    )
    assert lead_res.status_code == 201, lead_res.text
    lead = lead_res.json()

    segment_res = await client.post(
        "/api/v1/marketing/segments",
        headers=auth,
        json={
            "name": f"WA Segment {marker}",
            "filters": {
                "entity": "lead",
                "conditions": [{"field": "utm_campaign", "operator": "eq", "value": marker}],
            },
        },
    )
    assert segment_res.status_code == 201, segment_res.text
    segment = segment_res.json()

    campaign_res = await client.post(
        "/api/v1/marketing/campaigns",
        headers=auth,
        json={
            "name": f"WA Campaign {marker}",
            "channel": "whatsapp",
            "segment_id": segment["id"],
            "template_id": template["id"],
            "whatsapp_account_id": account["id"],
            "batch_size": 10,
            "rate_limit_per_minute": 100,
            "max_attempts": 2,
            "retry_backoff_seconds": 0,
        },
    )
    assert campaign_res.status_code == 201, campaign_res.text
    campaign = campaign_res.json()
    assert campaign["whatsapp_account_id"] == account["id"]

    preview = await client.get(f"/api/v1/marketing/campaigns/{campaign['id']}/preview", headers=auth)
    assert preview.status_code == 200, preview.text
    assert preview.json()["template_valid"] is True, preview.text

    approved_campaign = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/approve", headers=auth
    )
    assert approved_campaign.status_code == 200, approved_campaign.text
    assert approved_campaign.json()["whatsapp_account_id"] == account["id"]

    sent_calls = []

    async def fake_send_template(self, *, to, name, language, components):
        sent_calls.append({"to": to, "name": name, "language": language, "components": components})
        return DeliveryResult(
            status="sent",
            external_id=f"wamid.out.{marker}",
            detail="accepted",
        )

    monkeypatch.setattr(WhatsAppCloudAdapter, "send_template", fake_send_template)

    test_send = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/test-send",
        headers=auth,
        json={"recipient_type": "lead", "recipient_id": lead["id"], "variables": {}},
    )
    assert test_send.status_code == 200, test_send.text
    assert test_send.json()["status"] == "sent", test_send.text
    assert len(sent_calls) == 1

    launched = await client.post(f"/api/v1/marketing/campaigns/{campaign['id']}/launch", headers=auth)
    assert launched.status_code == 200, launched.text
    processed = await client.post(f"/api/v1/marketing/campaigns/{campaign['id']}/process", headers=auth)
    assert processed.status_code == 200, processed.text
    assert processed.json()["sent"] >= 1, processed.text
    assert len(sent_calls) >= 2
    call = sent_calls[-1]
    assert call["name"] == f"order_update_{marker}"
    assert call["language"] == "en_US"
    assert call["components"][0]["parameters"][0]["text"] == lead["name"]

    recipients = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/recipients",
        headers=auth,
        params={"size": 50},
    )
    assert recipients.status_code == 200, recipients.text
    row = next(item for item in recipients.json()["items"] if item["recipient_id"] == lead["id"])
    assert row["status"] == "sent"
    assert row["provider_status"] in {"sent", None}
    assert row["provider_message_id"] == f"wamid.out.{marker}"

    report = await client.get(f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth)
    assert report.status_code == 200, report.text
    assert report.json()["total"] >= 1

    disconnected = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/disconnect",
        headers=auth,
    )
    assert disconnected.status_code == 200, disconnected.text


@pytest.mark.asyncio
async def test_whatsapp_inbound_stop_records_opt_out(client, auth, monkeypatch):
    import hashlib
    import hmac
    import json

    from app.core.config import settings

    monkeypatch.setattr(settings, "META_APP_SECRET", "pytest-secret")
    marker = uuid4().hex[:8]
    phone = f"9196{uuid4().int % 10**8:08d}"
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"STOP Lead {marker}",
            "phone": phone,
            "whatsapp_opt_in": True,
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    message_id = f"wamid.stop.{marker}"
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"profile": {"name": "STOP Lead"}}],
                            "messages": [
                                {
                                    "id": message_id,
                                    "from": phone,
                                    "type": "text",
                                    "text": {"body": "STOP"},
                                    "timestamp": "1766700000",
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"pytest-secret", raw, hashlib.sha256).hexdigest()
    response = await client.post(
        "/api/v1/integrations/whatsapp/webhook",
        content=raw,
        headers={"X-Hub-Signature-256": signature, "Content-Type": "application/json"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["received"] == 1
    assert response.json()["opt_outs"] == 1

    refreshed = await client.get(f"/api/v1/crm/leads/{lead_id}", headers=auth)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["whatsapp_opt_in"] is False

    blocked = await client.post(
        "/api/v1/integrations/send",
        headers=auth,
        json={"channel": "whatsapp", "to": phone, "body": "Should be blocked"},
    )
    assert blocked.status_code == 403, blocked.text


@pytest.mark.asyncio
async def test_whatsapp_account_refresh_subscribe_default_and_feature_gate(client, auth, monkeypatch):
    from app.modules.integrations.adapters import WhatsAppCloudAdapter

    marker = uuid4().hex[:10]
    account_res = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=auth,
        json={
            "phone_number_id": f"pn-refresh-{marker}",
            "waba_id": f"waba-refresh-{marker}",
            "access_token": "EAAG-refresh-token-secret",
            "display_phone_number": "+91 90000 00002",
            "is_default": True,
        },
    )
    assert account_res.status_code == 201, account_res.text
    account = account_res.json()

    async def fake_graph_request(self, method, path, *, params=None, json_body=None, base_url=None):
        if path.endswith(f"pn-refresh-{marker}"):
            return {
                "id": f"pn-refresh-{marker}",
                "display_phone_number": "+91 90000 00009",
                "verified_name": "Refreshed Business",
                "quality_rating": {"score": "GREEN"},
                "platform_type": "CLOUD_API",
                "code_verification_status": "VERIFIED",
                "messaging_limit_tier": "TIER_1K",
            }
        if path.endswith("subscribed_apps"):
            if method == "POST":
                return {"success": True}
            return {"data": [{"id": "12345", "name": "Hertex ERP"}]}
        return {"success": True}

    monkeypatch.setattr(WhatsAppCloudAdapter, "graph_request", fake_graph_request)

    refreshed = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/refresh",
        headers=auth,
    )
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["quality_rating"] == "GREEN"
    assert body["messaging_limit_tier"] == "TIER_1K"
    assert body["display_phone_number"] == "+91 90000 00009"
    assert body["provider_metadata"]["health"] == "healthy"

    subscribed = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/subscribe",
        headers=auth,
    )
    assert subscribed.status_code == 200, subscribed.text
    assert subscribed.json()["webhook_subscribed_at"] is not None

    validated = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/validate",
        headers=auth,
    )
    assert validated.status_code == 200, validated.text
    assert validated.json()["webhook_subscribed"] is True

    second_res = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=auth,
        json={
            "phone_number_id": f"pn-second-{marker}",
            "waba_id": f"waba-second-{marker}",
            "access_token": "EAAG-second-token-secret",
            "is_default": False,
        },
    )
    assert second_res.status_code == 201, second_res.text
    second = second_res.json()
    updated = await client.patch(
        f"/api/v1/integrations/whatsapp/accounts/{second['id']}",
        headers=auth,
        json={"is_default": True, "verified_name": "Second Business"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["is_default"] is True
    assert updated.json()["verified_name"] == "Second Business"
    listed = await client.get(
        "/api/v1/integrations/whatsapp/accounts", headers=auth, params={"size": 200}
    )
    first_after = next(item for item in listed.json()["items"] if item["id"] == account["id"])
    assert first_after["is_default"] is False

    try:
        flag = await client.put(
            "/api/v1/settings/values/features.module.marketing.whatsapp.enabled",
            headers=auth,
            json={"value": False, "scope": "tenant", "reason": "test gate"},
        )
        assert flag.status_code == 200, flag.text
        blocked = await client.post(
            "/api/v1/integrations/whatsapp/accounts",
            headers=auth,
            json={
                "phone_number_id": f"pn-blocked-{marker}",
                "waba_id": f"waba-blocked-{marker}",
                "access_token": "EAAG-blocked-token-secret",
            },
        )
        assert blocked.status_code == 403, blocked.text
    finally:
        await client.put(
            "/api/v1/settings/values/features.module.marketing.whatsapp.enabled",
            headers=auth,
            json={"value": True, "scope": "tenant", "reason": "restore test gate"},
        )
        for item in (account, second):
            await client.post(
                f"/api/v1/integrations/whatsapp/accounts/{item['id']}/disconnect",
                headers=auth,
            )


@pytest.mark.asyncio
async def test_whatsapp_status_monotonic_and_remote_mapping_validation(client, auth, monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.modules.integrations.adapters import DeliveryResult, WhatsAppCloudAdapter
    from app.modules.integrations.models import WhatsAppAccount
    from app.modules.integrations.whatsapp_service import process_status_updates
    from app.modules.marketing.models import CampaignRecipient
    from sqlalchemy import select
    from uuid import UUID

    marker = uuid4().hex[:10]
    account_res = await client.post(
        "/api/v1/integrations/whatsapp/accounts",
        headers=auth,
        json={
            "phone_number_id": f"pn-mono-{marker}",
            "waba_id": f"waba-mono-{marker}",
            "access_token": "EAAG-mono-token-secret",
            "is_default": True,
        },
    )
    assert account_res.status_code == 201, account_res.text
    account = account_res.json()

    async def fake_graph_request(self, method, path, *, params=None, json_body=None, base_url=None):
        if method == "GET" and path.endswith("message_templates"):
            return {
                "data": [
                    {
                        "id": f"remote-unmapped-{marker}",
                        "name": f"remote_unmapped_{marker}",
                        "language": "en",
                        "status": "APPROVED",
                        "category": "UTILITY",
                        "components": [{"type": "body", "text": "Hi {{1}}"}],
                    }
                ]
            }
        return {"id": f"meta-tpl-{marker}", "status": "APPROVED"}

    monkeypatch.setattr(WhatsAppCloudAdapter, "graph_request", fake_graph_request)
    synced = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/sync-templates",
        headers=auth,
    )
    assert synced.status_code == 200, synced.text
    assert synced.json()["created"] == 1

    templates = await client.get(
        "/api/v1/marketing/templates", headers=auth, params={"channel": "whatsapp", "size": 200}
    )
    remote_template = next(
        item for item in templates.json()["items"] if item["name"] == f"remote_unmapped_{marker}"
    )
    assert remote_template["latest_version"]["parameter_mapping"]["body"] == ["param_1"]

    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"Mono Lead {marker}",
            "phone": f"9195{uuid4().int % 10**8:08d}",
            "whatsapp_opt_in": True,
            "utm_campaign": marker,
        },
    )
    assert lead.status_code == 201, lead.text
    segment = await client.post(
        "/api/v1/marketing/segments",
        headers=auth,
        json={
            "name": f"Mono Segment {marker}",
            "filters": {
                "entity": "lead",
                "conditions": [{"field": "utm_campaign", "operator": "eq", "value": marker}],
            },
        },
    )
    assert segment.status_code == 201, segment.text
    campaign_res = await client.post(
        "/api/v1/marketing/campaigns",
        headers=auth,
        json={
            "name": f"Mono Campaign {marker}",
            "channel": "whatsapp",
            "segment_id": segment.json()["id"],
            "template_id": remote_template["id"],
            "whatsapp_account_id": account["id"],
            "rate_limit_per_minute": 100,
            "retry_backoff_seconds": 0,
        },
    )
    assert campaign_res.status_code == 201, campaign_res.text
    campaign = campaign_res.json()
    preview = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/preview", headers=auth
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["template_valid"] is False
    assert any("unsupported variables" in err for err in preview.json()["template_errors"])

    mapped = await client.patch(
        f"/api/v1/marketing/templates/{remote_template['id']}",
        headers=auth,
        json={"parameter_mapping": {"body": ["name"]}},
    )
    assert mapped.status_code == 200, mapped.text
    preview2 = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/preview", headers=auth
    )
    assert preview2.status_code == 200, preview2.text
    assert preview2.json()["template_valid"] is True, preview2.text

    approved = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/approve", headers=auth
    )
    assert approved.status_code == 200, approved.text

    async def fake_send_template(self, *, to, name, language, components):
        return DeliveryResult(
            status="sent", external_id=f"wamid.mono.{marker}", detail="accepted"
        )

    monkeypatch.setattr(WhatsAppCloudAdapter, "send_template", fake_send_template)
    launched = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/launch", headers=auth
    )
    assert launched.status_code == 200, launched.text
    processed = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/process", headers=auth
    )
    assert processed.status_code == 200, processed.text
    assert processed.json()["sent"] >= 1, processed.text

    async with AsyncSessionLocal() as db:
        tenant_id = (
            await db.scalar(
                select(WhatsAppAccount).where(WhatsAppAccount.id == UUID(account["id"]))
            )
        ).tenant_id
        wamid = f"wamid.mono.{marker}"
        # Out-of-order: read first, then late sent/delivered. Read must win.
        await process_status_updates(
            db,
            tenant_id,
            [{"id": wamid, "status": "read", "timestamp": "1766703600"}],
        )
        await process_status_updates(
            db,
            tenant_id,
            [
                {"id": wamid, "status": "sent", "timestamp": "1766703500"},
                {"id": wamid, "status": "delivered", "timestamp": "1766703550"},
            ],
        )
        await db.commit()
        recipient = await db.scalar(
            select(CampaignRecipient).where(
                CampaignRecipient.tenant_id == tenant_id,
                CampaignRecipient.provider_message_id == wamid,
            )
        )
        assert recipient is not None
        assert recipient.provider_status == "read"
        assert recipient.status == "read"
        assert recipient.read_at is not None

    from datetime import datetime, timedelta, timezone
    from app.modules.marketing.service import launch_due_campaigns

    scheduled_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    scheduled_res = await client.post(
        "/api/v1/marketing/campaigns",
        headers=auth,
        json={
            "name": f"Scheduled Campaign {marker}",
            "channel": "whatsapp",
            "segment_id": segment.json()["id"],
            "template_id": remote_template["id"],
            "whatsapp_account_id": account["id"],
            "scheduled_at": scheduled_at,
        },
    )
    assert scheduled_res.status_code == 201, scheduled_res.text
    scheduled_campaign = scheduled_res.json()
    scheduled_approved = await client.post(
        f"/api/v1/marketing/campaigns/{scheduled_campaign['id']}/approve",
        headers=auth,
    )
    assert scheduled_approved.status_code == 200, scheduled_approved.text
    async with AsyncSessionLocal() as db:
        scheduler_result = await launch_due_campaigns(
            db, now=datetime.now(timezone.utc) + timedelta(hours=2)
        )
    assert scheduler_result["launched"] >= 1, scheduler_result
    scheduled_after = await client.get(
        f"/api/v1/marketing/campaigns/{scheduled_campaign['id']}", headers=auth
    )
    assert scheduled_after.status_code == 200, scheduled_after.text
    assert scheduled_after.json()["status"] == "running"

    disconnected = await client.post(
        f"/api/v1/integrations/whatsapp/accounts/{account['id']}/disconnect",
        headers=auth,
    )
    assert disconnected.status_code == 200, disconnected.text

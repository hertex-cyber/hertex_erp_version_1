import hashlib
import hmac
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.modules.crm.models import (
    ConsentRecord,
    Engagement,
    Lead,
    LeadTouchpoint,
    OutboxEvent,
)
from app.modules.integrations.models import ChannelMessage
from app.modules.marketing import service as marketing_service
from app.modules.marketing.models import CampaignRecipient


def _lead_payload(marker, **extra):
    payload = {
        "name": f"Marketing Lead {marker[:6]}",
        "email": f"marketing-{marker}-{uuid4().hex[:8]}@example.com",
        "phone": f"9198{uuid4().int % 10**8:08d}",
        "source": "manual",
        "status": "new",
        "utm_campaign": marker,
    }
    payload.update(extra)
    return payload


async def _create_lead(client, auth, marker, **extra):
    response = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker, **extra)
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _capture_consent(client, auth, lead_id, channel="email", status="opted_in"):
    response = await client.post(
        "/api/v1/crm/consent",
        headers=auth,
        json={
            "subject_type": "lead",
            "subject_id": lead_id,
            "channel": channel,
            "purpose": "marketing",
            "status": status,
            "source": "test",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_template(client, auth, marker, **extra):
    payload = {
        "name": f"Template {marker[:8]}",
        "channel": "email",
        "language": "en",
        "subject": "Hello {{name}}",
        "body": "Campaign {{campaign_name}} for {{name}}. Unsubscribe: {{unsubscribe_url}}",
        **extra,
    }
    response = await client.post("/api/v1/marketing/templates", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _approve_template(client, auth, template, provider_status="approved"):
    version_id = template["latest_version"]["id"]
    submitted = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version_id}/submit",
        headers=auth,
    )
    assert submitted.status_code == 200, submitted.text
    approved = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version_id}/approve",
        headers=auth,
        json={"provider_status": provider_status},
    )
    assert approved.status_code == 200, approved.text
    return approved.json()


async def _create_segment(client, auth, marker, filters=None):
    response = await client.post(
        "/api/v1/marketing/segments",
        headers=auth,
        json={"name": f"Segment {marker[:8]}", "filters": filters or {"entity": "lead", "conditions": [{"field": "utm_campaign", "operator": "eq", "value": marker}]}},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_campaign(client, auth, marker, segment_id, template_id, **extra):
    payload = {
        "name": f"Campaign {marker[:8]}",
        "channel": "email",
        "segment_id": segment_id,
        "template_id": template_id,
        **extra,
    }
    response = await client.post("/api/v1/marketing/campaigns", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _prepare_campaign(
    client, auth, marker, *, batch_size=100, rate_limit_per_minute=100, max_attempts=3,
    retry_backoff_seconds=0, quiet_hours=None, channel_window=None,
):
    template = await _create_template(client, auth, marker)
    await _approve_template(client, auth, template)
    segment = await _create_segment(client, auth, marker)
    extra = {
        "batch_size": batch_size,
        "rate_limit_per_minute": rate_limit_per_minute,
        "max_attempts": max_attempts,
        "retry_backoff_seconds": retry_backoff_seconds,
    }
    if quiet_hours is not None:
        extra["quiet_hours"] = quiet_hours
    if channel_window is not None:
        extra["channel_window"] = channel_window
    campaign = await _create_campaign(
        client, auth, marker, segment["id"], template["id"], **extra
    )
    preview = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/preview", headers=auth
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["template_valid"] is True, preview.text
    approved = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/approve", headers=auth
    )
    assert approved.status_code == 200, approved.text
    return template, segment, campaign


async def _launch(client, auth, campaign_id, at=None):
    params = {"at": at} if at else None
    response = await client.post(
        f"/api/v1/marketing/campaigns/{campaign_id}/launch",
        headers=auth,
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _process(client, auth, campaign_id, at=None, limit=None):
    params = {}
    if at:
        params["at"] = at
    if limit is not None:
        params["limit"] = limit
    response = await client.post(
        f"/api/v1/marketing/campaigns/{campaign_id}/process",
        headers=auth,
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _recipients(client, auth, campaign_id):
    response = await client.get(
        f"/api/v1/marketing/campaigns/{campaign_id}/recipients",
        headers=auth,
        params={"size": 200},
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


@pytest.mark.asyncio
async def test_segment_filters_reject_injection_and_escape_like(client, auth):
    marker = uuid4().hex[:10]
    lead = await _create_lead(client, auth, marker, name="Alpha Marketing")
    base = {"name": f"Bad {marker}", "filters": {}}
    invalid_filters = [
        {"entity": "lead", "conditions": [{"field": "status; DROP TABLE crm_leads", "operator": "eq", "value": "new"}]},
        {"entity": "lead", "conditions": [{"field": "status", "operator": "raw", "value": "new"}]},
        {"entity": "lead", "conditions": [{"field": "score", "operator": "eq", "value": "1 OR 1=1"}]},
        {"entity": "lead", "conditions": [{"field": "score", "operator": "contains", "value": "new"}]},
    ]
    for filters in invalid_filters:
        response = await client.post(
            "/api/v1/marketing/segments", headers=auth, json={**base, "filters": filters}
        )
        assert response.status_code == 422, response.text

    literal = await _create_segment(
        client,
        auth,
        marker,
        filters={
            "entity": "lead",
            "conditions": [
                {"field": "utm_campaign", "operator": "eq", "value": marker},
                {"field": "status", "operator": "eq", "value": "new' OR 1=1 --"},
            ],
        },
    )
    preview = await client.get(
        f"/api/v1/marketing/segments/{literal['id']}/preview", headers=auth
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["total"] == 0

    escaped = await _create_segment(
        client,
        auth,
        marker,
        filters={
            "entity": "lead",
            "conditions": [
                {"field": "utm_campaign", "operator": "eq", "value": marker},
                {"field": "name", "operator": "contains", "value": "%"},
            ],
        },
    )
    escaped_preview = await client.get(
        f"/api/v1/marketing/segments/{escaped['id']}/preview", headers=auth
    )
    assert escaped_preview.status_code == 200, escaped_preview.text
    assert escaped_preview.json()["total"] == 0

    valid = await _create_segment(client, auth, marker)
    valid_preview = await client.get(
        f"/api/v1/marketing/segments/{valid['id']}/preview",
        headers=auth,
        params={"channel": "email"},
    )
    assert valid_preview.status_code == 200, valid_preview.text
    body = valid_preview.json()
    assert body["total"] == 1
    assert body["eligible"] == 0
    assert body["excluded"]["consent_required"] == 1
    assert body["items"][0]["recipient_id"] == lead["id"]
    assert any(check["check"] == "consent" and not check["passed"] for check in body["items"][0]["checks"])


@pytest.mark.asyncio
async def test_segment_preview_explains_eligibility_and_detects_segment_drift(client, auth):
    marker = uuid4().hex[:10]
    eligible = await _create_lead(client, auth, marker, name="Optin Marketing")
    missing = await _create_lead(client, auth, marker, name="Missing Marketing")
    opted_out = await _create_lead(client, auth, marker, name="Out Marketing")
    await _capture_consent(client, auth, eligible["id"])
    await _capture_consent(client, auth, opted_out["id"], status="opted_out")

    template = await _create_template(client, auth, marker)
    await _approve_template(client, auth, template)
    segment = await _create_segment(client, auth, marker)
    preview = await client.get(
        f"/api/v1/marketing/segments/{segment['id']}/preview",
        headers=auth,
        params={"channel": "email"},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["total"] == 3
    assert body["eligible"] == 1
    assert body["excluded"] == {"consent_required": 1, "opted_out": 1}
    reasons = {item["recipient_id"]: item["reason"] for item in body["items"]}
    assert reasons[eligible["id"]] == "eligible"
    assert reasons[missing["id"]] == "consent_required"
    assert reasons[opted_out["id"]] == "opted_out"
    assert all(item["checks"] for item in body["items"])

    count = await client.get(
        f"/api/v1/marketing/segments/{segment['id']}/count",
        headers=auth,
        params={"channel": "email"},
    )
    assert count.status_code == 200, count.text
    assert count.json()["eligible"] == 1

    campaign = await _create_campaign(
        client, auth, marker, segment["id"], template["id"]
    )
    campaign_preview = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/preview", headers=auth
    )
    assert campaign_preview.status_code == 200, campaign_preview.text
    assert campaign_preview.json()["template_valid"] is True
    assert campaign_preview.json()["eligible"] == 1
    approved = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/approve", headers=auth
    )
    assert approved.status_code == 200, approved.text

    changed = await client.patch(
        f"/api/v1/marketing/segments/{segment['id']}",
        headers=auth,
        json={
            "filters": {
                "entity": "lead",
                "conditions": [
                    {"field": "utm_campaign", "operator": "eq", "value": marker},
                    {"field": "name", "operator": "starts_with", "value": "Optin"},
                ],
            }
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 2
    conflict = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/launch", headers=auth
    )
    assert conflict.status_code == 409, conflict.text

    repreview = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/preview", headers=auth
    )
    assert repreview.status_code == 200, repreview.text
    assert repreview.json()["segment_version"] == 2
    assert repreview.json()["eligible"] == 1
    launched = await _launch(client, auth, campaign["id"])
    assert launched["total"] == 1
    assert launched["queued"] == 1
    processed = await _process(client, auth, campaign["id"])
    assert processed["sent"] == 1

    recipients = await _recipients(client, auth, campaign["id"])
    assert len(recipients) == 1
    assert recipients[0]["recipient_id"] == eligible["id"]
    assert recipients[0]["status"] == "sent"
    assert missing["id"] not in {item["recipient_id"] for item in recipients}


@pytest.mark.asyncio
async def test_template_validation_versions_and_approval_gate(client, auth):
    marker = uuid4().hex[:10]
    missing_subject = await client.post(
        "/api/v1/marketing/templates",
        headers=auth,
        json={"name": f"No subject {marker}", "channel": "email", "body": "Hello {{name}}"},
    )
    assert missing_subject.status_code == 422, missing_subject.text
    bad_placeholder = await client.post(
        "/api/v1/marketing/templates",
        headers=auth,
        json={
            "name": f"Bad placeholder {marker}",
            "channel": "email",
            "subject": "Hi",
            "body": "Hello {{constructor}}",
        },
    )
    assert bad_placeholder.status_code == 422, bad_placeholder.text

    template = await _create_template(client, auth, marker)
    assert template["latest_version"]["version"] == 1
    assert template["latest_version"]["status"] == "draft"
    await _create_lead(client, auth, marker)
    segment = await _create_segment(client, auth, marker)
    campaign = await _create_campaign(
        client, auth, marker, segment["id"], template["id"]
    )
    blocked = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/approve", headers=auth
    )
    assert blocked.status_code == 422, blocked.text

    version_two = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions",
        headers=auth,
        json={
            "subject": "Version two {{name}}",
            "body": "Updated {{campaign_name}} {{name}} {{unsubscribe_url}}",
            "provider_template_name": "provider_v2",
        },
    )
    assert version_two.status_code == 201, version_two.text
    assert version_two.json()["version"] == 2
    versions = await client.get(
        f"/api/v1/marketing/templates/{template['id']}/versions", headers=auth
    )
    assert versions.status_code == 200, versions.text
    assert [item["version"] for item in versions.json()] == [1, 2]
    current = await client.get(
        f"/api/v1/marketing/templates/{template['id']}", headers=auth
    )
    assert current.status_code == 200, current.text
    assert current.json()["current_version"] == 2
    assert current.json()["latest_version"]["status"] == "draft"

    await _approve_template(client, auth, current.json())
    approved_campaign = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/approve", headers=auth
    )
    assert approved_campaign.status_code == 200, approved_campaign.text
    assert approved_campaign.json()["template_version_id"] == version_two.json()["id"]

    version_three = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions",
        headers=auth,
        json={"subject": "Version three", "body": "Rejected {{name}}"},
    )
    assert version_three.status_code == 201, version_three.text
    submitted = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version_three.json()['id']}/submit",
        headers=auth,
    )
    assert submitted.status_code == 200, submitted.text
    rejected = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version_three.json()['id']}/reject",
        headers=auth,
        json={"reason": "unclear copy"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    reapprove = await client.post(
        f"/api/v1/marketing/templates/{template['id']}/versions/{version_three.json()['id']}/approve",
        headers=auth,
        json={},
    )
    assert reapprove.status_code == 409, reapprove.text


@pytest.mark.asyncio
async def test_rate_limit_pause_resume_and_duplicate_send_prevention(client, auth):
    marker = uuid4().hex[:10]
    for _ in range(2):
        lead = await _create_lead(client, auth, marker)
        await _capture_consent(client, auth, lead["id"])
    _, _, campaign = await _prepare_campaign(
        client, auth, marker, rate_limit_per_minute=1, batch_size=10
    )
    at = "2026-12-20T10:00:00Z"
    launched = await _launch(client, auth, campaign["id"], at=at)
    assert launched["queued"] == 2
    first = await _process(client, auth, campaign["id"], at=at)
    assert first["sent"] == 1
    assert first["throttled"] is True
    assert first["pending"] == 1
    second = await _process(client, auth, campaign["id"], at=at)
    assert second["sent"] == 0
    assert second["throttled"] is True
    assert second["processed"] == 0

    paused = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/pause", headers=auth
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    while_paused = await _process(client, auth, campaign["id"], at=at)
    assert while_paused["processed"] == 0
    assert while_paused["pending"] == 1
    resumed = await client.post(
        f"/api/v1/marketing/campaigns/{campaign['id']}/resume", headers=auth
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "running"
    later = await _process(client, auth, campaign["id"], at="2026-12-20T10:02:00Z")
    assert later["sent"] == 1
    assert later["pending"] == 0
    done = await _process(client, auth, campaign["id"], at="2026-12-20T10:02:00Z")
    assert done["processed"] == 0
    report = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth
    )
    assert report.status_code == 200, report.text
    assert report.json()["sent"] == 2
    assert report.json()["status"] == "completed"
    assert len(await _recipients(client, auth, campaign["id"])) == 2
    async with AsyncSessionLocal() as db:
        message_count = await db.scalar(
            select(func.count(ChannelMessage.id)).where(
                ChannelMessage.related_id == UUID(campaign["id"]),
                ChannelMessage.module == "marketing",
            )
        )
    assert message_count == 2


@pytest.mark.asyncio
async def test_suppression_unsubscribe_and_opt_out(client, auth):
    marker = uuid4().hex[:10]
    unsub_lead = await _create_lead(client, auth, marker)
    suppressed_lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, unsub_lead["id"])
    await _capture_consent(client, auth, suppressed_lead["id"])
    suppression = await client.post(
        "/api/v1/marketing/suppressions",
        headers=auth,
        json={
            "channel": "EMAIL",
            "address": suppressed_lead["email"].upper(),
            "reason": "manual",
            "source": "test",
        },
    )
    assert suppression.status_code == 201, suppression.text
    assert suppression.json()["address"] == suppressed_lead["email"].lower()
    partial = await client.patch(
        f"/api/v1/marketing/suppressions/{suppression.json()['id']}",
        headers=auth,
        json={"notes": "updated note"},
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["notes"] == "updated note"

    _, segment, campaign = await _prepare_campaign(client, auth, marker)
    preview = await client.get(
        f"/api/v1/marketing/segments/{segment['id']}/preview",
        headers=auth,
        params={"channel": "email"},
    )
    assert preview.json()["eligible"] == 1
    assert preview.json()["excluded"]["suppressed"] == 1
    launched = await _launch(client, auth, campaign["id"])
    assert launched["total"] == 2
    assert launched["queued"] == 1
    assert launched["suppressed"] == 1
    processed = await _process(client, auth, campaign["id"])
    assert processed["sent"] == 1

    recipients = await _recipients(client, auth, campaign["id"])
    target = next(item for item in recipients if item["recipient_id"] == unsub_lead["id"])
    assert target["status"] == "sent"
    unsub = await client.get(f"/api/v1/marketing/unsubscribe/{target['unsubscribe_token']}")
    assert unsub.status_code == 200, unsub.text
    assert unsub.json()["status"] == "unsubscribed"
    assert unsub.json()["suppression_created"] is True
    unsub_again = await client.get(f"/api/v1/marketing/unsubscribe/{target['unsubscribe_token']}")
    assert unsub_again.status_code == 200, unsub_again.text
    assert unsub_again.json()["suppression_created"] is False

    after = await client.get(
        f"/api/v1/marketing/segments/{segment['id']}/preview",
        headers=auth,
        params={"channel": "email"},
    )
    assert after.json()["eligible"] == 0
    assert after.json()["excluded"].get("suppressed", 0) == 2
    report = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth
    )
    assert report.status_code == 200, report.text
    assert report.json()["opted_out"] == 1
    async with AsyncSessionLocal() as db:
        consent = await db.scalar(
            select(ConsentRecord)
            .where(
                ConsentRecord.subject_id == UUID(unsub_lead["id"]),
                ConsentRecord.channel == "email",
                ConsentRecord.status == "opted_out",
            )
            .order_by(ConsentRecord.created_at.desc())
        )
        assert consent is not None
        stored_recipient = await db.get(CampaignRecipient, UUID(target["id"]))
        assert stored_recipient is not None
        assert stored_recipient.status == "opted_out"


@pytest.mark.asyncio
async def test_quiet_hours_and_channel_window_defer_delivery(client, auth):
    marker = uuid4().hex[:10]
    lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, lead["id"])
    at = "2026-12-20T12:00:00Z"
    _, _, quiet_campaign = await _prepare_campaign(
        client, auth, marker, quiet_hours={"start": "00:00", "end": "23:59", "timezone": "UTC"}
    )
    launched = await _launch(client, auth, quiet_campaign["id"], at=at)
    assert launched["queued"] == 1
    processed = await _process(client, auth, quiet_campaign["id"], at=at)
    assert processed["sent"] == 0
    assert processed["processed"] == 0
    assert processed["pending"] == 1
    quiet_recipient = (await _recipients(client, auth, quiet_campaign["id"]))[0]
    assert quiet_recipient["status"] == "deferred"
    assert quiet_recipient["reason"] == "quiet_hours"
    assert quiet_recipient["next_attempt_at"].startswith("2026-12-20T23:59")
    quiet_sent = await _process(
        client, auth, quiet_campaign["id"], at="2026-12-20T23:59:00Z"
    )
    assert quiet_sent["sent"] == 1
    assert quiet_sent["pending"] == 0

    marker_two = uuid4().hex[:10]
    lead_two = await _create_lead(client, auth, marker_two)
    await _capture_consent(client, auth, lead_two["id"])
    _, _, window_campaign = await _prepare_campaign(
        client,
        auth,
        marker_two,
        channel_window={"start": "09:00", "end": "10:00", "timezone": "UTC"},
    )
    await _launch(client, auth, window_campaign["id"], at=at)
    window_processed = await _process(client, auth, window_campaign["id"], at=at)
    assert window_processed["sent"] == 0
    assert window_processed["processed"] == 0
    assert window_processed["pending"] == 1
    window_recipient = (await _recipients(client, auth, window_campaign["id"]))[0]
    assert window_recipient["status"] == "deferred"
    assert window_recipient["reason"] == "channel_window"
    assert window_recipient["next_attempt_at"].startswith("2026-12-21T09:00")
    window_sent = await _process(
        client, auth, window_campaign["id"], at="2026-12-21T09:00:00Z"
    )
    assert window_sent["sent"] == 1
    assert window_sent["pending"] == 0


@pytest.mark.asyncio
async def test_partial_failure_retry_dead_letter_and_replay(client, auth, monkeypatch):
    marker = uuid4().hex[:10]
    good = await _create_lead(client, auth, marker)
    bad = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, good["id"])
    await _capture_consent(client, auth, bad["id"])
    _, _, campaign = await _prepare_campaign(
        client, auth, marker, max_attempts=2, retry_backoff_seconds=0
    )
    await _launch(client, auth, campaign["id"])
    real_send = marketing_service.send_message
    failing_address = bad["email"].lower()

    async def flaky_send(db, **kwargs):
        if kwargs["to"] == failing_address:
            raise RuntimeError("provider temporary failure")
        return await real_send(db, **kwargs)

    monkeypatch.setattr(marketing_service, "send_message", flaky_send)
    first = await _process(client, auth, campaign["id"])
    assert first["processed"] == 2
    assert first["sent"] == 1
    assert first["failed"] == 1
    recipients = await _recipients(client, auth, campaign["id"])
    bad_recipient = next(item for item in recipients if item["recipient_id"] == bad["id"])
    assert bad_recipient["status"] == "failed"
    assert bad_recipient["attempts"] == 1

    second = await _process(client, auth, campaign["id"])
    assert second["failed"] == 0
    assert second["dead_lettered"] == 1
    assert second["pending"] == 0
    report = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth
    )
    assert report.json()["dead_letter"] == 1
    assert report.json()["sent"] == 1

    monkeypatch.setattr(marketing_service, "send_message", real_send)
    replayed = await client.post(
        f"/api/v1/marketing/recipients/{bad_recipient['id']}/replay", headers=auth
    )
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["status"] == "queued"
    assert replayed.json()["replay_count"] == 1
    resumed = await _process(client, auth, campaign["id"])
    assert resumed["sent"] == 1
    assert resumed["pending"] == 0
    final_report = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth
    )
    assert final_report.json()["sent"] == 2
    assert final_report.json()["dead_letter"] == 0
    assert len(await _recipients(client, auth, campaign["id"])) == 2
    async with AsyncSessionLocal() as db:
        messages = await db.scalar(
            select(func.count(ChannelMessage.id)).where(
                ChannelMessage.related_id == UUID(campaign["id"]),
                ChannelMessage.module == "marketing",
            )
        )
    assert messages == 2


@pytest.mark.asyncio
async def test_webhooks_signature_dedupe_conversion_attribution_and_failure(client, auth, monkeypatch):
    marker = uuid4().hex[:10]
    lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, lead["id"])
    _, _, campaign = await _prepare_campaign(client, auth, marker)
    await _launch(client, auth, campaign["id"])
    await _process(client, auth, campaign["id"])
    recipient = (await _recipients(client, auth, campaign["id"]))[0]
    assert recipient["status"] == "sent"
    assert recipient["provider_message_id"]

    secret = f"whsec-{marker}"
    monkeypatch.setattr(settings, "MARKETING_WEBHOOK_SECRET", secret)
    events = [
        {
            "event_id": f"delivered-{marker}",
            "external_id": recipient["provider_message_id"],
            "event": "delivered",
        },
        {
            "event_id": f"read-{marker}",
            "external_id": recipient["provider_message_id"],
            "event": "read",
        },
        {
            "event_id": f"converted-{marker}",
            "external_id": recipient["provider_message_id"],
            "event": "converted",
            "value": "1500.50",
            "currency": "INR",
            "reference": f"ORD-{marker}",
            "payload": {"order": f"ORD-{marker}"},
        },
    ]
    raw = json.dumps({"events": events}).encode()
    bad = await client.post(
        "/api/v1/marketing/webhooks/test-provider",
        headers={"X-Marketing-Signature": "sha256=bad"},
        content=raw,
    )
    assert bad.status_code == 403, bad.text
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    response = await client.post(
        "/api/v1/marketing/webhooks/test-provider",
        headers={"X-Marketing-Signature": signature, "Content-Type": "application/json"},
        content=raw,
    )
    assert response.status_code == 200, response.text
    assert response.json()["processed"] == 3
    assert response.json()["duplicates"] == 0
    duplicate = await client.post(
        "/api/v1/marketing/webhooks/test-provider",
        headers={"X-Marketing-Signature": signature, "Content-Type": "application/json"},
        content=raw,
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["processed"] == 0
    assert duplicate.json()["duplicates"] == 3

    report = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth
    )
    assert report.status_code == 200, report.text
    assert report.json()["delivered"] == 1
    assert report.json()["read"] == 1
    assert report.json()["converted"] == 1
    assert float(report.json()["conversion_value"]) == 1500.5
    async with AsyncSessionLocal() as db:
        engagements = await db.scalar(
            select(func.count(Engagement.id)).where(Engagement.lead_id == UUID(lead["id"]))
        )
        touchpoints = await db.scalar(
            select(func.count(LeadTouchpoint.id)).where(
                LeadTouchpoint.lead_id == UUID(lead["id"]),
                LeadTouchpoint.source == "marketing",
            )
        )
        conversion_outbox = await db.scalar(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.event_type == "marketing.conversion",
                OutboxEvent.entity_id == UUID(recipient["id"]),
            )
        )
        stored = await db.get(Lead, UUID(lead["id"]))
    assert engagements == 3
    assert touchpoints == 3
    assert conversion_outbox == 1
    assert stored.engagement_count >= 3
    assert stored.status == "new"
    marker_two = uuid4().hex[:10]
    failing_lead = await _create_lead(client, auth, marker_two)
    await _capture_consent(client, auth, failing_lead["id"])
    _, _, campaign_two = await _prepare_campaign(client, auth, marker_two, max_attempts=1)
    await _launch(client, auth, campaign_two["id"])
    await _process(client, auth, campaign_two["id"])
    recipient_two = (await _recipients(client, auth, campaign_two["id"]))[0]
    failure_raw = json.dumps(
        {
            "events": [
                {
                    "event_id": f"failed-{marker_two}",
                    "external_id": recipient_two["provider_message_id"],
                    "event": "failed",
                    "payload": {"error": "hard bounce"},
                }
            ]
        }
    ).encode()
    failure_sig = "sha256=" + hmac.new(
        secret.encode(), failure_raw, hashlib.sha256
    ).hexdigest()
    failure = await client.post(
        "/api/v1/marketing/webhooks/test-provider",
        headers={"X-Marketing-Signature": failure_sig, "Content-Type": "application/json"},
        content=failure_raw,
    )
    assert failure.status_code == 200, failure.text
    assert failure.json()["processed"] == 1
    failed_recipient = (await _recipients(client, auth, campaign_two["id"]))[0]
    assert failed_recipient["status"] == "dead_letter"
    replayed = await client.post(
        f"/api/v1/marketing/recipients/{recipient_two['id']}/replay", headers=auth
    )
    assert replayed.status_code == 200, replayed.text
    replay_process = await _process(client, auth, campaign_two["id"])
    assert replay_process["sent"] == 1
    assert replay_process["pending"] == 0


@pytest.mark.asyncio
async def test_conversion_api_marks_recipient_and_is_idempotent(client, auth):
    marker = uuid4().hex[:10]
    lead = await _create_lead(client, auth, marker)
    await _capture_consent(client, auth, lead["id"])
    _, _, campaign = await _prepare_campaign(client, auth, marker)
    await _launch(client, auth, campaign["id"])
    await _process(client, auth, campaign["id"])
    recipient = (await _recipients(client, auth, campaign["id"]))[0]
    payload = {
        "recipient_token": recipient["unsubscribe_token"],
        "event_id": f"api-conversion-{marker}",
        "reference": f"API-{marker}",
        "value": "250.25",
        "currency": "INR",
    }
    converted = await client.post(
        "/api/v1/marketing/conversions", headers=auth, json=payload
    )
    assert converted.status_code == 200, converted.text
    assert converted.json()["converted"] is True
    assert converted.json()["duplicate"] is False
    assert float(converted.json()["conversion_value"]) == 250.25
    duplicate = await client.post(
        "/api/v1/marketing/conversions", headers=auth, json=payload
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["duplicate"] is True
    report = await client.get(
        f"/api/v1/marketing/campaigns/{campaign['id']}/report", headers=auth
    )
    assert report.status_code == 200, report.text
    assert report.json()["converted"] == 1
    assert float(report.json()["conversion_value"]) == 250.25
    stored = (await _recipients(client, auth, campaign["id"]))[0]
    assert stored["status"] == "converted"
    assert stored["conversion_reference"] == f"API-{marker}"

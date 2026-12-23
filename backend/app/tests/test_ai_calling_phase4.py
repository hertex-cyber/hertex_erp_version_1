import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.models import CallingCall
from app.modules.ai_calling.worker import dispatch_due_jobs

BASE = "/api/v1/ai-calling"
ENABLED_KEY = "features.module.ai_calling.enabled"
SANDBOX_SECRET = "phase4-sandbox-secret"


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


async def _configure_sandbox(client, headers: dict[str, str]) -> dict:
    response = await client.put(
        f"{BASE}/providers/sandbox/connection",
        headers=headers,
        json={
            "name": "Sandbox provider",
            "config": {"webhook_base_url": "http://hertex.test"},
            "credentials": {"webhook_secret": SANDBOX_SECRET},
        },
    )
    assert response.status_code == 200, response.text
    validated = await client.post(f"{BASE}/providers/sandbox/validate", headers=headers)
    assert validated.status_code == 200, validated.text
    return validated.json()


async def _published_agent(client, headers: dict[str, str]) -> str:
    created = await client.post(
        f"{BASE}/agents",
        headers=headers,
        json={
            "name": "Phase 4 Agent",
            "config": {
                "business_name": "Hertex Industries",
                "identity_disclosure": "This is an AI assistant from Hertex Industries.",
                "calling_objective": "Qualify the enquiry",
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


async def _completed_call(client, headers: dict[str, str], connection_id: str, agent_id: str) -> dict:
    phone = "+919812345678"
    listed_contacts = await client.get(
        f"{BASE}/contacts",
        headers=headers,
        params={"q": phone},
    )
    assert listed_contacts.status_code == 200, listed_contacts.text
    contact_id = next(
        (row["id"] for row in listed_contacts.json() if row["phone"] == phone),
        None,
    )
    if contact_id is None:
        contact = await client.post(
            f"{BASE}/contacts",
            headers=headers,
            json={
                "full_name": "Phase 4 Contact",
                "phone": phone,
                "consent_status": "consented",
                "consent_source": "test fixture",
                "consent_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        assert contact.status_code == 201, contact.text
        contact_id = contact.json()["id"]
    created = await client.post(
        f"{BASE}/calls",
        headers=headers,
        json={
            "agent_id": agent_id,
            "contact_id": contact_id,
            "destination_phone": phone,
            "provider": "sandbox",
            "context": {"source": "phase4-test"},
        },
    )
    assert created.status_code == 201, created.text
    call_id = created.json()["id"]
    async with AsyncSessionLocal() as db:
        await dispatch_due_jobs(db)
    dispatched = await client.get(f"{BASE}/calls/{call_id}", headers=headers)
    assert dispatched.status_code == 200, dispatched.text
    provider_call_id = dispatched.json()["provider_call_id"]
    assert provider_call_id
    payload = json.dumps(
        {
            "provider_call_id": provider_call_id,
            "status": "completed",
            "sequence": 10,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(
        SANDBOX_SECRET.encode("utf-8"), payload, hashlib.sha256
    ).hexdigest()
    webhook = await client.post(
        f"{BASE}/webhooks/sandbox?connection_id={connection_id}",
        content=payload,
        headers={"content-type": "application/json", "x-sandbox-signature": signature},
    )
    assert webhook.status_code == 200, webhook.text
    completed = await client.get(f"{BASE}/calls/{call_id}", headers=headers)
    assert completed.json()["status"] == "completed"
    return completed.json()


def _transcript_payload() -> dict:
    return {
        "source": "manual_test",
        "segments": [
            {
                "sequence": 1,
                "speaker": "customer",
                "start_ms": 0,
                "end_ms": 4200,
                "text": "We need 500 metres of organic cotton fabric for delivery in 30 days.",
                "confidence": 0.93,
            },
            {
                "sequence": 2,
                "speaker": "agent",
                "start_ms": 4300,
                "end_ms": 7000,
                "text": "Would you like a quotation for that requirement?",
                "confidence": 0.97,
            },
            {
                "sequence": 3,
                "speaker": "customer",
                "start_ms": 7100,
                "end_ms": 10200,
                "text": "Yes, please send pricing and implementation support details.",
                "confidence": 0.91,
            },
            {
                "sequence": 4,
                "speaker": "agent",
                "start_ms": 10300,
                "end_ms": 12000,
                "text": "Our team will follow up today.",
                "confidence": 0.95,
            },
        ],
    }


def _assessment_payload(*, low_confidence: bool = False, requires_review: bool = False) -> dict:
    signal_confidence = 0.45 if low_confidence else 0.95
    return {
        "outcome": "qualified",
        "qualification_score": 82,
        "signals": [
            {
                "name": "purchase_intent",
                "value": "high",
                "confidence": signal_confidence,
                "evidence": [
                    {
                        "segment_sequences": [1],
                        "quote": "We need 500 metres of organic cotton fabric",
                    }
                ],
            },
            {
                "name": "quotation_request",
                "value": "yes",
                "confidence": signal_confidence,
                "evidence": [
                    {
                        "segment_sequences": [3],
                        "quote": "Yes, please send pricing and implementation support details",
                    }
                ],
            },
        ],
        "requirements": [
            {
                "text": "Organic cotton fabric",
                "evidence": [
                    {"segment_sequences": [1], "quote": "organic cotton fabric"}
                ],
            }
        ],
        "objections": [],
        "summary": "Customer is interested and requested a quotation.",
        "recommended_next_action": "sales_follow_up",
        "requires_human_review": requires_review,
    }


@pytest.mark.asyncio
async def test_transcript_ingestion_and_evidence_backed_validated_assessment(client):
    headers, _ = await _register_tenant(client, "phase4-valid")
    await _enable(client, headers)
    connection = await _configure_sandbox(client, headers)
    agent_id = await _published_agent(client, headers)
    call = await _completed_call(client, headers, connection["id"], agent_id)

    early = await client.get(f"{BASE}/calls/{call['id']}/transcript", headers=headers)
    assert early.status_code == 200, early.text
    assert early.json()["segment_count"] == 0

    ingested = await client.post(
        f"{BASE}/calls/{call['id']}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert ingested.status_code == 201, ingested.text
    transcript = ingested.json()
    assert transcript["segment_count"] == 4
    assert transcript["duration_ms"] == 12000
    assert transcript["sources"] == ["manual_test"]
    assert "customer: We need 500 metres" in transcript["full_text"]

    duplicate = await client.post(
        f"{BASE}/calls/{call['id']}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    assert duplicate.status_code == 201, duplicate.text
    assert duplicate.json()["segment_count"] == 4

    update_payload = _transcript_payload()
    update_payload["segments"][3]["text"] = "Our sales team will follow up today."
    corrected = await client.post(
        f"{BASE}/calls/{call['id']}/transcript",
        headers=headers,
        json=update_payload,
    )
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()["segments"][3]["text"] == "Our sales team will follow up today."

    assessment = await client.post(
        f"{BASE}/calls/{call['id']}/assessments",
        headers=headers,
        json=_assessment_payload(),
    )
    assert assessment.status_code == 201, assessment.text
    body = assessment.json()
    assert body["status"] == "validated"
    assert body["low_confidence"] is False
    assert body["requires_human_review"] is False
    assert body["confidence_threshold"] == 0.75
    assert body["confidence"] == 0.8075
    assert body["signals"][0]["evidence"][0]["segment_sequences"] == [1]
    assert body["summary"].startswith("Customer is interested")

    call_after = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert call_after.json()["status"] == "assessed"
    events = await client.get(f"{BASE}/calls/{call['id']}/events", headers=headers)
    states = [(event["from_state"], event["to_state"]) for event in events.json()]
    assert ("completed", "processing") in states
    assert ("processing", "assessed") in states

    fetched = await client.get(f"{BASE}/calls/{call['id']}/assessment", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["id"] == body["id"]
    review = await client.post(
        f"{BASE}/calls/{call['id']}/assessment/review",
        headers=headers,
        json={"decision": "approved", "notes": "Already validated"},
    )
    assert review.status_code == 409, review.text

    other_headers, _ = await _register_tenant(client, "phase4-other")
    await _enable(client, other_headers)
    assert (
        await client.get(f"{BASE}/calls/{call['id']}/transcript", headers=other_headers)
    ).status_code == 404
    assert (
        await client.get(f"{BASE}/calls/{call['id']}/assessment", headers=other_headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_low_confidence_assessment_requires_human_review_approve_and_reject(client):
    headers, _ = await _register_tenant(client, "phase4-review")
    await _enable(client, headers)
    connection = await _configure_sandbox(client, headers)
    agent_id = await _published_agent(client, headers)

    call = await _completed_call(client, headers, connection["id"], agent_id)
    await client.post(
        f"{BASE}/calls/{call['id']}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    low = await client.post(
        f"{BASE}/calls/{call['id']}/assessments",
        headers=headers,
        json=_assessment_payload(low_confidence=True),
    )
    assert low.status_code == 201, low.text
    low_body = low.json()
    assert low_body["status"] == "needs_review"
    assert low_body["low_confidence"] is True
    assert low_body["requires_human_review"] is True
    assert low_body["confidence"] < 0.75
    call_processing = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert call_processing.json()["status"] == "processing"

    approved = await client.post(
        f"{BASE}/calls/{call['id']}/assessment/review",
        headers=headers,
        json={"decision": "approved", "notes": "Verified against the transcript."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "reviewed"
    assert approved.json()["review_decision"] == "approved"
    assert approved.json()["reviewed_at"] is not None
    assert approved.json()["reviewed_by_id"] is not None
    call_assessed = await client.get(f"{BASE}/calls/{call['id']}", headers=headers)
    assert call_assessed.json()["status"] == "assessed"

    second = await _completed_call(client, headers, connection["id"], agent_id)
    await client.post(
        f"{BASE}/calls/{second['id']}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    rejected = await client.post(
        f"{BASE}/calls/{second['id']}/assessments",
        headers=headers,
        json=_assessment_payload(low_confidence=True),
    )
    assert rejected.status_code == 201, rejected.text
    bad_review = await client.post(
        f"{BASE}/calls/{second['id']}/assessment/review",
        headers=headers,
        json={"decision": "rejected", "notes": ""},
    )
    assert bad_review.status_code == 422, bad_review.text
    review_rejected = await client.post(
        f"{BASE}/calls/{second['id']}/assessment/review",
        headers=headers,
        json={"decision": "rejected", "notes": "Evidence is contradictory."},
    )
    assert review_rejected.status_code == 200, review_rejected.text
    assert review_rejected.json()["status"] == "rejected"
    assert review_rejected.json()["review_decision"] == "rejected"
    second_call = await client.get(f"{BASE}/calls/{second['id']}", headers=headers)
    assert second_call.json()["status"] == "assessment_failed"


@pytest.mark.asyncio
async def test_assessment_failures_are_explicit_and_retention_purge(client):
    headers, _ = await _register_tenant(client, "phase4-fail")
    await _enable(client, headers)
    connection = await _configure_sandbox(client, headers)
    agent_id = await _published_agent(client, headers)

    missing_call = await _completed_call(client, headers, connection["id"], agent_id)
    missing = await client.post(
        f"{BASE}/calls/{missing_call['id']}/assessments",
        headers=headers,
        json=_assessment_payload(),
    )
    assert missing.status_code == 422, missing.text
    missing_assessment = await client.get(
        f"{BASE}/calls/{missing_call['id']}/assessment", headers=headers
    )
    assert missing_assessment.status_code == 200, missing_assessment.text
    assert missing_assessment.json()["status"] == "failed"
    assert missing_assessment.json()["error_code"] == "transcript_missing"
    missing_call_after = await client.get(
        f"{BASE}/calls/{missing_call['id']}", headers=headers
    )
    assert missing_call_after.json()["status"] == "assessment_failed"

    bad_call = await _completed_call(client, headers, connection["id"], agent_id)
    await client.post(
        f"{BASE}/calls/{bad_call['id']}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    bad_payload = _assessment_payload()
    bad_payload["signals"][0]["evidence"][0]["quote"] = "This quote is not in the call"
    bad_evidence = await client.post(
        f"{BASE}/calls/{bad_call['id']}/assessments",
        headers=headers,
        json=bad_payload,
    )
    assert bad_evidence.status_code == 422, bad_evidence.text
    bad_assessment = await client.get(
        f"{BASE}/calls/{bad_call['id']}/assessment", headers=headers
    )
    assert bad_assessment.json()["status"] == "failed"
    assert bad_assessment.json()["error_code"] == "assessment_evidence_invalid"

    retention_call = await _completed_call(client, headers, connection["id"], agent_id)
    await client.post(
        f"{BASE}/calls/{retention_call['id']}/transcript",
        headers=headers,
        json=_transcript_payload(),
    )
    valid = await client.post(
        f"{BASE}/calls/{retention_call['id']}/assessments",
        headers=headers,
        json=_assessment_payload(),
    )
    assert valid.status_code == 201, valid.text
    retention_setting = await client.put(
        "/api/v1/settings/values/ai_calling.retention.transcript_days",
        headers=headers,
        json={"value": 1, "scope": "tenant"},
    )
    assert retention_setting.status_code == 200, retention_setting.text
    async with AsyncSessionLocal() as db:
        stored_call = await db.scalar(
            select(CallingCall).where(CallingCall.id == UUID(retention_call["id"]))
        )
        assert stored_call is not None
        stored_call.ended_at = datetime.now(timezone.utc) - timedelta(days=2)
        await db.commit()

    purged = await client.post(f"{BASE}/retention/purge", headers=headers)
    assert purged.status_code == 200, purged.text
    purge_body = purged.json()
    assert purge_body["retention_days"] == 1
    assert purge_body["calls_affected"] >= 1
    assert purge_body["segments_deleted"] >= 4
    assert purge_body["assessments_deleted"] >= 1

    transcript_after = await client.get(
        f"{BASE}/calls/{retention_call['id']}/transcript", headers=headers
    )
    assert transcript_after.json()["segment_count"] == 0
    assessment_after = await client.get(
        f"{BASE}/calls/{retention_call['id']}/assessment", headers=headers
    )
    assert assessment_after.status_code == 404
    call_still_exists = await client.get(
        f"{BASE}/calls/{retention_call['id']}", headers=headers
    )
    assert call_still_exists.status_code == 200

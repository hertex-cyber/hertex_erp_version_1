from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import Contact


async def _lead_and_deal(client, auth, *, amount="100000", source="website", campaign=None):
    marker = uuid4().hex[:8]
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"E2E Lead {marker}",
            "company_name": f"E2E Co {marker}",
            "email": f"e2e-{marker}@example.com",
            "phone": f"9188{marker[:8]}",
            "source": source,
            "utm_campaign": campaign or f"campaign-{marker}",
            "estimated_value": amount,
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]
    converted = await client.post(
        f"/api/v1/crm/leads/{lead_id}/convert",
        headers=auth,
        json={"deal_name": f"E2E Deal {marker}", "stage": "qualification", "amount": amount},
    )
    assert converted.status_code == 200, converted.text
    return lead_id, converted.json()["deal_id"]


async def _add_activity(client, auth, deal_id, *, subject="Discovery call", due_at=None):
    payload = {
        "subject": subject,
        "activity_type": "call",
        "related_entity": "deal",
        "related_id": deal_id,
    }
    if due_at is not None:
        payload["due_at"] = due_at.isoformat()
    response = await client.post("/api/v1/crm/activities", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_deal_guards_handoff_and_reopen(client, auth):
    lead_id, deal_id = await _lead_and_deal(client, auth)

    early = await client.post(f"/api/v1/crm/deals/{deal_id}/win", headers=auth, json={})
    assert early.status_code == 422

    stages = await client.get("/api/v1/crm/stages", headers=auth, params={"size": 100})
    assert stages.status_code == 200
    won_stage = next(row for row in stages.json()["items"] if row["is_won"])
    terminal_advance = await client.post(
        f"/api/v1/crm/deals/{deal_id}/advance",
        headers=auth,
        json={"stage_id": won_stage["id"]},
    )
    assert terminal_advance.status_code == 422

    await _add_activity(client, auth, deal_id)
    won = await client.post(f"/api/v1/crm/deals/{deal_id}/win", headers=auth, json={})
    assert won.status_code == 200, won.text
    first = won.json()
    assert first["won_at"] is not None

    again = await client.post(f"/api/v1/crm/deals/{deal_id}/win", headers=auth, json={})
    assert again.status_code == 200
    assert again.json()["won_at"].rstrip("Z") == first["won_at"].rstrip("Z")

    handoff = await client.post(
        f"/api/v1/crm/deals/{deal_id}/handoff",
        headers=auth,
        json={"idempotency_key": f"handoff-{deal_id}"},
    )
    assert handoff.status_code == 200, handoff.text
    first_handoff = handoff.json()
    assert first_handoff["status"] == "completed"
    assert first_handoff["customer_id"]

    repeat = await client.post(
        f"/api/v1/crm/deals/{deal_id}/handoff",
        headers=auth,
        json={"idempotency_key": f"handoff-{deal_id}"},
    )
    assert repeat.status_code == 200
    assert repeat.json()["customer_id"] == first_handoff["customer_id"]

    state = await client.get(f"/api/v1/crm/deals/{deal_id}/handoff", headers=auth)
    assert state.status_code == 200
    assert state.json()["customer_id"] == first_handoff["customer_id"]

    ordered = await client.post(
        f"/api/v1/crm/deals/{deal_id}/handoff",
        headers=auth,
        json={"idempotency_key": f"handoff-order-{deal_id}", "create_order": True},
    )
    assert ordered.status_code == 200, ordered.text
    assert ordered.json()["sales_order_id"]
    assert ordered.json()["customer_id"] == first_handoff["customer_id"]

    reopened = await client.post(
        f"/api/v1/crm/deals/{deal_id}/reopen",
        headers=auth,
        json={"stage": "negotiation", "reason": "Customer requested changes"},
    )
    assert reopened.status_code == 200, reopened.text
    body = reopened.json()
    assert body["won_at"] is None
    assert body["stage"] == "negotiation"

    lead = await client.get(f"/api/v1/crm/leads/{lead_id}", headers=auth)
    assert lead.status_code == 200
    assert lead.json()["status"] == "negotiation"


@pytest.mark.asyncio
async def test_lose_requires_reason(client, auth):
    _, deal_id = await _lead_and_deal(client, auth, amount="5000")
    missing = await client.post(
        f"/api/v1/crm/deals/{deal_id}/lose", headers=auth, json={"reason": ""}
    )
    assert missing.status_code == 422
    lost = await client.post(
        f"/api/v1/crm/deals/{deal_id}/lose",
        headers=auth,
        json={"reason": "Budget frozen"},
    )
    assert lost.status_code == 200, lost.text
    assert lost.json()["lost_reason"] == "Budget frozen"


@pytest.mark.asyncio
async def test_activity_work_queue_lifecycle(client, auth):
    lead_id, deal_id = await _lead_and_deal(client, auth)
    overdue_due = datetime.now(timezone.utc) - timedelta(days=1)
    activity = await _add_activity(client, auth, deal_id, due_at=overdue_due)

    queue = await client.get("/api/v1/crm/activities/work-queue", headers=auth)
    assert queue.status_code == 200, queue.text
    assert queue.json()["overdue_count"] >= 1
    assert any(row["id"] == activity["id"] for row in queue.json()["overdue"])

    no_outcome = await client.post(
        f"/api/v1/crm/activities/{activity['id']}/complete", headers=auth, json={}
    )
    assert no_outcome.status_code == 422

    completed = await client.post(
        f"/api/v1/crm/activities/{activity['id']}/complete",
        headers=auth,
        json={"outcome": "connected", "notes": "Interested"},
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["completed_at"] is not None

    lead = await client.get(f"/api/v1/crm/leads/{lead_id}", headers=auth)
    assert lead.json()["engagement_count"] >= 1

    planned = await _add_activity(client, auth, deal_id, subject="Send brochure")
    cancelled = await client.post(
        f"/api/v1/crm/activities/{planned['id']}/cancel",
        headers=auth,
        json={"notes": "Not needed"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    complete_cancelled = await client.post(
        f"/api/v1/crm/activities/{planned['id']}/complete",
        headers=auth,
        json={"outcome": "done"},
    )
    assert complete_cancelled.status_code == 409

    reminded = await client.post(
        f"/api/v1/crm/activities/{activity['id']}/remind", headers=auth
    )
    assert reminded.status_code == 409


@pytest.mark.asyncio
async def test_territory_quota_commission_and_reports(client, auth):
    marker = uuid4().hex[:6]
    territory = await client.post(
        "/api/v1/crm/territories",
        headers=auth,
        json={
            "name": f"West {marker}",
            "code": f"west-{marker}",
            "criteria": {"utm_campaign": f"camp-{marker}"},
            "priority": 10,
        },
    )
    assert territory.status_code == 201, territory.text
    territory_id = territory.json()["id"]

    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"Territory Lead {marker}",
            "email": f"territory-{marker}@example.com",
            "source": "website",
            "utm_campaign": f"camp-{marker}",
            "estimated_value": "50000",
        },
    )
    assert lead.status_code == 201, lead.text
    assert lead.json()["territory_id"] == territory_id

    today = date.today()
    quota = await client.post(
        "/api/v1/crm/quotas",
        headers=auth,
        json={
            "name": f"Q {marker}",
            "territory_id": territory_id,
            "period_start": (today - timedelta(days=1)).isoformat(),
            "period_end": (today + timedelta(days=1)).isoformat(),
            "target_amount": "100000",
            "target_count": 1,
        },
    )
    assert quota.status_code == 201, quota.text

    rule = await client.post(
        "/api/v1/crm/commission-rules",
        headers=auth,
        json={
            "name": f"Rule {marker}",
            "territory_id": territory_id,
            "rate_pct": "10",
            "min_amount": "0",
        },
    )
    assert rule.status_code == 201, rule.text

    converted = await client.post(
        f"/api/v1/crm/leads/{lead.json()['id']}/convert",
        headers=auth,
        json={"deal_name": f"Territory Deal {marker}", "stage": "qualification", "amount": "100000"},
    )
    assert converted.status_code == 200, converted.text
    deal_id = converted.json()["deal_id"]
    deal = await client.get(f"/api/v1/crm/deals/{deal_id}", headers=auth)
    assert deal.json()["territory_id"] == territory_id

    await _add_activity(client, auth, deal_id)
    won = await client.post(f"/api/v1/crm/deals/{deal_id}/win", headers=auth, json={})
    assert won.status_code == 200, won.text

    commissions = await client.get("/api/v1/crm/commissions", headers=auth)
    assert commissions.status_code == 200, commissions.text
    row = next(c for c in commissions.json()["items"] if c["deal_id"] == deal_id)
    assert row["status"] == "pending"
    assert row["commission_amount"] == "10000.00"

    approved = await client.post(
        f"/api/v1/crm/commissions/{row['id']}/status",
        headers=auth,
        json={"status": "approved"},
    )
    assert approved.status_code == 200
    paid = await client.post(
        f"/api/v1/crm/commissions/{row['id']}/status",
        headers=auth,
        json={"status": "paid"},
    )
    assert paid.status_code == 200
    assert paid.json()["status"] == "paid"

    reports = await client.get("/api/v1/crm/reports/quotas", headers=auth)
    assert reports.status_code == 200, reports.text
    quota_row = next(q for q in reports.json()["quotas"] if q["quota_id"] == quota.json()["id"])
    assert quota_row["achieved_amount"] == "100000.00"
    assert quota_row["attainment_pct"] == 100.0

    commission_report = await client.get("/api/v1/crm/reports/commissions", headers=auth)
    assert commission_report.status_code == 200
    assert float(commission_report.json()["total_paid"]) >= 10000.0

    funnel = await client.get("/api/v1/crm/reports/funnel", headers=auth)
    assert funnel.status_code == 200
    assert funnel.json()["deals_won"] >= 1
    assert isinstance(funnel.json()["win_loss_reasons"], list)

    attribution = await client.get("/api/v1/crm/reports/attribution", headers=auth)
    assert attribution.status_code == 200
    source_row = next(
        row for row in attribution.json()["by_source"] if row["source"] == "website"
    )
    assert source_row["leads"] >= 1
    campaign_row = next(
        row
        for row in attribution.json()["by_campaign"]
        if row["campaign"] == f"camp-{marker}"
    )
    assert campaign_row["won_deals"] >= 1

    reopened = await client.post(
        f"/api/v1/crm/deals/{deal_id}/reopen",
        headers=auth,
        json={"reason": "Reopened for renegotiation"},
    )
    assert reopened.status_code == 200, reopened.text
    reversed_row = await client.get(
        "/api/v1/crm/commissions", headers=auth, params={"deal_id": deal_id}
    )
    assert reversed_row.json()["items"][0]["status"] == "reversed"


@pytest.mark.asyncio
async def test_contact_dedupe_and_merge(client, auth):
    marker = uuid4().hex[:8]
    primary = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={"first_name": "Asha", "email": f"dup-{marker}@example.com", "phone": f"9191{marker[:8]}"},
    )
    assert primary.status_code == 201, primary.text
    duplicate = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={"first_name": "Asha Copy", "email": f"dup-{marker}@example.com"},
    )
    assert duplicate.status_code == 409, duplicate.text

    async with AsyncSessionLocal() as db:
        primary_row = await db.scalar(
            select(Contact).where(Contact.id == UUID(primary.json()["id"]))
        )
        assert primary_row is not None
        duplicate_row = Contact(
            tenant_id=primary_row.tenant_id,
            created_by_id=primary_row.created_by_id,
            first_name="Asha Copy",
            email=f"dup-{marker}@example.com",
            dedupe_key=primary_row.dedupe_key,
        )
        db.add(duplicate_row)
        await db.commit()
        await db.refresh(duplicate_row)
        duplicate_id = str(duplicate_row.id)

    dupes = await client.get(
        "/api/v1/crm/contacts/duplicates", headers=auth, params={"size": 200}
    )
    assert dupes.status_code == 200, dupes.text
    ids = {row["id"] for row in dupes.json()["items"]}
    assert {primary.json()["id"], duplicate_id} <= ids

    merged = await client.post(
        f"/api/v1/crm/contacts/{primary.json()['id']}/merge",
        headers=auth,
        json={"duplicate_id": duplicate_id},
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["is_active"] is True


@pytest.mark.asyncio
async def test_email_tracking_and_journey_enrollment(client, auth):
    marker = uuid4().hex[:6]
    journey = await client.post(
        "/api/v1/crm/journeys",
        headers=auth,
        json={
            "name": f"Welcome {marker}",
            "trigger_event": "lead.created",
            "status": "active",
            "conditions": {"source": "website"},
            "steps": [
                {
                    "action": "create_activity",
                    "subject": f"Welcome call {marker}",
                    "activity_type": "call",
                    "due_in_days": 1,
                }
            ],
        },
    )
    assert journey.status_code == 201, journey.text
    journey_id = journey.json()["id"]

    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": f"Journey Lead {marker}",
            "email": f"journey-{marker}@example.com",
            "source": "website",
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    enrollments = await client.get(
        "/api/v1/crm/journey-enrollments",
        headers=auth,
        params={"journey_id": journey_id, "lead_id": lead_id},
    )
    assert enrollments.status_code == 200, enrollments.text
    assert enrollments.json()["total"] >= 1
    enrollment = enrollments.json()["items"][0]
    assert enrollment["status"] == "active"

    processed = await client.post("/api/v1/crm/journeys/process", headers=auth)
    assert processed.status_code == 200, processed.text
    assert processed.json()["processed"] >= 1

    enrollments_after = await client.get(
        "/api/v1/crm/journey-enrollments",
        headers=auth,
        params={"journey_id": journey_id, "lead_id": lead_id},
    )
    assert enrollments_after.json()["items"][0]["status"] == "completed"

    activities = await client.get(
        "/api/v1/crm/activities", headers=auth, params={"size": 200}
    )
    assert any(row["subject"] == f"Welcome call {marker}" for row in activities.json()["items"])

    sent = await client.post(
        "/api/v1/crm/engagements/email",
        headers=auth,
        json={
            "lead_id": lead_id,
            "subject": f"Offer {marker}",
            "body": "Here is your offer",
            "link_url": "https://example.com/offer",
        },
    )
    assert sent.status_code == 201, sent.text
    tracking = sent.json()
    tracking_id = tracking["tracking_id"]

    pixel = await client.get(tracking["pixel_url"])
    assert pixel.status_code == 200
    assert pixel.headers["content-type"].startswith("image/gif")

    click = await client.get(tracking["click_url"], follow_redirects=False)
    assert click.status_code in {302, 307}
    assert click.headers["location"] == "https://example.com/offer"

    unsub = await client.get(tracking["unsubscribe_url"])
    assert unsub.status_code == 200
    assert unsub.json()["status"] == "unsubscribed"

    events = await client.get(
        "/api/v1/crm/email-events",
        headers=auth,
        params={"tracking_id": tracking_id, "size": 50},
    )
    assert events.status_code == 200, events.text
    kinds = {row["event_type"] for row in events.json()["items"]}
    assert {"sent", "opened", "clicked", "unsubscribed"} <= kinds

    consent = await client.get(
        f"/api/v1/crm/consent/lead/{lead_id}",
        headers=auth,
        params={"channel": "email"},
    )
    assert consent.json()["status"] == "revoked"


@pytest.mark.asyncio
async def test_consent_unknown_blocks_and_inbound_window_allows(client, auth):
    marker = uuid4().hex[:8]
    phone = f"9192{marker[:8]}"
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": f"Window Lead {marker}", "phone": phone},
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    unknown = await client.post(
        "/api/v1/crm/consent",
        headers=auth,
        json={
            "subject_type": "lead",
            "subject_id": lead_id,
            "channel": "whatsapp",
            "status": "unknown",
            "source": "import",
        },
    )
    assert unknown.status_code == 201, unknown.text
    blocked = await client.post(
        "/api/v1/integrations/send",
        headers=auth,
        json={"channel": "whatsapp", "to": phone, "body": "Are you there?"},
    )
    assert blocked.status_code == 403

    engagement = await client.post(
        "/api/v1/crm/engagements",
        headers=auth,
        json={
            "channel": "whatsapp",
            "direction": "inbound",
            "lead_id": lead_id,
            "summary": "Customer replied on WhatsApp",
        },
    )
    assert engagement.status_code == 201, engagement.text
    allowed = await client.post(
        "/api/v1/integrations/send",
        headers=auth,
        json={"channel": "whatsapp", "to": phone, "body": "Thanks for the reply"},
    )
    assert allowed.status_code == 200, allowed.text

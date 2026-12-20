from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import OutboxEvent
from app.modules.identity.models import User
from app.modules.integrations.models import ChannelMessage
from app.modules.projects import models as pm
from app.modules.sales.models import Customer
from app.modules.support.models import (
    SupportTicketEvent,
    Ticket,
    TicketMessage,
)
from app.modules.support.service import add_business_minutes


async def _admin_context():
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        return admin.tenant_id, admin.id


async def _make_teammate(tenant_id):
    marker = uuid4().hex
    user = User(
        tenant_id=tenant_id,
        email=f"support-{marker}@example.com",
        hashed_password="not-used",
        full_name=f"Support Teammate {marker[:6]}",
        is_active=True,
    )
    async with AsyncSessionLocal() as db:
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user.id


async def _create_customer(tenant_id, phone, marker):
    customer = Customer(
        tenant_id=tenant_id,
        code=f"CUST-{marker[:8].upper()}",
        name=f"Journey Customer {marker[:6]}",
        email=f"customer-{marker}@example.com",
        phone=phone,
    )
    async with AsyncSessionLocal() as db:
        db.add(customer)
        await db.commit()
        await db.refresh(customer)
    return customer


async def _create_policy(client, auth, marker, **extra):
    payload = {
        "name": f"SLA {marker[:8]}",
        "priority": "high",
        "channel": "email",
        "first_response_minutes": 60,
        "resolution_minutes": 240,
        "reopen_window_hours": 168,
        **extra,
    }
    response = await client.post("/api/v1/support/sla-policies", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_ticket(client, auth, marker, **extra):
    payload = {
        "subject": f"Support issue {marker}",
        "description": f"Customer issue body {marker}",
        "requester_name": "Customer One",
        "requester_email": f"customer-{marker}@example.com",
        "channel": "email",
        "priority": "medium",
        **extra,
    }
    response = await client.post("/api/v1/support/tickets", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _ticket(ticket_id):
    async with AsyncSessionLocal() as db:
        return await db.get(Ticket, UUID(ticket_id))


async def _messages_for_ticket(ticket_id):
    async with AsyncSessionLocal() as db:
        return list(
            (
                await db.scalars(
                    select(TicketMessage).where(TicketMessage.ticket_id == UUID(ticket_id))
                )
            ).all()
        )


@pytest.mark.asyncio
async def test_sla_business_hours_boundary_and_ticket_computation(client, auth):
    calendar = {
        "workdays": [0, 1, 2, 3, 4],
        "start": "09:00",
        "end": "17:00",
        "timezone": "UTC",
        "holidays": [],
    }
    friday = datetime(2026, 12, 18, 16, 0, tzinfo=timezone.utc)
    assert add_business_minutes(
        friday, 120, calendar=calendar, business_hours_only=True
    ) == datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    monday_early = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    assert add_business_minutes(
        monday_early, 60, calendar=calendar, business_hours_only=True
    ) == datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    monday_late = datetime(2026, 12, 21, 16, 30, tzinfo=timezone.utc)
    assert add_business_minutes(
        monday_late, 60, calendar=calendar, business_hours_only=True
    ) == datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
    holiday_calendar = {**calendar, "holidays": ["2026-12-21"]}
    assert add_business_minutes(
        friday, 120, calendar=holiday_calendar, business_hours_only=True
    ) == datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)

    marker = uuid4().hex[:10]
    policy = await _create_policy(
        client,
        auth,
        marker,
        priority="urgent",
        channel="email",
        business_hours_only=True,
        business_calendar=calendar,
    )
    ticket = await _create_ticket(
        client, auth, marker, priority="urgent", channel="email"
    )
    assert ticket["sla_policy_id"] == policy["id"]
    assert ticket["sla_started_at"] is not None
    assert ticket["first_response_due_at"] is not None
    assert ticket["sla_due_at"] is not None
    assert ticket["resolution_window_minutes"] == 240


@pytest.mark.asyncio
async def test_sla_breach_escalates_without_online_agent_and_is_idempotent(client, auth):
    tenant_id, admin_id = await _admin_context()
    marker = uuid4().hex[:10]
    policy = await _create_policy(
        client,
        auth,
        marker,
        priority="high",
        channel="email",
        first_response_minutes=1,
        resolution_minutes=1,
        escalation_user_id=str(admin_id),
    )
    queue = await client.post(
        "/api/v1/support/queues",
        headers=auth,
        json={
            "name": f"Night queue {marker}",
            "code": f"NIGHT-{marker}",
            "channels": ["email"],
            "skills": ["night"],
            "strategy": "round_robin",
            "priority": 100,
        },
    )
    assert queue.status_code == 201, queue.text
    member = await client.post(
        f"/api/v1/support/queues/{queue.json()['id']}/members",
        headers=auth,
        json={"user_id": str(admin_id), "skills": ["night"], "is_available": False, "capacity": 5},
    )
    assert member.status_code == 201, member.text
    ticket = await _create_ticket(
        client, auth, marker, priority="high", channel="email", required_skills=["night"]
    )
    assert ticket["assignee_id"] is None
    assert ticket["queue_id"] == queue.json()["id"]

    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with AsyncSessionLocal() as db:
        row = await db.get(Ticket, UUID(ticket["id"]))
        row.first_response_due_at = past
        row.sla_due_at = past
        await db.commit()

    first = await client.post("/api/v1/support/sla/process", headers=auth)
    assert first.status_code == 200, first.text
    assert first.json()["first_response"] >= 1
    assert first.json()["resolution"] >= 1

    refreshed = await _ticket(ticket["id"])
    assert refreshed.status == "escalated"
    assert refreshed.breached_at is not None
    assert refreshed.first_response_breached_at is not None
    assert refreshed.resolution_breached_at is not None
    assert refreshed.escalated_at is not None
    assert str(refreshed.escalated_to_id) == str(admin_id)
    assert refreshed.sla_policy_id == UUID(policy["id"])

    async with AsyncSessionLocal() as db:
        events = list(
            (
                await db.scalars(
                    select(SupportTicketEvent).where(
                        SupportTicketEvent.ticket_id == UUID(ticket["id"])
                    )
                )
            ).all()
        )
        assert len([e for e in events if e.event_type == "sla_breached"]) == 2
        assert len([e for e in events if e.event_type == "escalated"]) == 1
        outbox = list(
            (
                await db.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.entity_id == UUID(ticket["id"]),
                        OutboxEvent.event_type == "support.ticket.sla_breached",
                    )
                )
            ).all()
        )
        assert len(outbox) == 2
        assert all(row.tenant_id == tenant_id for row in outbox)

    second = await client.post("/api/v1/support/sla/process", headers=auth)
    assert second.status_code == 200, second.text
    assert second.json()["breached"] == 0
    async with AsyncSessionLocal() as db:
        events_after = list(
            (
                await db.scalars(
                    select(SupportTicketEvent).where(
                        SupportTicketEvent.ticket_id == UUID(ticket["id"]),
                        SupportTicketEvent.event_type == "sla_breached",
                    )
                )
            ).all()
        )
        assert len(events_after) == 2
    report = await client.get("/api/v1/support/reports/sla", headers=auth)
    assert report.status_code == 200, report.text
    assert report.json()["breached_tickets"] >= 1


@pytest.mark.asyncio
async def test_internal_note_never_external_and_attachment_security(client, auth):
    marker = uuid4().hex[:10]
    ticket = await _create_ticket(client, auth, marker, channel="email")
    safe = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/attachments",
        headers=auth,
        json={
            "filename": "../../evil.pdf",
            "content_type": "application/pdf",
            "size_bytes": 128,
            "storage_key": f"s3/{marker}/evil.pdf",
        },
    )
    assert safe.status_code == 201, safe.text
    assert safe.json()["filename"] == "evil.pdf"
    blocked = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/attachments",
        headers=auth,
        json={
            "filename": "payload.exe",
            "content_type": "application/octet-stream",
            "size_bytes": 128,
            "storage_key": "s3/payload.exe",
        },
    )
    assert blocked.status_code == 422, blocked.text
    pending = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/attachments",
        headers=auth,
        json={
            "filename": "pending.pdf",
            "content_type": "application/pdf",
            "size_bytes": 128,
            "storage_key": "s3/pending.pdf",
            "scan_status": "pending",
        },
    )
    assert pending.status_code == 201, pending.text

    internal_body = f"Secret internal note {marker}"
    internal = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=auth,
        json={"body": internal_body, "is_internal": True, "channel": "email"},
    )
    assert internal.status_code == 201, internal.text
    assert internal.json()["message_type"] == "note"
    async with AsyncSessionLocal() as db:
        external = list(
            (
                await db.scalars(
                    select(ChannelMessage).where(
                        ChannelMessage.module == "support",
                        ChannelMessage.related_id == UUID(ticket["id"]),
                    )
                )
            ).all()
        )
        assert external == []

    public_body = f"Public reply {marker}"
    public = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=auth,
        json={
            "body": public_body,
            "is_internal": False,
            "channel": "email",
            "attachment_ids": [safe.json()["id"]],
        },
    )
    assert public.status_code == 201, public.text
    assert public.json()["attachment_ids"] == [safe.json()["id"]]
    async with AsyncSessionLocal() as db:
        external = list(
            (
                await db.scalars(
                    select(ChannelMessage).where(
                        ChannelMessage.module == "support",
                        ChannelMessage.related_id == UUID(ticket["id"]),
                    )
                )
            ).all()
        )
        assert len(external) == 1
        assert external[0].direction == "outbound"
        assert external[0].payload["body"] == public_body
        assert all(internal_body not in str(item.payload) for item in external)

    bad_attach = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=auth,
        json={
            "body": "With pending attachment",
            "channel": "email",
            "attachment_ids": [pending.json()["id"]],
        },
    )
    assert bad_attach.status_code == 422, bad_attach.text


@pytest.mark.asyncio
async def test_repeated_inbound_message_creates_one_ticket_and_appends_thread(client, auth):
    from app.core.subscribers import route_inbound_messages_to_tickets

    tenant_id, _admin_id = await _admin_context()
    marker = uuid4().hex[:10]
    phone = f"9196{uuid4().int % 10**8:08d}"
    customer = await _create_customer(tenant_id, phone, marker)

    async with AsyncSessionLocal() as db:
        first = ChannelMessage(
            tenant_id=tenant_id,
            channel="whatsapp",
            direction="inbound",
            external_id=f"wa-{marker}-1",
            contact_name="Customer One",
            contact_phone=phone,
            payload={"text": {"body": f"First inbound {marker}"}},
            status="received",
        )
        db.add(first)
        await db.commit()
        await db.refresh(first)
        first_id = first.id

    await route_inbound_messages_to_tickets({"message_ids": [str(first_id)]})
    await route_inbound_messages_to_tickets({"message_ids": [str(first_id)]})

    async with AsyncSessionLocal() as db:
        tickets = list(
            (await db.scalars(select(Ticket).where(Ticket.customer_id == customer.id))).all()
        )
        assert len(tickets) == 1
        ticket = tickets[0]
        assert ticket.ticket_number.startswith("TKT-")
        assert ticket.channel == "whatsapp"
        assert ticket.linked_contact_id is None or ticket.customer_id == customer.id
        first_messages = list(
            (
                await db.scalars(
                    select(TicketMessage).where(TicketMessage.ticket_id == ticket.id)
                )
            ).all()
        )
        assert len(first_messages) == 1
        assert first_messages[0].channel_message_id == first_id
        assert first_messages[0].direction == "inbound"

        second = ChannelMessage(
            tenant_id=tenant_id,
            channel="whatsapp",
            direction="inbound",
            external_id=f"wa-{marker}-2",
            contact_name="Customer One",
            contact_phone=phone,
            payload={"text": {"body": f"Second inbound {marker}"}},
            status="received",
        )
        db.add(second)
        await db.commit()
        await db.refresh(second)
        second_id = second.id

    await route_inbound_messages_to_tickets({"message_ids": [str(second_id)]})
    async with AsyncSessionLocal() as db:
        tickets = list(
            (await db.scalars(select(Ticket).where(Ticket.customer_id == customer.id))).all()
        )
        assert len(tickets) == 1
        messages = list(
            (
                await db.scalars(
                    select(TicketMessage).where(TicketMessage.ticket_id == tickets[0].id)
                )
            ).all()
        )
        assert len(messages) == 2
        refreshed = await db.get(ChannelMessage, second_id)
        assert refreshed.module == "support"
        assert refreshed.related_id == tickets[0].id


@pytest.mark.asyncio
async def test_resolve_reopen_policy_and_csat_flow(client, auth):
    marker = uuid4().hex[:10]
    await _create_policy(
        client,
        auth,
        marker,
        priority="low",
        channel="email",
        first_response_minutes=30,
        resolution_minutes=120,
        reopen_window_hours=24,
        business_hours_only=False,
        business_calendar={},
    )
    ticket = await _create_ticket(client, auth, marker, priority="low", channel="email")
    no_note = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/resolve", headers=auth
    )
    assert no_note.status_code == 422, no_note.text
    resolved = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/resolve",
        headers=auth,
        json={"resolution_note": "Replaced part", "resolution_category": "product"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"] is not None
    csat_pending = await client.get(
        f"/api/v1/support/tickets/{ticket['id']}/csat", headers=auth
    )
    assert csat_pending.status_code == 200, csat_pending.text
    assert csat_pending.json()["asked_at"] is not None
    assert csat_pending.json()["rating"] is None

    reply = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=auth,
        json={
            "body": "It broke again",
            "is_internal": False,
            "direction": "inbound",
            "channel": "email",
            "requester": "customer",
        },
    )
    # Extra request fields are ignored by the schema; the inbound reply must reopen the ticket.
    assert reply.status_code == 201, reply.text
    reopened = await _ticket(ticket["id"])
    assert reopened.status == "in_progress"
    assert reopened.reopened_count == 1
    assert reopened.resolved_at is None

    resolved_again = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/resolve",
        headers=auth,
        json={"resolution_note": "Fixed for good", "resolution_category": "product"},
    )
    assert resolved_again.status_code == 200, resolved_again.text
    csat = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/csat",
        headers=auth,
        json={"rating": 5, "comment": "Fast and helpful"},
    )
    assert csat.status_code == 201, csat.text
    assert csat.json()["rating"] == 5
    ticket_after_csat = await _ticket(ticket["id"])
    assert ticket_after_csat.csat_rating == 5

    async with AsyncSessionLocal() as db:
        row = await db.get(Ticket, UUID(ticket["id"]))
        row.resolved_at = datetime.now(timezone.utc) - timedelta(days=3)
        await db.commit()
    expired = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/reopen",
        headers=auth,
        json={"reason": "late reply"},
    )
    assert expired.status_code == 409, expired.text


@pytest.mark.asyncio
async def test_cross_tenant_ticket_access_is_not_found(client, auth):
    marker = uuid4().hex[:10]
    ticket = await _create_ticket(client, auth, marker)
    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"support-tenant-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Other Support User",
            "tenant_name": f"Support Tenant {marker}",
        },
    )
    assert registered.status_code == 201, registered.text
    other_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    denied = await client.get(f"/api/v1/support/tickets/{ticket['id']}", headers=other_auth)
    assert denied.status_code == 404, denied.text
    denied_message = await client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=other_auth,
        json={"body": "cross tenant"},
    )
    assert denied_message.status_code == 404, denied_message.text


@pytest.mark.asyncio
async def test_queue_skill_round_robin_assignment_and_workload_report(client, auth):
    tenant_id, _admin_id = await _admin_context()
    first_user = await _make_teammate(tenant_id)
    second_user = await _make_teammate(tenant_id)
    marker = uuid4().hex[:10]
    queue = await client.post(
        "/api/v1/support/queues",
        headers=auth,
        json={
            "name": f"Tier 2 {marker}",
            "code": f"T2-{marker}",
            "channels": ["email"],
            "skills": ["tier2"],
            "strategy": "round_robin",
            "priority": 50,
        },
    )
    assert queue.status_code == 201, queue.text
    queue_id = queue.json()["id"]
    for user_id, skills in ((first_user, ["tier2"]), (second_user, ["tier2"])):
        response = await client.post(
            f"/api/v1/support/queues/{queue_id}/members",
            headers=auth,
            json={"user_id": str(user_id), "skills": skills, "is_available": True, "capacity": 5},
        )
        assert response.status_code == 201, response.text

    first = await _create_ticket(
        client, auth, f"{marker}a", priority="high", channel="email", required_skills=["tier2"]
    )
    second = await _create_ticket(
        client, auth, f"{marker}b", priority="high", channel="email", required_skills=["tier2"]
    )
    assert first["queue_id"] == queue_id
    assert second["queue_id"] == queue_id
    assert first["status"] == "assigned"
    assert second["status"] == "assigned"
    assert first["assignee_id"] != second["assignee_id"]
    assert {first["assignee_id"], second["assignee_id"]} == {str(first_user), str(second_user)}

    unassigned = await _create_ticket(
        client,
        auth,
        f"{marker}c",
        priority="high",
        channel="email",
        required_skills=["tier2", "vip"],
    )
    assert unassigned["assignee_id"] is None
    assert unassigned["queue_id"] == queue_id

    manual = await client.post(
        f"/api/v1/support/tickets/{unassigned['id']}/assign",
        headers=auth,
        json={"assignee_id": str(first_user), "note": "manual override"},
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["assignee_id"] == str(first_user)
    assert manual.json()["status"] == "assigned"

    members = await client.get(f"/api/v1/support/queues/{queue_id}/members", headers=auth)
    assert members.status_code == 200, members.text
    assert len(members.json()) == 2
    report = await client.get("/api/v1/support/reports/queue", headers=auth)
    assert report.status_code == 200, report.text
    workload = {item["user_id"]: item for item in report.json()["workload"]}
    assert workload[str(first_user)]["open_tickets"] >= 1
    assert workload[str(second_user)]["open_tickets"] >= 1


@pytest.mark.asyncio
async def test_customer_360_ticket_history_and_project_work_idempotency(client, auth):
    tenant_id, _admin_id = await _admin_context()
    marker = uuid4().hex[:10]
    phone = f"9195{uuid4().int % 10**8:08d}"
    customer = await _create_customer(tenant_id, phone, marker)
    ticket = await _create_ticket(
        client,
        auth,
        marker,
        customer_id=str(customer.id),
        needs_project_work=True,
        subject=f"Support delivery {marker}",
    )
    work_item_id = ticket["project_work_item_id"]
    assert work_item_id

    updated = await client.patch(
        f"/api/v1/support/tickets/{ticket['id']}",
        headers=auth,
        json={"needs_project_work": True},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["project_work_item_id"] == work_item_id
    async with AsyncSessionLocal() as db:
        count = await db.scalar(
            select(func.count()).select_from(pm.Task).where(
                pm.Task.tenant_id == tenant_id,
                pm.Task.work_item_type == "support",
                pm.Task.description.contains(f"({ticket['id']})"),
            )
        )
        assert count == 1

    history = await client.get(
        f"/api/v1/support/customers/{customer.id}/360", headers=auth
    )
    assert history.status_code == 200, history.text
    data = history.json()
    assert data["customer_id"] == str(customer.id)
    assert data["total_tickets"] >= 1
    assert any(item["id"] == ticket["id"] for item in data["tickets"])
    tickets = await client.get(
        f"/api/v1/support/customers/{customer.id}/tickets", headers=auth
    )
    assert tickets.status_code == 200, tickets.text
    assert any(item["id"] == ticket["id"] for item in tickets.json())

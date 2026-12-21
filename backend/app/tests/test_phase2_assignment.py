import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import Activity, Lead, LeadAssignmentHistory, RoutingPool
from app.modules.identity.models import User


async def _admin_context():
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        return admin.tenant_id, admin.id


async def _make_teammate(tenant_id):
    marker = uuid4().hex
    user = User(
        tenant_id=tenant_id,
        email=f"routing-{marker}@example.com",
        hashed_password="not-used",
        full_name=f"Routing Teammate {marker[:6]}",
        is_active=True,
    )
    async with AsyncSessionLocal() as db:
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user.id


def _lead_payload(marker, **extra):
    payload = {
        "name": f"Routing Lead {marker[:6]}",
        "email": f"lead-{marker}-{uuid4().hex[:8]}@example.com",
        "phone": f"9197{uuid4().int % 10**8:08d}",
        "source": "manual",
        "utm_campaign": marker,
    }
    payload.update(extra)
    return payload


async def _create_pool(client, auth, **payload):
    response = await client.post("/api/v1/crm/routing/pools", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _add_member(client, auth, pool_id, user_id, **payload):
    response = await client.post(
        f"/api/v1/crm/routing/pools/{pool_id}/members",
        headers=auth,
        json={"user_id": str(user_id), **payload},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_round_robin_routing_is_atomic_and_audited(client, auth):
    tenant_id, _admin_id = await _admin_context()
    first_user = await _make_teammate(tenant_id)
    second_user = await _make_teammate(tenant_id)
    marker = uuid4().hex[:10]
    pool = await _create_pool(
        client,
        auth,
        code=f"rr-{marker}",
        name="Website Round Robin",
        strategy="round_robin",
        criteria={"utm_campaign": marker},
        priority=50,
        first_response_minutes=15,
        unassigned_escalation_minutes=10,
    )
    await _add_member(client, auth, pool["id"], first_user)
    await _add_member(client, auth, pool["id"], second_user)

    owners = []
    lead_ids = []
    for _ in range(3):
        response = await client.post(
            "/api/v1/crm/intake/leads",
            headers=auth,
            json={
                "version": "1.0",
                "provider": "website",
                "source": "website",
                "utm_campaign": marker,
                "name": "RR Lead",
                "email": f"rr-{uuid4().hex}@example.com",
                "phone": f"9198{uuid4().int % 10**8:08d}",
            },
        )
        assert response.status_code == 201, response.text
        lead = response.json()["lead"]
        owners.append(lead["owner_id"])
        lead_ids.append(lead["id"])
        assert lead["routing_pool_id"] == pool["id"]
        assert lead["assignment_sla_due_at"] is None
        assert lead["first_response_due_at"] is not None

    assert set(owners) == {str(first_user), str(second_user)}
    assert owners[0] != owners[1]
    assert owners[2] == owners[0]

    history = await client.get(
        f"/api/v1/crm/leads/{lead_ids[0]}/assignment-history", headers=auth
    )
    assert history.status_code == 200, history.text
    rows = history.json()
    assert rows[0]["action"] == "assigned"
    assert rows[0]["strategy"] == "round_robin"
    assert rows[0]["pool_id"] == pool["id"]

    activity = await client.get(
        f"/api/v1/crm/activities?related_id={lead_ids[0]}", headers=auth
    )
    assert activity.status_code == 200, activity.text
    items = activity.json()["items"]
    assert any(item["subject"] == "First response SLA" for item in items)


@pytest.mark.asyncio
async def test_concurrent_round_robin_assignments_keep_fair_cursor(client, auth):
    tenant_id, _admin_id = await _admin_context()
    first_user = await _make_teammate(tenant_id)
    second_user = await _make_teammate(tenant_id)
    marker = uuid4().hex[:10]
    pool = await _create_pool(
        client,
        auth,
        code=f"concurrent-rr-{marker}",
        name="Concurrent Round Robin",
        strategy="round_robin",
        criteria={"utm_campaign": marker},
        priority=50,
    )
    await _add_member(client, auth, pool["id"], first_user, capacity=20)
    await _add_member(client, auth, pool["id"], second_user, capacity=20)

    async def create_lead(index: int):
        return await client.post(
            "/api/v1/crm/intake/leads",
            headers=auth,
            json={
                "version": "1.0",
                "provider": "website",
                "source": "website",
                "utm_campaign": marker,
                "name": f"Concurrent RR Lead {index}",
                "email": f"concurrent-{marker}-{index}@example.com",
                "phone": f"9199{index:08d}",
            },
        )

    responses = await asyncio.gather(*(create_lead(index) for index in range(6)))
    assert all(response.status_code == 201 for response in responses)
    owners = [response.json()["lead"]["owner_id"] for response in responses]
    assert len(set(owners)) == 2
    assert owners.count(str(first_user)) == 3
    assert owners.count(str(second_user)) == 3

    async with AsyncSessionLocal() as db:
        stored_pool = await db.scalar(
            select(RoutingPool).where(RoutingPool.id == UUID(pool["id"]))
        )
        assert stored_pool is not None
        assert stored_pool.cursor == 0


@pytest.mark.asyncio
async def test_routing_simulation_is_side_effect_free_and_respects_capacity(client, auth):
    tenant_id, admin_id = await _admin_context()
    available = await _make_teammate(tenant_id)
    unavailable = await _make_teammate(tenant_id)
    marker = uuid4().hex[:10]
    pool = await _create_pool(
        client,
        auth,
        code=f"sim-{marker}",
        name="Simulation Pool",
        strategy="round_robin",
        criteria={"utm_campaign": marker, "required_skills": ["sales"]},
        priority=80,
        fallback_user_id=str(admin_id),
    )
    await _add_member(client, auth, pool["id"], available, skills=["sales"], capacity=2)
    await _add_member(
        client,
        auth,
        pool["id"],
        unavailable,
        skills=["sales"],
        is_available=False,
    )

    simulated = await client.post(
        "/api/v1/crm/routing/simulate",
        headers=auth,
        json={"source": "manual", "utm_campaign": marker},
    )
    assert simulated.status_code == 200, simulated.text
    first = simulated.json()
    assert first["pool_id"] == pool["id"]
    assert first["member_id"] == str(available)
    assert first["eligible_member_ids"] == [str(available)]
    assert first["reason"] == "matched_round_robin"

    again = await client.post(
        "/api/v1/crm/routing/simulate",
        headers=auth,
        json={"source": "manual", "utm_campaign": marker},
    )
    assert again.json()["member_id"] == str(available)

    async with AsyncSessionLocal() as db:
        stored_pool = await db.scalar(select(RoutingPool).where(RoutingPool.id == UUID(pool["id"])))
        assert stored_pool is not None and stored_pool.cursor == 0

    seeded = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json=_lead_payload(marker),
    )
    assert seeded.status_code == 201, seeded.text
    assert seeded.json()["owner_id"] == str(available)

    # The pool capacity is now one; lower it to 1 so the sole eligible member is full.
    async with AsyncSessionLocal() as db:
        from app.modules.crm.models import RoutingPoolMember

        member_row = await db.scalar(
            select(RoutingPoolMember).where(
                RoutingPoolMember.pool_id == UUID(pool["id"]),
                RoutingPoolMember.user_id == available,
            )
        )
        assert member_row is not None
        member_row.capacity = 1
        await db.commit()

    full_sim = await client.post(
        "/api/v1/crm/routing/simulate",
        headers=auth,
        json={"source": "manual", "utm_campaign": marker},
    )
    assert full_sim.status_code == 200, full_sim.text
    assert full_sim.json()["eligible_member_ids"] == []
    assert full_sim.json()["member_id"] == str(admin_id)
    assert full_sim.json()["reason"] == "fallback_user"

    lead = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker)
    )
    assert lead.status_code == 201, lead.text
    assert lead.json()["owner_id"] == str(admin_id)
    assert lead.json()["routing_pool_id"] == pool["id"]

    history = await client.get(
        f"/api/v1/crm/leads/{lead.json()['id']}/assignment-history", headers=auth
    )
    assert history.json()[0]["strategy"] == "round_robin_fallback"


@pytest.mark.asyncio
async def test_manual_override_and_first_response_sla(client, auth):
    tenant_id, admin_id = await _admin_context()
    owner = await _make_teammate(tenant_id)
    marker = uuid4().hex[:10]
    lead_resp = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker)
    )
    assert lead_resp.status_code == 201, lead_resp.text
    lead_id = lead_resp.json()["id"]
    assert lead_resp.json()["owner_id"] is None
    assert lead_resp.json()["assignment_sla_due_at"] is not None

    assigned = await client.post(
        f"/api/v1/crm/leads/{lead_id}/assign",
        headers=auth,
        json={"owner_id": str(owner), "reason": "territory takeover"},
    )
    assert assigned.status_code == 200, assigned.text
    body = assigned.json()
    assert body["owner_id"] == str(owner)
    assert body["action"] == "assigned"
    assert body["assignment_sla_due_at"] is None
    assert body["first_response_due_at"] is not None

    reassigned = await client.post(
        f"/api/v1/crm/leads/{lead_id}/assign",
        headers=auth,
        json={"owner_id": str(admin_id), "reason": "manager override"},
    )
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["action"] == "reassigned"
    history = await client.get(
        f"/api/v1/crm/leads/{lead_id}/assignment-history", headers=auth
    )
    actions = [row["action"] for row in history.json()]
    assert actions == ["unassigned", "assigned", "reassigned"]
    assert history.json()[2]["reason"] == "manager override"
    assert history.json()[2]["strategy"] == "manual_override"

    async with AsyncSessionLocal() as db:
        row = await db.scalar(select(Lead).where(Lead.id == UUID(lead_id)))
        assert row is not None
        row.first_response_due_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        await db.commit()

    escalated = await client.post("/api/v1/crm/leads/sla/process", headers=auth)
    assert escalated.status_code == 200, escalated.text
    assert escalated.json()["first_response_escalated"] >= 1

    repeated = await client.post("/api/v1/crm/leads/sla/process", headers=auth)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["first_response_escalated"] == 0

    async with AsyncSessionLocal() as db:
        rows = (
            await db.scalars(
                select(LeadAssignmentHistory).where(
                    LeadAssignmentHistory.lead_id == UUID(lead_id),
                    LeadAssignmentHistory.action == "first_response_escalated",
                )
            )
        ).all()
        assert len(rows) == 1
        activities = (
            await db.scalars(
                select(Activity).where(
                    Activity.related_id == UUID(lead_id),
                    Activity.subject == "SLA escalation",
                )
            )
        ).all()
        assert len(activities) == 1

    responded = await client.post(
        f"/api/v1/crm/leads/{lead_id}/first-response", headers=auth
    )
    assert responded.status_code == 200, responded.text
    responded_at = responded.json()["first_responded_at"]
    again = await client.post(
        f"/api/v1/crm/leads/{lead_id}/first-response", headers=auth
    )
    assert again.json()["first_responded_at"] == responded_at

    workload = await client.get("/api/v1/crm/routing/workload", headers=auth)
    assert workload.status_code == 200, workload.text
    walkum = workload.json()
    assert walkum["members"]
    assert "unassigned_count" in walkum
    assert "first_response_overdue_count" in walkum


@pytest.mark.asyncio
async def test_unassigned_queue_and_assignment_sla_escalation(client, auth):
    tenant_id, admin_id = await _admin_context()
    marker = uuid4().hex[:10]
    pool = await _create_pool(
        client,
        auth,
        code=f"manual-{marker}",
        name="Manual Pool",
        strategy="manual",
        criteria={"utm_campaign": marker},
        priority=90,
        unassigned_escalation_minutes=5,
    )
    lead_resp = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker)
    )
    assert lead_resp.status_code == 201, lead_resp.text
    lead = lead_resp.json()
    assert lead["owner_id"] is None
    assert lead["routing_pool_id"] == pool["id"]
    lead_id = lead["id"]

    queue = await client.get("/api/v1/crm/leads/unassigned", headers=auth)
    assert queue.status_code == 200, queue.text
    assert any(row["id"] == lead_id for row in queue.json())

    history = await client.get(
        f"/api/v1/crm/leads/{lead_id}/assignment-history", headers=auth
    )
    assert history.json()[0]["action"] == "unassigned"
    assert history.json()[0]["reason"] == "manual_assignment_required"

    async with AsyncSessionLocal() as db:
        row = await db.scalar(select(Lead).where(Lead.id == UUID(lead_id)))
        assert row is not None
        row.assignment_sla_due_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        await db.commit()

    before = await client.get("/api/v1/crm/routing/workload", headers=auth)
    assert before.status_code == 200
    assert before.json()["unassigned_overdue_count"] >= 1

    escalated = await client.post("/api/v1/crm/leads/sla/process", headers=auth)
    assert escalated.status_code == 200, escalated.text
    assert escalated.json()["unassigned_escalated"] >= 1

    repeated = await client.post("/api/v1/crm/leads/sla/process", headers=auth)
    assert repeated.status_code == 200
    assert repeated.json()["unassigned_escalated"] == 0

    history = await client.get(
        f"/api/v1/crm/leads/{lead_id}/assignment-history", headers=auth
    )
    actions = [row["action"] for row in history.json()]
    assert actions.count("unassigned_escalated") == 1

    patched = await client.patch(
        f"/api/v1/crm/routing/pools/{pool['id']}",
        headers=auth,
        json={"fallback_user_id": str(admin_id)},
    )
    assert patched.status_code == 200, patched.text

    fallback_lead_resp = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker)
    )
    assert fallback_lead_resp.status_code == 201, fallback_lead_resp.text
    assert fallback_lead_resp.json()["owner_id"] == str(admin_id)


@pytest.mark.asyncio
async def test_routing_is_tenant_scoped(client, auth):
    marker = uuid4().hex[:10]
    pool = await _create_pool(
        client,
        auth,
        code=f"scope-{marker}",
        name="Scoped Pool",
        criteria={"utm_campaign": marker},
    )
    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"routing-tenant-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Routing Other Tenant",
            "tenant_name": f"Routing Other Tenant {marker}",
        },
    )
    assert registered.status_code == 201, registered.text
    other_auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    other_pools = await client.get("/api/v1/crm/routing/pools", headers=other_auth)
    assert other_pools.status_code == 200, other_pools.text
    assert all(item["id"] != pool["id"] for item in other_pools.json())

    lead_resp = await client.post(
        "/api/v1/crm/leads", headers=auth, json=_lead_payload(marker)
    )
    assert lead_resp.status_code == 201, lead_resp.text
    lead_id = lead_resp.json()["id"]
    _tenant_id, admin_id = await _admin_context()
    forbidden = await client.post(
        f"/api/v1/crm/leads/{lead_id}/assign",
        headers=other_auth,
        json={"owner_id": str(admin_id), "reason": "cross tenant"},
    )
    assert forbidden.status_code == 404
    own_pool = await client.post(
        "/api/v1/crm/routing/pools",
        headers=other_auth,
        json={
            "code": f"other-{marker}",
            "name": "Other Tenant Pool",
            "criteria": {"utm_campaign": marker},
        },
    )
    assert own_pool.status_code == 201, own_pool.text
    member = await client.post(
        f"/api/v1/crm/routing/pools/{own_pool.json()['id']}/members",
        headers=other_auth,
        json={"user_id": str(admin_id)},
    )
    assert member.status_code == 404

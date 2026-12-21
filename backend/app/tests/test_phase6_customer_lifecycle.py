from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.modules.crm.lifecycle_models import (
    CustomerLifecycleOutcome,
    CustomerLifecycleTransition,
)
from app.modules.crm.models import (
    Activity,
    Company,
    Contact,
    Deal,
    JourneyEnrollment,
    Lead,
)
from app.modules.finance.models import Invoice
from app.modules.identity.models import User
from app.modules.projects.models import Project
from app.modules.sales.models import Customer, SalesOrder
from app.modules.support.models import Ticket

BASE = "/api/v1/crm"
PASSWORD = "Quartz!Maple#R8v"


async def _admin_context():
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        return admin.tenant_id, admin.id


async def _create_customer(client, auth, marker, *, via_api=True, **extra):
    if via_api:
        payload = {
            "code": f"CUST-{marker[:8].upper()}",
            "name": f"Customer {marker[:8]}",
            "email": f"customer-{marker}@example.com",
            "phone": f"98{marker[:8]}",
            "gstin": f"27{marker[:10].upper()}Z5",
            **extra,
        }
        response = await client.post("/api/v1/sales/customers", headers=auth, json=payload)
        assert response.status_code == 201, response.text
        return response.json()
    tenant_id, admin_id = await _admin_context()
    customer = Customer(
        tenant_id=tenant_id,
        created_by_id=admin_id,
        code=f"CUST-{marker[:8].upper()}",
        name=extra.get("name", f"Customer {marker[:8]}"),
        email=extra.get("email", f"customer-{marker}@example.com"),
        phone=extra.get("phone", f"97{marker[:8]}"),
        gstin=extra.get("gstin"),
    )
    async with AsyncSessionLocal() as db:
        db.add(customer)
        await db.commit()
        await db.refresh(customer)
    return {"id": str(customer.id), "name": customer.name}


async def _create_lead_record(tenant_id, *, name, email, phone, company_name=None):
    lead = Lead(
        tenant_id=tenant_id,
        name=name,
        company_name=company_name,
        email=email,
        phone=phone,
        source="manual",
        status="new",
    )
    async with AsyncSessionLocal() as db:
        db.add(lead)
        await db.commit()
        await db.refresh(lead)
    return lead


async def _role_user(client, auth, slug):
    roles = await client.get("/api/v1/roles", headers=auth)
    assert roles.status_code == 200, roles.text
    role_id = next(row["id"] for row in roles.json() if row["slug"] == slug)
    marker = uuid4().hex[:10]
    email = f"lifecycle-{slug}-{marker}@example.com"
    created = await client.post(
        "/api/v1/users",
        headers=auth,
        json={
            "email": email,
            "password": PASSWORD,
            "full_name": f"Lifecycle {slug} {marker}",
            "role_ids": [role_id],
        },
    )
    assert created.status_code == 201, created.text
    token = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert token.status_code == 200, token.text
    return {
        "id": created.json()["id"],
        "headers": {"Authorization": f"Bearer {token.json()['access_token']}"},
        "email": email,
    }


@pytest.mark.asyncio
async def test_duplicate_customer_prevention_and_lead_conversion(client, auth):
    marker = uuid4().hex[:10]
    tenant_id, _ = await _admin_context()
    email = f"lead-{marker}@example.com"

    first_lead = await _create_lead_record(
        tenant_id,
        name=f"Lead One {marker}",
        email=email,
        phone=f"91{marker[:8]}",
        company_name=f"Company {marker}",
    )
    converted = await client.post(
        f"{BASE}/leads/{first_lead.id}/convert", headers=auth, json={}
    )
    assert converted.status_code == 200, converted.text
    customer_id = converted.json()["customer_id"]
    assert customer_id

    second_lead = await _create_lead_record(
        tenant_id,
        name=f"Lead Two {marker}",
        email=email.upper(),
        phone=f"+91-{marker[:8]}",
        company_name=f"Company {marker}",
    )
    converted_again = await client.post(
        f"{BASE}/leads/{second_lead.id}/convert", headers=auth, json={}
    )
    assert converted_again.status_code == 200, converted_again.text
    assert converted_again.json()["customer_id"] == customer_id

    async with AsyncSessionLocal() as db:
        count = await db.scalar(
            select(func.count(Customer.id)).where(
                Customer.tenant_id == tenant_id,
                func.lower(Customer.email) == email.lower(),
            )
        )
    assert count == 1
    view = await client.get(f"{BASE}/customers/{customer_id}/360", headers=auth)
    assert view.status_code == 200, view.text
    assert view.json()["identity"]["linked_contact_ids"]
    assert view.json()["identity"]["linked_deal_ids"]

    duplicate = await client.post(
        "/api/v1/sales/customers",
        headers=auth,
        json={
            "code": f"DUP-{marker[:8].upper()}",
            "name": f"Different Name {marker}",
            "email": email.upper(),
        },
    )
    assert duplicate.status_code == 409, duplicate.text

    first = await client.post(
        "/api/v1/sales/customers",
        headers=auth,
        json={
            "code": f"GST-{marker[:8].upper()}",
            "name": f"Gst One {marker}",
            "gstin": "27-ABCDE1234F1Z5",
        },
    )
    assert first.status_code == 201, first.text
    second = await client.post(
        "/api/v1/sales/customers",
        headers=auth,
        json={
            "code": f"GST2-{marker[:8].upper()}",
            "name": f"Gst Two {marker}",
            "gstin": "27ABCDE1234F1Z5",
        },
    )
    assert second.status_code == 409, second.text


@pytest.mark.asyncio
async def test_customer_merge_reassigns_records_and_tenant_isolation(client, auth):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    primary = await _create_customer(client, auth, f"{marker}a", via_api=False)
    duplicate = await _create_customer(client, auth, f"{marker}b", via_api=False)
    primary_id = UUID(primary["id"])
    duplicate_id = UUID(duplicate["id"])

    async with AsyncSessionLocal() as db:
        order = SalesOrder(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            order_number=f"SO-{marker}",
            customer_id=duplicate_id,
            order_date=date.today(),
            status="confirmed",
            total=Decimal("100.00"),
        )
        invoice = Invoice(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            invoice_number=f"INV-{marker}",
            customer_id=duplicate_id,
            issue_date=date.today(),
            status="issued",
            total=Decimal("100.00"),
        )
        project = Project(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            name=f"Project {marker}",
            code=f"P-{marker[:8]}",
            number=f"PRJ-{marker}",
            status="active",
            customer_id=duplicate_id,
        )
        ticket = Ticket(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            ticket_number=f"TKT-{marker}",
            subject=f"Ticket {marker}",
            customer_id=duplicate_id,
            status="open",
        )
        company = Company(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            name=f"Company {marker}",
            linked_customer_id=duplicate_id,
        )
        contact = Contact(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            first_name="Merge",
            last_name="Contact",
            email=f"merge-{marker}@example.com",
            linked_customer_id=duplicate_id,
        )
        deal = Deal(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            name=f"Deal {marker}",
            stage="qualification",
            linked_customer_id=duplicate_id,
        )
        db.add_all([order, invoice, project, ticket, company, contact, deal])
        await db.commit()
        record_ids = {
            "order": order.id,
            "invoice": invoice.id,
            "project": project.id,
            "ticket": ticket.id,
        }

    response = await client.post(
        f"{BASE}/customers/merge",
        headers=auth,
        json={"primary_id": str(primary_id), "duplicate_id": str(duplicate_id)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["customer"]["id"] == str(primary_id)
    assert body["merged_duplicate_id"] == str(duplicate_id)
    assert body["reassigned"]["SalesOrder"] == 1
    assert body["reassigned"]["Invoice"] == 1

    async with AsyncSessionLocal() as db:
        merged = await db.get(Customer, duplicate_id)
        assert merged is not None and merged.is_active is False
        assert (await db.get(SalesOrder, record_ids["order"])).customer_id == primary_id
        assert (await db.get(Invoice, record_ids["invoice"])).customer_id == primary_id
        assert (await db.get(Project, record_ids["project"])).customer_id == primary_id
        assert (await db.get(Ticket, record_ids["ticket"])).customer_id == primary_id
        linked_company = await db.scalar(
            select(Company).where(Company.tenant_id == tenant_id, Company.name == f"Company {marker}")
        )
        assert linked_company is not None and linked_company.linked_customer_id == primary_id
        linked_deal = await db.scalar(
            select(Deal).where(Deal.tenant_id == tenant_id, Deal.name == f"Deal {marker}")
        )
        assert linked_deal is not None and linked_deal.linked_customer_id == primary_id

    other_marker = uuid4().hex[:10]
    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"tenant-{other_marker}@example.com",
            "password": PASSWORD,
            "full_name": "Other Tenant Admin",
            "tenant_name": f"Other Tenant {other_marker}",
        },
    )
    assert registered.status_code == 201, registered.text
    other_token = registered.json()["access_token"]
    other_headers = {"Authorization": f"Bearer {other_token}"}
    other_customer = await _create_customer(client, other_headers, f"{other_marker}c")

    assert (
        await client.get(f"{BASE}/customers/{other_customer['id']}/360", headers=auth)
    ).status_code == 404
    assert (
        await client.get(f"{BASE}/customers/{primary_id}/360", headers=other_headers)
    ).status_code == 404
    assert (
        await client.post(
            f"{BASE}/customers/merge",
            headers=auth,
            json={"primary_id": str(primary_id), "duplicate_id": str(other_customer["id"])},
        )
    ).status_code == 404


@pytest.mark.asyncio
async def test_lifecycle_config_history_outcomes_and_journey_trigger(client, auth):
    marker = uuid4().hex[:10]
    customer = await _create_customer(client, auth, marker)
    customer_id = customer["id"]

    stages = await client.get(f"{BASE}/lifecycle-stages", headers=auth)
    assert stages.status_code == 200, stages.text
    codes = {row["code"] for row in stages.json()}
    assert {"prospect", "onboarding", "active", "dormant", "churned"} <= codes

    custom = await client.post(
        f"{BASE}/lifecycle-stages",
        headers=auth,
        json={
            "code": f"vip_{marker}",
            "name": "VIP Lifecycle",
            "sequence": 80,
            "allowed_transitions": ["active", "dormant"],
        },
    )
    assert custom.status_code == 201, custom.text
    updated = await client.patch(
        f"{BASE}/lifecycle-stages/{custom.json()['id']}",
        headers=auth,
        json={"allowed_transitions": ["active"]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["allowed_transitions"] == ["active"]

    journey = await client.post(
        f"{BASE}/journeys",
        headers=auth,
        json={
            "name": f"Customer activation {marker}",
            "trigger_event": "customer.lifecycle.active",
            "status": "active",
            "steps": [{"action": "create_activity", "subject": f"Welcome call {marker}"}],
        },
    )
    assert journey.status_code == 201, journey.text
    journey_id = UUID(journey.json()["id"])

    transition = await client.post(
        f"{BASE}/customers/{customer_id}/lifecycle/transition",
        headers=auth,
        json={"stage_code": "active", "reason_code": "onboarding_complete"},
    )
    assert transition.status_code == 201, transition.text
    assert transition.json()["from_stage_code"] == "prospect"
    assert transition.json()["to_stage_code"] == "active"

    state = await client.get(f"{BASE}/customers/{customer_id}/lifecycle", headers=auth)
    assert state.status_code == 200, state.text
    assert state.json()["current_stage_code"] == "active"

    history = await client.get(
        f"{BASE}/customers/{customer_id}/lifecycle/history", headers=auth
    )
    assert history.status_code == 200, history.text
    assert len(history.json()) >= 1
    assert history.json()[0]["reason_code"] == "onboarding_complete"

    async with AsyncSessionLocal() as db:
        enrollments = list(
            (
                await db.scalars(
                    select(JourneyEnrollment).where(
                        JourneyEnrollment.journey_id == journey_id,
                        JourneyEnrollment.customer_id == UUID(customer_id),
                    )
                )
            ).all()
        )
    assert len(enrollments) == 1

    processed = await client.post(f"{BASE}/journeys/process", headers=auth)
    assert processed.status_code == 200, processed.text
    async with AsyncSessionLocal() as db:
        activity = await db.scalar(
            select(Activity).where(
                Activity.tenant_id == enrollments[0].tenant_id,
                Activity.related_entity == "customer",
                Activity.related_id == UUID(customer_id),
            )
        )
    assert activity is not None

    outcome = await client.post(
        f"{BASE}/customers/{customer_id}/outcomes",
        headers=auth,
        json={
            "outcome": "dormant",
            "reason_code": "budget_cycle_paused",
            "reason_notes": "Customer paused purchasing until next quarter",
        },
    )
    assert outcome.status_code == 201, outcome.text
    assert outcome.json()["reason_code"] == "budget_cycle_paused"

    state_after = await client.get(f"{BASE}/customers/{customer_id}/lifecycle", headers=auth)
    assert state_after.json()["current_stage_code"] == "dormant"
    outcomes = await client.get(f"{BASE}/customers/{customer_id}/outcomes", headers=auth)
    assert outcomes.status_code == 200
    assert outcomes.json()[0]["outcome"] == "dormant"

    async with AsyncSessionLocal() as db:
        transitions = list(
            (
                await db.scalars(
                    select(CustomerLifecycleTransition).where(
                        CustomerLifecycleTransition.customer_id == UUID(customer_id)
                    )
                )
            ).all()
        )
        outcome_rows = list(
            (
                await db.scalars(
                    select(CustomerLifecycleOutcome).where(
                        CustomerLifecycleOutcome.customer_id == UUID(customer_id)
                    )
                )
            ).all()
        )
    assert len(transitions) == 2
    assert any(row.source == "outcome" for row in transitions)
    assert len(outcome_rows) == 1


@pytest.mark.asyncio
async def test_onboarding_health_reproducibility_risk_opportunities_and_360(client, auth):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    customer = await _create_customer(client, auth, marker)
    customer_id = UUID(customer["id"])

    async with AsyncSessionLocal() as db:
        db.add(
            Project(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                name=f"Adoption Project {marker}",
                code=f"AP-{marker[:8]}",
                number=f"PRJ-{marker}",
                status="active",
                customer_id=customer_id,
            )
        )
        db.add(
            SalesOrder(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                order_number=f"SO-{marker}",
                customer_id=customer_id,
                order_date=date.today(),
                status="confirmed",
                total=Decimal("250.00"),
            )
        )
        db.add(
            Invoice(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                invoice_number=f"INV-{marker}",
                customer_id=customer_id,
                issue_date=date.today() - timedelta(days=30),
                due_date=date.today() - timedelta(days=10),
                status="issued",
                total=Decimal("500.00"),
                amount_paid=Decimal("100.00"),
            )
        )
        db.add(
            Ticket(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                ticket_number=f"TKT-{marker}",
                subject=f"Escalation {marker}",
                customer_id=customer_id,
                status="open",
                breached_at=datetime.now(timezone.utc) - timedelta(days=1),
            )
        )
        await db.commit()

    plan = await client.post(
        f"{BASE}/customers/{customer_id}/onboarding-plans",
        headers=auth,
        json={
            "name": f"Onboarding {marker}",
            "status": "active",
            "customer_success_owner_id": str(admin_id),
            "target_go_live_date": (date.today() + timedelta(days=30)).isoformat(),
            "milestones": [
                {"name": "Kickoff", "sequence": 0},
                {"name": "Go live", "sequence": 1},
            ],
        },
    )
    assert plan.status_code == 201, plan.text
    plan_body = plan.json()
    assert plan_body["customer_success_owner_id"] == str(admin_id)
    assert len(plan_body["milestones"]) == 2
    for milestone in plan_body["milestones"]:
        completed = await client.patch(
            f"{BASE}/onboarding-milestones/{milestone['id']}",
            headers=auth,
            json={"status": "completed"},
        )
        assert completed.status_code == 200, completed.text
    plans = await client.get(
        f"{BASE}/customers/{customer_id}/onboarding-plans", headers=auth
    )
    assert plans.status_code == 200, plans.text
    assert plans.json()[0]["status"] == "completed"

    as_of = "2026-12-21T12:00:00Z"
    first_health = await client.post(
        f"{BASE}/customers/{customer_id}/health/refresh",
        headers=auth,
        json={"as_of": as_of},
    )
    second_health = await client.post(
        f"{BASE}/customers/{customer_id}/health/refresh",
        headers=auth,
        json={"as_of": as_of},
    )
    assert first_health.status_code == 200, first_health.text
    assert second_health.status_code == 200, second_health.text
    first_body = first_health.json()
    second_body = second_health.json()
    assert first_body["score"] == second_body["score"]
    assert first_body["inputs_hash"] == second_body["inputs_hash"]
    assert first_body["snapshot_id"] != second_body["snapshot_id"]
    assert {row["name"] for row in first_body["components"]} == {
        "engagement",
        "support",
        "payment",
        "adoption",
    }
    assert sum(row["weight"] for row in first_body["components"]) == 100
    assert all(row["explanation"] for row in first_body["components"])
    assert first_body["band"] in {"healthy", "watch", "at_risk"}

    health = await client.get(f"{BASE}/customers/{customer_id}/health", headers=auth)
    assert health.status_code == 200, health.text
    assert health.json()["fresh"] is True
    assert health.json()["components"]

    signals = await client.get(f"{BASE}/customers/{customer_id}/risk-signals", headers=auth)
    assert signals.status_code == 200, signals.text
    signal_codes = {row["code"] for row in signals.json()}
    assert {"payment_overdue", "support_breach"} <= signal_codes

    opportunity = await client.post(
        f"{BASE}/customers/{customer_id}/opportunities",
        headers=auth,
        json={
            "kind": "renewal",
            "title": f"Renewal {marker}",
            "amount": "1200.00",
            "due_date": (date.today() + timedelta(days=60)).isoformat(),
        },
    )
    assert opportunity.status_code == 201, opportunity.text
    assert opportunity.json()["status"] == "open"
    won = await client.patch(
        f"{BASE}/customer-opportunities/{opportunity.json()['id']}",
        headers=auth,
        json={"status": "won"},
    )
    assert won.status_code == 200, won.text
    assert won.json()["closed_at"] is not None

    view = await client.get(f"{BASE}/customers/{customer_id}/360", headers=auth)
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["customer"]["id"] == str(customer_id)
    assert Decimal(body["finance"]["total_invoiced"]) == Decimal("500.00")
    assert body["finance"]["overdue_count"] == 1
    assert body["support"]["total_tickets"] == 1
    assert body["projects"]["total_projects"] == 1
    assert body["lifecycle"]["current_stage_code"] == "prospect"
    assert body["onboarding"][0]["status"] == "completed"
    assert body["opportunities"][0]["status"] == "won"
    assert body["health"]["components"]
    assert "payment_overdue" in {row["code"] for row in body["risk_signals"]}


@pytest.mark.asyncio
async def test_customer360_permission_masking(client, auth):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    customer = await _create_customer(
        client,
        auth,
        marker,
        billing_address="Confidential Street 1",
        credit_limit="5000.00",
    )
    customer_id = UUID(customer["id"])
    async with AsyncSessionLocal() as db:
        db.add(
            Invoice(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                invoice_number=f"MASK-{marker}",
                customer_id=customer_id,
                issue_date=date.today(),
                status="issued",
                total=Decimal("900.00"),
                amount_paid=Decimal("0.00"),
            )
        )
        db.add(
            Contact(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                first_name="Masked",
                email=f"masked-{marker}@example.com",
                phone=f"90{marker[:8]}",
                linked_customer_id=customer_id,
            )
        )
        await db.commit()

    viewer = await _role_user(client, auth, "viewer")
    masked = await client.get(
        f"{BASE}/customers/{customer_id}/360", headers=viewer["headers"]
    )
    assert masked.status_code == 200, masked.text
    masked_body = masked.json()
    assert masked_body["customer"]["email"] is None
    assert masked_body["customer"]["phone"] is None
    assert masked_body["customer"]["gstin"] is None
    assert masked_body["customer"]["billing_address"] is None
    assert masked_body["customer"]["credit_limit"] is None
    assert masked_body["finance"]["total_invoiced"] is None
    assert masked_body["finance"]["outstanding_amount"] is None
    assert masked_body["finance"]["invoices"][0]["total"] is None
    assert masked_body["identity"]["contacts"][0]["email"] is None
    assert "customer.email" in masked_body["masked_fields"]
    assert "finance.total_invoiced" in masked_body["masked_fields"]

    unmasked = await client.get(f"{BASE}/customers/{customer_id}/360", headers=auth)
    assert unmasked.status_code == 200, unmasked.text
    unmasked_body = unmasked.json()
    assert unmasked_body["customer"]["email"] == customer["email"]
    assert unmasked_body["customer"]["billing_address"] == "Confidential Street 1"
    assert Decimal(unmasked_body["customer"]["credit_limit"]) == Decimal("5000.00")
    assert Decimal(unmasked_body["finance"]["total_invoiced"]) == Decimal("900.00")
    assert unmasked_body["masked_fields"] == []
    assert unmasked_body["identity"]["contacts"][0]["email"] == f"masked-{marker}@example.com"

    forbidden = await client.post(
        f"{BASE}/customers/{customer_id}/lifecycle/transition",
        headers=viewer["headers"],
        json={"stage_code": "active"},
    )
    assert forbidden.status_code == 403, forbidden.text

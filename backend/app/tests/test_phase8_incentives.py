from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.modules.crm.incentives import calculate_plan_commissions
from app.modules.crm.incentives_models import CommissionEvent
from app.modules.crm.models import Commission, Deal, OutboxEvent
from app.modules.identity.models import User

BASE = "/api/v1/crm"
PASSWORD = "Quartz!Maple#R8v"


async def _admin_context():
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        return admin.tenant_id, admin.id


async def _create_role_user(client, auth, slug="sales"):
    roles = await client.get("/api/v1/roles", headers=auth)
    assert roles.status_code == 200, roles.text
    role_id = next(row["id"] for row in roles.json() if row["slug"] == slug)
    marker = uuid4().hex[:10]
    email = f"incentive-{slug}-{marker}@example.com"
    created = await client.post(
        "/api/v1/users",
        headers=auth,
        json={
            "email": email,
            "password": PASSWORD,
            "full_name": f"Incentive {slug} {marker}",
            "role_ids": [role_id],
        },
    )
    assert created.status_code == 201, created.text
    token = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert token.status_code == 200, token.text
    return (
        {"Authorization": f"Bearer {token.json()['access_token']}"},
        UUID(created.json()["id"]),
    )


async def _create_plan(client, auth, owner_id, marker, **version_overrides):
    plan = await client.post(
        f"{BASE}/commission-plans",
        headers=auth,
        json={
            "code": f"PLAN-{marker}",
            "name": f"Plan {marker}",
            "basis": version_overrides.pop("basis", "booked"),
            "currency": version_overrides.pop("currency", "INR"),
        },
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    today = date.today()
    payload = {
        "effective_from": (today - timedelta(days=5)).isoformat(),
        "effective_to": (today + timedelta(days=5)).isoformat(),
        "status": "active",
        "owner_id": str(owner_id),
        "rate_pct": "10",
        "flat_amount": "0",
        "min_amount": "0",
        "margin_pct": "100",
        "tiers": [],
        "accelerators": [],
        "split_rules": [],
        "approval_matrix": [],
    }
    payload.update(version_overrides)
    version = await client.post(
        f"{BASE}/commission-plans/{plan_id}/versions", headers=auth, json=payload
    )
    assert version.status_code == 201, version.text
    return plan.json(), version.json()


async def _deal_and_win(client, auth, owner_id, marker, amount):
    deal = await client.post(
        f"{BASE}/deals",
        headers=auth,
        json={
            "name": f"Incentive Deal {marker}",
            "stage": "qualification",
            "amount": str(amount),
            "probability": 30,
            "owner_id": str(owner_id),
        },
    )
    assert deal.status_code == 201, deal.text
    deal_id = deal.json()["id"]
    activity = await client.post(
        f"{BASE}/activities",
        headers=auth,
        json={
            "subject": f"Incentive Discovery {marker}",
            "activity_type": "call",
            "related_entity": "deal",
            "related_id": deal_id,
        },
    )
    assert activity.status_code == 201, activity.text
    won = await client.post(f"{BASE}/deals/{deal_id}/win", headers=auth, json={})
    assert won.status_code == 200, won.text
    return deal_id


async def _commissions_for_deal(client, auth, deal_id):
    response = await client.get(
        f"{BASE}/commissions", headers=auth, params={"deal_id": deal_id, "size": 200}
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


@pytest.mark.asyncio
async def test_plan_version_and_legacy_rule_overlap_guards(client, auth):
    marker = uuid4().hex[:10]
    _, sales_id = await _create_role_user(client, auth)
    today = date.today()

    plan = await client.post(
        f"{BASE}/commission-plans",
        headers=auth,
        json={
            "code": f"OVERLAP-{marker}",
            "name": f"Overlap Plan {marker}",
            "basis": "booked",
            "currency": "INR",
        },
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    base_version = {
        "effective_from": (today - timedelta(days=10)).isoformat(),
        "effective_to": (today + timedelta(days=10)).isoformat(),
        "status": "active",
        "owner_id": str(sales_id),
        "rate_pct": "10",
    }
    first = await client.post(
        f"{BASE}/commission-plans/{plan_id}/versions",
        headers=auth,
        json=base_version,
    )
    assert first.status_code == 201, first.text
    overlapping = await client.post(
        f"{BASE}/commission-plans/{plan_id}/versions",
        headers=auth,
        json={
            **base_version,
            "effective_from": today.isoformat(),
            "effective_to": (today + timedelta(days=2)).isoformat(),
            "status": "draft",
        },
    )
    assert overlapping.status_code == 409, overlapping.text
    later = await client.post(
        f"{BASE}/commission-plans/{plan_id}/versions",
        headers=auth,
        json={
            **base_version,
            "effective_from": (today + timedelta(days=20)).isoformat(),
            "effective_to": (today + timedelta(days=30)).isoformat(),
            "status": "draft",
        },
    )
    assert later.status_code == 201, later.text
    activated = await client.post(
        f"{BASE}/commission-plan-versions/{later.json()['id']}/activate",
        headers=auth,
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"
    bad_update = await client.patch(
        f"{BASE}/commission-plan-versions/{later.json()['id']}",
        headers=auth,
        json={"rate_pct": "15"},
    )
    assert bad_update.status_code == 409

    rule = await client.post(
        f"{BASE}/commission-rules",
        headers=auth,
        json={
            "name": f"Rule {marker}",
            "owner_id": str(sales_id),
            "rate_pct": "5",
            "effective_from": (today - timedelta(days=5)).isoformat(),
            "effective_to": (today + timedelta(days=5)).isoformat(),
        },
    )
    assert rule.status_code == 201, rule.text
    overlap_rule = await client.post(
        f"{BASE}/commission-rules",
        headers=auth,
        json={
            "name": f"Rule Overlap {marker}",
            "owner_id": str(sales_id),
            "rate_pct": "6",
            "effective_from": today.isoformat(),
            "effective_to": (today + timedelta(days=2)).isoformat(),
        },
    )
    assert overlap_rule.status_code == 409, overlap_rule.text
    non_overlap_rule = await client.post(
        f"{BASE}/commission-rules",
        headers=auth,
        json={
            "name": f"Rule Later {marker}",
            "owner_id": str(sales_id),
            "rate_pct": "7",
            "effective_from": (today + timedelta(days=20)).isoformat(),
            "effective_to": (today + timedelta(days=30)).isoformat(),
        },
    )
    assert non_overlap_rule.status_code == 201, non_overlap_rule.text
    update_overlap = await client.patch(
        f"{BASE}/commission-rules/{non_overlap_rule.json()['id']}",
        headers=auth,
        json={
            "effective_from": today.isoformat(),
            "effective_to": (today + timedelta(days=1)).isoformat(),
        },
    )
    assert update_overlap.status_code == 409, update_overlap.text


@pytest.mark.asyncio
async def test_duplicate_event_tiering_splits_cap_and_rounding(client, auth):
    marker = uuid4().hex[:10]
    _, admin_id = await _admin_context()
    _, sales_id = await _create_role_user(client, auth)
    _, second_id = await _create_role_user(client, auth)
    today = date.today()

    _, version = await _create_plan(
        client,
        auth,
        sales_id,
        f"TIER-{marker}",
        rate_pct="5",
        tiers=[
            {"from_amount": "0", "to_amount": "10000", "rate_pct": "5"},
            {"from_amount": "10000", "to_amount": None, "rate_pct": "10"},
        ],
        accelerators=[{"threshold_amount": "15000", "extra_pct": "2"}],
        cap_amount="1800",
        split_rules=[
            {"recipient_type": "owner", "share_pct": "50"},
            {"recipient_type": "member", "share_pct": "50", "owner_id": str(admin_id)},
        ],
    )
    deal_id = await _deal_and_win(client, auth, sales_id, marker, "20000")
    rows = await _commissions_for_deal(client, auth, deal_id)
    assert len(rows) == 2
    assert all(row["status"] == "calculated" for row in rows)
    assert all(row["event_type"] == "deal_won" for row in rows)
    assert all(row["plan_version_id"] == version["id"] for row in rows)
    assert {Decimal(row["commission_amount"]) for row in rows} == {Decimal("900.00")}
    assert sum(Decimal(row["commission_amount"]) for row in rows) == Decimal("1800.00")

    tenant_id, _ = await _admin_context()
    async with AsyncSessionLocal() as db:
        deal = await db.get(Deal, UUID(deal_id))
        assert deal is not None
        first = await calculate_plan_commissions(db, tenant_id, deal)
        second = await calculate_plan_commissions(db, tenant_id, deal)
        await db.commit()
        assert first is not None and len(first) == 2
        assert second is not None and len(second) == 2
        commission_count = await db.scalar(
            select(func.count(Commission.id)).where(Commission.deal_id == deal.id)
        )
        event_count = await db.scalar(
            select(func.count(CommissionEvent.id)).where(
                CommissionEvent.tenant_id == tenant_id,
                CommissionEvent.deal_id == deal.id,
            )
        )
        assert commission_count == 2
        assert event_count == 1

    _, _ = await _create_plan(
        client,
        auth,
        second_id,
        f"ROUND-{marker}",
        rate_pct="10",
        split_rules=[
            {"recipient_type": "owner", "share_pct": "50"},
            {"recipient_type": "member", "share_pct": "50", "owner_id": str(admin_id)},
        ],
    )
    rounding_deal_id = await _deal_and_win(
        client, auth, second_id, f"ROUND-{marker}", "1000.10"
    )
    rounding_rows = await _commissions_for_deal(client, auth, rounding_deal_id)
    amounts = sorted(Decimal(row["commission_amount"]) for row in rounding_rows)
    assert amounts == [Decimal("50.00"), Decimal("50.01")]
    assert sum(amounts) == Decimal("100.01")
    assert all(row["currency"] == "INR" for row in rounding_rows)
    assert date.fromisoformat(rounding_rows[0]["event_date"]) == datetime.now(timezone.utc).date()


@pytest.mark.asyncio
async def test_approval_dispute_payout_refund_and_reconciliation(client, auth):
    marker = uuid4().hex[:10]
    _, admin_id = await _admin_context()
    sales_auth, sales_id = await _create_role_user(client, auth)
    approver_auth, _ = await _create_role_user(client, auth)
    today = date.today()

    _, _ = await _create_plan(
        client,
        auth,
        sales_id,
        f"FLOW-{marker}",
        rate_pct="10",
        approval_matrix=[
            {
                "min_amount": "0",
                "max_amount": None,
                "required_any": ["finance.report.read"],
            }
        ],
    )
    deal_id = await _deal_and_win(client, auth, sales_id, marker, "100000")
    rows = await _commissions_for_deal(client, auth, deal_id)
    assert len(rows) == 1
    commission = rows[0]
    commission_id = commission["id"]
    assert commission["commission_amount"] == "10000.00"
    assert commission["status"] == "calculated"

    own_approval = await client.post(
        f"{BASE}/commissions/{commission_id}/status",
        headers=sales_auth,
        json={"status": "approved"},
    )
    assert own_approval.status_code == 403, own_approval.text
    matrix_denied = await client.post(
        f"{BASE}/commissions/{commission_id}/status",
        headers=approver_auth,
        json={"status": "approved"},
    )
    assert matrix_denied.status_code == 403, matrix_denied.text
    approved = await client.post(
        f"{BASE}/commissions/{commission_id}/status",
        headers=auth,
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_by_id"] == str(admin_id)

    batch_key = f"batch-{marker}"
    batch_payload = {
        "period_start": (today - timedelta(days=2)).isoformat(),
        "period_end": (today + timedelta(days=2)).isoformat(),
        "currency": "INR",
        "commission_ids": [commission_id],
        "idempotency_key": batch_key,
    }
    batch = await client.post(
        f"{BASE}/commission-payout-batches", headers=auth, json=batch_payload
    )
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]
    assert batch.json()["status"] == "draft"
    assert batch.json()["item_count"] == 1
    batch_retry = await client.post(
        f"{BASE}/commission-payout-batches", headers=auth, json=batch_payload
    )
    assert batch_retry.status_code == 201, batch_retry.text
    assert batch_retry.json()["id"] == batch_id
    duplicate_batch = await client.post(
        f"{BASE}/commission-payout-batches",
        headers=auth,
        json={**batch_payload, "idempotency_key": f"batch-other-{marker}"},
    )
    assert duplicate_batch.status_code == 422, duplicate_batch.text

    beneficiary_approve = await client.post(
        f"{BASE}/commission-payout-batches/{batch_id}/approve", headers=sales_auth
    )
    assert beneficiary_approve.status_code == 403, beneficiary_approve.text
    batch_approved = await client.post(
        f"{BASE}/commission-payout-batches/{batch_id}/approve", headers=auth
    )
    assert batch_approved.status_code == 200, batch_approved.text
    assert batch_approved.json()["status"] == "approved"

    beneficiary_post = await client.post(
        f"{BASE}/commission-payout-batches/{batch_id}/post",
        headers=sales_auth,
        json={},
    )
    assert beneficiary_post.status_code == 403, beneficiary_post.text
    posted = await client.post(
        f"{BASE}/commission-payout-batches/{batch_id}/post",
        headers=auth,
        json={"idempotency_key": f"post-{marker}"},
    )
    assert posted.status_code == 200, posted.text
    assert posted.json()["status"] == "posted"
    assert posted.json()["payroll_reference"]
    first_exported_at = posted.json()["payroll_export"]["exported_at"]
    posted_retry = await client.post(
        f"{BASE}/commission-payout-batches/{batch_id}/post",
        headers=auth,
        json={"idempotency_key": f"post-retry-{marker}"},
    )
    assert posted_retry.status_code == 200, posted_retry.text
    assert posted_retry.json()["payroll_reference"] == posted.json()["payroll_reference"]
    assert posted_retry.json()["payroll_export"]["exported_at"] == first_exported_at

    async with AsyncSessionLocal() as db:
        paid = await db.get(Commission, UUID(commission_id))
        assert paid is not None
        assert paid.status == "paid"
        assert paid.payout_batch_id == UUID(batch_id)
        outbox_count = await db.scalar(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.entity_id == UUID(batch_id),
                OutboxEvent.event_type == "commission.payout.posted",
            )
        )
        assert outbox_count == 1

    refund_key = f"refund-{marker}"
    refund_payload = {
        "commission_id": commission_id,
        "amount": "100000",
        "reason": "Customer refunded the order",
        "currency": "INR",
        "idempotency_key": refund_key,
    }
    refund = await client.post(
        f"{BASE}/commission-refunds", headers=auth, json=refund_payload
    )
    assert refund.status_code == 201, refund.text
    refund_data = refund.json()
    assert len(refund_data["clawbacks"]) == 1
    assert refund_data["clawbacks"][0]["commission_amount"] == "-10000.00"
    assert refund_data["clawbacks"][0]["parent_commission_id"] == commission_id
    assert refund_data["clawbacks"][0]["event_type"] == "refund_clawback"
    refund_retry = await client.post(
        f"{BASE}/commission-refunds", headers=auth, json=refund_payload
    )
    assert refund_retry.status_code == 201, refund_retry.text
    assert refund_retry.json()["event_id"] == refund_data["event_id"]
    assert len(refund_retry.json()["clawbacks"]) == 1
    bad_currency = await client.post(
        f"{BASE}/commission-refunds",
        headers=auth,
        json={
            "commission_id": commission_id,
            "amount": "100",
            "reason": "Wrong currency",
            "currency": "USD",
        },
    )
    assert bad_currency.status_code == 422, bad_currency.text

    dispute = await client.post(
        f"{BASE}/commissions/{commission_id}/disputes",
        headers=sales_auth,
        json={"reason": "Missing split credit", "requested_amount": "500.00"},
    )
    assert dispute.status_code == 201, dispute.text
    dispute_id = dispute.json()["id"]
    own_resolution = await client.post(
        f"{BASE}/commission-disputes/{dispute_id}/resolve",
        headers=sales_auth,
        json={"status": "accepted", "resolution_notes": "Self approval"},
    )
    assert own_resolution.status_code == 403, own_resolution.text
    resolved = await client.post(
        f"{BASE}/commission-disputes/{dispute_id}/resolve",
        headers=auth,
        json={
            "status": "accepted",
            "resolution_notes": "Approved goodwill adjustment",
            "adjustment_amount": "500.00",
        },
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "accepted"
    assert resolved.json()["adjustment_amount"] == "500.00"
    disputes = await client.get(
        f"{BASE}/commission-disputes",
        headers=auth,
        params={"commission_id": commission_id},
    )
    assert disputes.status_code == 200, disputes.text
    assert any(row["id"] == dispute_id for row in disputes.json())

    adjustment_key = f"adjust-{marker}"
    adjustment = await client.post(
        f"{BASE}/commission-adjustments",
        headers=auth,
        json={
            "owner_id": str(sales_id),
            "commission_id": commission_id,
            "amount": "-100.00",
            "reason": "Manual correction",
            "currency": "INR",
            "event_date": today.isoformat(),
            "idempotency_key": adjustment_key,
        },
    )
    assert adjustment.status_code == 201, adjustment.text
    adjustment_id = adjustment.json()["id"]
    assert adjustment.json()["event_type"] == "manual_adjustment"
    adjustment_retry = await client.post(
        f"{BASE}/commission-adjustments",
        headers=auth,
        json={
            "owner_id": str(sales_id),
            "commission_id": commission_id,
            "amount": "-100.00",
            "reason": "Manual correction",
            "currency": "INR",
            "event_date": today.isoformat(),
            "idempotency_key": adjustment_key,
        },
    )
    assert adjustment_retry.status_code == 201, adjustment_retry.text
    assert adjustment_retry.json()["id"] == adjustment_id

    statement = await client.get(
        f"{BASE}/commission-statements/{sales_id}",
        headers=auth,
        params={
            "period_start": (today - timedelta(days=2)).isoformat(),
            "period_end": (today + timedelta(days=2)).isoformat(),
            "currency": "INR",
        },
    )
    assert statement.status_code == 200, statement.text
    statement_data = statement.json()
    assert statement_data["currency"] == "INR"
    assert statement_data["currencies"] == ["INR"]
    assert statement_data["net_total"] == "400.00"
    assert {line["event_type"] for line in statement_data["lines"]} >= {
        "deal_won",
        "refund_clawback",
        "dispute_adjustment",
        "manual_adjustment",
    }
    usd_statement = await client.get(
        f"{BASE}/commission-statements/{sales_id}",
        headers=auth,
        params={"currency": "USD"},
    )
    assert usd_statement.status_code == 200, usd_statement.text
    assert usd_statement.json()["net_total"] == "0.00"
    assert usd_statement.json()["lines"] == []

    reconciliation = await client.get(
        f"{BASE}/commission-reconciliation",
        headers=auth,
        params={"currency": "INR"},
    )
    assert reconciliation.status_code == 200, reconciliation.text
    recon_data = reconciliation.json()
    assert recon_data["balanced"] is True
    assert "net_total" in recon_data
    batch_row = next(row for row in recon_data["payout_batches"] if row["batch_id"] == batch_id)
    assert batch_row["balanced"] is True
    assert batch_row["total_amount"] == "10000.00"
    assert batch_row["item_total"] == "10000.00"

    export = await client.get(
        f"{BASE}/commission-audit-export",
        headers=auth,
        params={"currency": "INR"},
    )
    assert export.status_code == 200, export.text
    export_rows = export.json()["rows"]
    assert export.json()["row_count"] == len(export_rows) >= 4
    assert any(row["id"] == commission_id for row in export_rows)
    assert any(row["id"] == refund_data["clawbacks"][0]["id"] for row in export_rows)
    assert any(row["id"] == adjustment_id for row in export_rows)

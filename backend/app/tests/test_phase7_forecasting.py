from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import Deal
from app.modules.finance.models import Invoice, Payment
from app.modules.identity.models import User
from app.modules.inventory.models import Product
from app.modules.sales.models import SalesOrder, SalesOrderLine

BASE = "/api/v1/crm"
PASSWORD = "Quartz!Maple#R8v"


async def _admin_context():
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert admin is not None
        return admin.tenant_id, admin.id


async def _create_deal_record(tenant_id, admin_id, *, marker, **extra):
    deal = Deal(
        tenant_id=tenant_id,
        created_by_id=admin_id,
        name=f"Forecast Deal {marker}",
        stage="qualification",
        amount=extra.pop("amount", Decimal("50000.00")),
        probability=extra.pop("probability", 80),
        owner_id=extra.pop("owner_id", admin_id),
        **extra,
    )
    async with AsyncSessionLocal() as db:
        db.add(deal)
        await db.commit()
        await db.refresh(deal)
    return deal


async def _log_activity(client, auth, deal_id, *, subject=None):
    response = await client.post(
        f"{BASE}/activities",
        headers=auth,
        json={
            "subject": subject or f"Discovery {uuid4().hex[:6]}",
            "activity_type": "call",
            "related_entity": "deal",
            "related_id": deal_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_deal_api(client, auth, admin_id, marker, *, expected_close_date, **extra):
    payload = {
        "name": f"Forecast API Deal {marker}",
        "stage": "qualification",
        "amount": "100000",
        "probability": 30,
        "expected_close_date": expected_close_date.isoformat(),
        "owner_id": str(admin_id),
        "next_step": "Send proposal",
        **extra,
    }
    response = await client.post(f"{BASE}/deals", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_customer(client, auth, marker):
    response = await client.post(
        "/api/v1/sales/customers",
        headers=auth,
        json={
            "code": f"FC-{marker[:8].upper()}",
            "name": f"Forecast Customer {marker[:8]}",
            "email": f"forecast-{marker}@example.com",
            "phone": f"96{marker[:8]}",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _role_user(client, auth, slug):
    roles = await client.get("/api/v1/roles", headers=auth)
    assert roles.status_code == 200, roles.text
    role_id = next(row["id"] for row in roles.json() if row["slug"] == slug)
    marker = uuid4().hex[:10]
    email = f"forecast-{slug}-{marker}@example.com"
    created = await client.post(
        "/api/v1/users",
        headers=auth,
        json={
            "email": email,
            "password": PASSWORD,
            "full_name": f"Forecast {slug} {marker}",
            "role_ids": [role_id],
        },
    )
    assert created.status_code == 201, created.text
    token = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert token.status_code == 200, token.text
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


@pytest.mark.asyncio
async def test_stage_probability_close_date_and_closed_deal_exclusion(client, auth):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    period_start = date(2032, 3, 1)
    period_end = date(2032, 3, 31)
    close_date = date(2032, 3, 20)

    deal = await _create_deal_api(
        client, auth, admin_id, marker, expected_close_date=close_date
    )
    assert deal["weighted_amount"] == "30000.00"
    updated = await client.patch(
        f"{BASE}/deals/{deal['id']}", headers=auth, json={"probability": 60}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["weighted_amount"] == "60000.00"
    invalid = await client.patch(
        f"{BASE}/deals/{deal['id']}", headers=auth, json={"probability": 101}
    )
    assert invalid.status_code == 422

    await _log_activity(client, auth, deal["id"])
    report = await client.get(
        f"{BASE}/forecast",
        headers=auth,
        params={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    )
    assert report.status_code == 200, report.text
    row = next(item for item in report.json()["deals"] if item["deal_id"] == deal["id"])
    assert row["category"] == "best_case"
    assert row["weighted_amount"] == "60000.00"

    stages = await client.get(f"{BASE}/stages", headers=auth, params={"size": 100})
    assert stages.status_code == 200, stages.text
    all_stages = stages.json()["items"]
    current = next(s for s in all_stages if s["code"] == "qualification")
    target = next(
        s
        for s in sorted(all_stages, key=lambda item: item["sequence"])
        if s["sequence"] > current["sequence"] and not s["is_won"] and not s["is_lost"]
    )
    bad_probability = target["probability_default"] + 1
    if bad_probability > 100:
        bad_probability = target["probability_default"] - 1
    mismatch = await client.post(
        f"{BASE}/deals/{deal['id']}/advance",
        headers=auth,
        json={"stage": target["code"], "probability": bad_probability},
    )
    assert mismatch.status_code == 422
    bad_date = await client.post(
        f"{BASE}/deals/{deal['id']}/advance",
        headers=auth,
        json={"stage": target["code"], "next_step_due": "2032-03-25"},
    )
    assert bad_date.status_code == 422
    advanced = await client.post(
        f"{BASE}/deals/{deal['id']}/advance",
        headers=auth,
        json={"stage": target["code"]},
    )
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["probability"] == target["probability_default"]
    assert advanced.json()["weighted_amount"] == str(
        (Decimal("100000") * Decimal(target["probability_default"]) / Decimal(100)).quantize(
            Decimal("0.01")
        )
    )

    won = await client.post(f"{BASE}/deals/{deal['id']}/win", headers=auth, json={})
    assert won.status_code == 200, won.text
    assert won.json()["probability"] == 100
    assert won.json()["weighted_amount"] == "100000.00"
    closed_patch = await client.patch(
        f"{BASE}/deals/{deal['id']}", headers=auth, json={"expected_close_date": "2032-03-21"}
    )
    assert closed_patch.status_code == 422
    closed_probability = await client.patch(
        f"{BASE}/deals/{deal['id']}", headers=auth, json={"probability": 80}
    )
    assert closed_probability.status_code == 422

    after = await client.get(
        f"{BASE}/forecast",
        headers=auth,
        params={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    )
    assert after.status_code == 200, after.text
    closed_row = next(item for item in after.json()["deals"] if item["deal_id"] == deal["id"])
    assert closed_row["category"] == "closed_won"
    assert closed_row["excluded_reason"] == "closed"
    assert after.json()["categories"]["committed"]["count"] == 0
    assert after.json()["amounts"]["committed"] == "0.00"


@pytest.mark.asyncio
async def test_forecast_snapshot_immutability_and_reasoned_adjustments(client, auth):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    period_start = date(2034, 4, 1)
    period_end = date(2034, 4, 30)
    deal = await _create_deal_record(
        tenant_id,
        admin_id,
        marker=marker,
        amount=Decimal("50000.00"),
        probability=80,
        expected_close_date=date(2034, 4, 15),
        next_step="Confirm signature",
    )
    await _log_activity(client, auth, str(deal.id))
    report = await client.get(
        f"{BASE}/forecast",
        headers=auth,
        params={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    )
    assert report.status_code == 200, report.text
    assert report.json()["amounts"]["committed"] == "50000.00"
    assert report.json()["amounts"]["forecast_total"] == "40000.00"
    assert report.json()["commit_criteria_version"] == "forecast_commit_v1"

    created = await client.post(
        f"{BASE}/forecast/snapshots",
        headers=auth,
        json={
            "name": f"April snapshot {marker}",
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "scope_type": "company",
            "currency": "INR",
        },
    )
    assert created.status_code == 201, created.text
    snapshot = created.json()
    assert snapshot["inputs_hash"]
    assert snapshot["committed_amount"] == "50000.00"
    assert snapshot["forecast_total_amount"] == "40000.00"
    assert snapshot["items"]

    assert (
        await client.patch(
            f"{BASE}/forecast/snapshots/{snapshot['id']}", headers=auth, json={"name": "changed"}
        )
    ).status_code == 405
    assert (
        await client.delete(f"{BASE}/forecast/snapshots/{snapshot['id']}", headers=auth)
    ).status_code == 405

    invalid_reason = await client.post(
        f"{BASE}/forecast/adjustments",
        headers=auth,
        json={
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "category": "committed",
            "amount": "1000.00",
            "reason": "  ",
        },
    )
    assert invalid_reason.status_code == 422
    adjustment = await client.post(
        f"{BASE}/forecast/adjustments",
        headers=auth,
        json={
            "snapshot_id": snapshot["id"],
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "category": "committed",
            "amount": "5000.00",
            "reason": "Signed contract expected earlier",
        },
    )
    assert adjustment.status_code == 201, adjustment.text
    body = adjustment.json()
    assert body["reason"] == "Signed contract expected earlier"
    assert body["adjusted_by_id"]
    assert body["amount"] == "5000.00"
    listed = await client.get(
        f"{BASE}/forecast/adjustments",
        headers=auth,
        params={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    )
    assert listed.status_code == 200
    assert any(row["id"] == body["id"] for row in listed.json())

    updated_report = await client.get(
        f"{BASE}/forecast",
        headers=auth,
        params={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    )
    assert updated_report.status_code == 200, updated_report.text
    updated = updated_report.json()
    assert updated["amounts"]["committed"] == "50000.00"
    assert updated["amounts"]["adjustment_total"] == "5000.00"
    assert updated["amounts"]["forecast_total"] == "45000.00"
    assert updated["categories"]["committed"]["adjustment_amount"] == "5000.00"
    assert updated["scenarios"]["worst_case"]["amount"] == "55000.00"
    assert updated["scenarios"]["expected"]["amount"] == "45000.00"

    unchanged = await client.get(
        f"{BASE}/forecast/snapshots/{snapshot['id']}", headers=auth
    )
    assert unchanged.status_code == 200, unchanged.text
    snapshot_again = unchanged.json()
    assert snapshot_again["committed_amount"] == "50000.00"
    assert snapshot_again["forecast_total_amount"] == "40000.00"
    assert snapshot_again["inputs_hash"] == snapshot["inputs_hash"]


@pytest.mark.asyncio
async def test_actuals_connect_orders_invoices_and_receipts_without_double_counting(
    client, auth
):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    customer = await _create_customer(client, auth, marker)
    period_start = date(2033, 5, 1)
    period_end = date(2033, 5, 31)
    in_period = date(2033, 5, 12)
    order_number = f"SO-{marker}"
    async with AsyncSessionLocal() as db:
        order = SalesOrder(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            order_number=order_number,
            customer_id=UUID(customer["id"]),
            order_date=in_period,
            status="confirmed",
            subtotal=Decimal("1000.00"),
            tax=Decimal("180.00"),
            total=Decimal("1180.00"),
        )
        draft_order = SalesOrder(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            order_number=f"SO-DRAFT-{marker}",
            customer_id=UUID(customer["id"]),
            order_date=in_period,
            status="draft",
            subtotal=Decimal("777.00"),
            tax=Decimal("0.00"),
            total=Decimal("777.00"),
        )
        db.add_all([order, draft_order])
        await db.flush()
        inactive_product = Product(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            sku=f"SKU-{marker}",
            name=f"Risk Product {marker}",
            sale_price=Decimal("100.00"),
            is_active=False,
        )
        db.add(inactive_product)
        await db.flush()
        db.add(
            SalesOrderLine(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                order_id=order.id,
                product_id=inactive_product.id,
                quantity=Decimal("1.000"),
                unit_price=Decimal("1000.00"),
            )
        )
        invoice = Invoice(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            invoice_number=f"INV-FC-{marker}",
            customer_id=UUID(customer["id"]),
            issue_date=in_period,
            status="sent",
            subtotal=Decimal("1000.00"),
            tax=Decimal("180.00"),
            total=Decimal("1180.00"),
            currency="INR",
            source_order_id=order.id,
        )
        draft_invoice = Invoice(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            invoice_number=f"INV-DRAFT-{marker}",
            customer_id=UUID(customer["id"]),
            issue_date=in_period,
            status="draft",
            subtotal=Decimal("999.00"),
            tax=Decimal("0.00"),
            total=Decimal("999.00"),
            currency="INR",
            source_order_id=order.id,
        )
        usd_invoice = Invoice(
            tenant_id=tenant_id,
            created_by_id=admin_id,
            invoice_number=f"INV-USD-{marker}",
            customer_id=UUID(customer["id"]),
            issue_date=in_period,
            status="sent",
            subtotal=Decimal("500.00"),
            tax=Decimal("0.00"),
            total=Decimal("500.00"),
            currency="USD",
        )
        db.add_all([invoice, draft_invoice, usd_invoice])
        await db.flush()
        payments = [
            Payment(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                invoice_id=invoice.id,
                amount=Decimal("400.00"),
                method="bank",
                paid_on=in_period,
                idempotency_key=f"pay-{marker}-1",
            ),
            Payment(
                tenant_id=tenant_id,
                created_by_id=admin_id,
                invoice_id=invoice.id,
                amount=Decimal("400.00"),
                method="bank",
                paid_on=in_period,
                idempotency_key=f"pay-{marker}-2",
            ),
        ]
        db.add_all(payments)
        await db.commit()

    report = await client.get(
        f"{BASE}/forecast",
        headers=auth,
        params={
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "currency": "INR",
        },
    )
    assert report.status_code == 200, report.text
    body = report.json()
    actuals = body["actuals"]
    assert actuals["booked_order_amount"] == "1000.00"
    assert actuals["booked_order_count"] == 1
    assert actuals["invoiced_amount"] == "1000.00"
    assert actuals["invoiced_count"] == 1
    assert actuals["collected_amount"] == "800.00"
    assert actuals["collected_count"] == 2
    assert actuals["actual_revenue_amount"] == "1000.00"
    assert actuals["currency"] == "INR"
    codes = {row["code"] for row in body["data_quality_warnings"]}
    assert "currency_mismatch" in codes
    risk_types = {row["type"] for row in body["product_fulfilment_risks"]}
    assert "product_risk" in risk_types


@pytest.mark.asyncio
async def test_period_boundary_timezone_snapshot_accuracy_scenarios_and_permissions(
    client, auth
):
    marker = uuid4().hex[:10]
    tenant_id, admin_id = await _admin_context()
    period_start = date(2030, 1, 1)
    period_end = date(2030, 1, 31)
    plus_five_thirty = timezone.utc
    inside = await _create_deal_record(
        tenant_id,
        admin_id,
        marker=f"{marker}in",
        amount=Decimal("1000.00"),
        probability=100,
        expected_close_date=date(2030, 1, 20),
        won_at=datetime(2030, 1, 31, 23, 30, tzinfo=plus_five_thirty),
    )
    outside = await _create_deal_record(
        tenant_id,
        admin_id,
        marker=f"{marker}out",
        amount=Decimal("2000.00"),
        probability=100,
        expected_close_date=date(2030, 1, 20),
        won_at=datetime(2030, 2, 1, 0, 30, tzinfo=plus_five_thirty),
    )
    assert inside.id != outside.id
    report = await client.get(
        f"{BASE}/forecast",
        headers=auth,
        params={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    )
    assert report.status_code == 200, report.text
    actuals = report.json()["actuals"]
    assert actuals["won_deal_amount"] == "1000.00"
    assert actuals["won_deal_count"] == 1
    assert actuals["won_deal_ids"] == [str(inside.id)]

    future_start = date(2036, 6, 1)
    future_end = date(2036, 6, 30)
    committed_deal = await _create_deal_record(
        tenant_id,
        admin_id,
        marker=f"{marker}c",
        amount=Decimal("10000.00"),
        probability=80,
        expected_close_date=date(2036, 6, 10),
        next_step="Finalize order",
    )
    pipeline_deal = await _create_deal_record(
        tenant_id,
        admin_id,
        marker=f"{marker}p",
        amount=Decimal("20000.00"),
        probability=20,
        expected_close_date=date(2036, 6, 20),
        next_step="Qualify",
    )
    await _log_activity(client, auth, str(committed_deal.id))
    await _log_activity(client, auth, str(pipeline_deal.id))

    snapshot = await client.post(
        f"{BASE}/forecast/snapshots",
        headers=auth,
        json={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
            "scope_type": "company",
            "currency": "INR",
        },
    )
    assert snapshot.status_code == 201, snapshot.text
    snapshot_body = snapshot.json()
    assert snapshot_body["committed_amount"] == "10000.00"
    assert snapshot_body["weighted_amount"] == "12000.00"
    assert snapshot_body["forecast_total_amount"] == "12000.00"

    scenarios = await client.get(
        f"{BASE}/forecast/scenarios",
        headers=auth,
        params={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
        },
    )
    assert scenarios.status_code == 200, scenarios.text
    scenario_body = scenarios.json()
    assert set(scenario_body["scenarios"]) == {"worst_case", "expected", "best_case"}
    assert scenario_body["scenarios"]["worst_case"]["amount"] == "10000.00"
    assert scenario_body["scenarios"]["expected"]["amount"] == "12000.00"
    assert scenario_body["scenarios"]["best_case"]["amount"] == "30000.00"

    drilldown = await client.get(
        f"{BASE}/forecast/drilldown",
        headers=auth,
        params={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
            "group_by": "category",
        },
    )
    assert drilldown.status_code == 200, drilldown.text
    groups = {row["key"]: row for row in drilldown.json()["groups"]}
    assert groups["committed"]["amount"] == "10000.00"
    assert groups["pipeline"]["amount"] == "20000.00"
    owner_drill = await client.get(
        f"{BASE}/forecast/drilldown",
        headers=auth,
        params={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
            "group_by": "owner",
        },
    )
    assert owner_drill.status_code == 200, owner_drill.text
    assert any(row["key"] == str(admin_id) for row in owner_drill.json()["groups"])

    accuracy = await client.get(
        f"{BASE}/forecast/accuracy",
        headers=auth,
        params={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
        },
    )
    assert accuracy.status_code == 200, accuracy.text
    accuracy_rows = accuracy.json()["snapshots"]
    assert any(row["snapshot_id"] == snapshot_body["id"] for row in accuracy_rows)
    row = next(row for row in accuracy_rows if row["snapshot_id"] == snapshot_body["id"])
    assert row["predicted_committed_amount"] == "10000.00"
    assert row["predicted_weighted_amount"] == "12000.00"

    viewer_headers = await _role_user(client, auth, "viewer")
    viewer_read = await client.get(
        f"{BASE}/forecast",
        headers=viewer_headers,
        params={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
        },
    )
    assert viewer_read.status_code == 200, viewer_read.text
    viewer_snapshot = await client.post(
        f"{BASE}/forecast/snapshots",
        headers=viewer_headers,
        json={
            "period_start": future_start.isoformat(),
            "period_end": future_end.isoformat(),
        },
    )
    assert viewer_snapshot.status_code == 403

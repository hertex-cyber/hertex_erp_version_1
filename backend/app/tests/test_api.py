import time
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import totp_code


@pytest.mark.asyncio
async def test_health(client):
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["environment"] == "test"


@pytest.mark.asyncio
async def test_login_returns_tokens_and_identity(client):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@hertex.dev", "password": "Admin@12345"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["access_token"]
    assert body["refresh_token"] is None
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == "admin@hertex.dev"


@pytest.mark.asyncio
async def test_login_rejects_bad_password(client):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@hertex.dev", "password": "wrong-password"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_analytics_requires_authentication(client):
    response = await client.get("/api/v1/analytics/dashboard")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_dashboard_returns_operating_snapshot(client, auth):
    response = await client.get("/api/v1/analytics/dashboard", headers=auth)
    assert response.status_code == 200
    body = response.json()
    kpis = body["kpis"]
    for key in ("revenue", "cash_collected", "receivables", "stock_value", "lead_count"):
        assert key in kpis
    assert isinstance(body["revenue_trend"], list)
    assert isinstance(body["recent_activity"], list)


@pytest.mark.asyncio
async def test_stock_levels_are_valued(client, auth):
    response = await client.get("/api/v1/inventory/stock-levels", headers=auth)
    assert response.status_code == 200
    rows = response.json()
    assert rows
    row = rows[0]
    for key in ("sku", "name", "on_hand", "stock_value", "below_reorder"):
        assert key in row


@pytest.mark.asyncio
async def test_create_and_search_lead(client, auth):
    created = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": "Pytest Prospect", "email": "prospect@example.com", "source": "web"},
    )
    assert created.status_code == 201, created.text
    lead = created.json()
    assert lead["name"] == "Pytest Prospect"

    found = await client.get("/api/v1/crm/leads", headers=auth, params={"q": "Pytest Prospect"})
    assert found.status_code == 200
    assert any(row["id"] == lead["id"] for row in found.json()["items"])


@pytest.mark.asyncio
async def test_pos_checkout_creates_sale(client, auth):
    stock_levels = await client.get("/api/v1/inventory/stock-levels", headers=auth)
    assert stock_levels.status_code == 200, stock_levels.text
    stocked = [row for row in stock_levels.json() if Decimal(row["on_hand"]) > 0]
    assert stocked, "The idempotency test requires a seeded product with available stock"
    product_id = stocked[0]["product_id"]

    session = await client.post(
        "/api/v1/pos/sessions",
        headers=auth,
        json={"terminal_name": "Pytest counter", "opening_cash": 250},
    )
    assert session.status_code == 201, session.text

    checkout = await client.post(
        "/api/v1/pos/checkout",
        headers=auth,
        json={
            "session_id": session.json()["id"],
            "payment_method": "cash",
            "lines": [{"product_id": product_id, "quantity": 1}],
        },
    )
    assert checkout.status_code == 201, checkout.text
    sale = checkout.json()
    assert sale["status"] == "completed"
    assert float(sale["total"]) > 0

    invoices = await client.get("/api/v1/finance/invoices", headers=auth, params={"size": 200})
    assert invoices.status_code == 200, invoices.text
    invoice = next(row for row in invoices.json()["items"] if row["source_order_id"] == sale["sales_order_id"])
    assert invoice["status"] == "paid"
    assert Decimal(invoice["amount_paid"]) == Decimal(invoice["total"])
    payments = await client.get("/api/v1/finance/payments", headers=auth, params={"invoice_id": invoice["id"]})
    assert payments.status_code == 200, payments.text
    payment = next(row for row in payments.json()["items"] if row["invoice_id"] == invoice["id"])
    assert payment["method"] == "cash"
    assert payment["journal_entry_id"]
    journal = await client.get("/api/v1/finance/journal-entries", headers=auth, params={"size": 200})
    tender_journal = next(row for row in journal.json()["items"] if row["id"] == payment["journal_entry_id"])
    assert tender_journal["status"] == "posted"
    assert sum(Decimal(line["debit"]) for line in tender_journal["lines"]) == Decimal(payment["amount"])
    assert sum(Decimal(line["credit"]) for line in tender_journal["lines"]) == Decimal(payment["amount"])

    closed = await client.post(
        f"/api/v1/pos/sessions/{session.json()['id']}/close",
        headers=auth,
        params={"closing_cash": 1000},
    )
    assert closed.status_code == 200


@pytest.mark.asyncio
async def test_assistant_answers_revenue_question(client, auth):
    response = await client.post(
        "/api/v1/ai/ask",
        headers=auth,
        json={"question": "How is revenue trending?"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "revenue"
    assert body["answer"]
    assert body["suggestions"]


async def _create_auth_user(client, auth, label):
    email = f"{label}-{uuid4().hex[:8]}@example.com"
    password = "Str0ng!Pass-2026"
    created = await client.post(
        "/api/v1/users",
        headers=auth,
        json={"email": email, "password": password, "full_name": "Auth Test User"},
    )
    assert created.status_code == 201, created.text
    return email, password, created.json()["id"]


@pytest.mark.asyncio
async def test_weak_passwords_are_rejected(client):
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "tenant_name": "Weak Pass Co",
            "full_name": "Weak User",
            "email": f"weak-{uuid4().hex[:8]}@example.com",
            "password": "short1!",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_login_sets_refresh_cookie_and_csrf(client):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@hertex.dev", "password": "Admin@12345"},
    )
    assert response.status_code == 200
    assert client.cookies.get("hertex_refresh")
    assert client.cookies.get("hertex_csrf")


@pytest.mark.asyncio
async def test_cookie_refresh_requires_csrf_header(client):
    await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@hertex.dev", "password": "Admin@12345"},
    )
    rejected = await client.post("/api/v1/auth/refresh", json={})
    assert rejected.status_code == 401

    csrf = client.cookies.get("hertex_csrf")
    body_token_bypass = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": "attacker-controlled-token"}
    )
    assert body_token_bypass.status_code == 401

    accepted = await client.post(
        "/api/v1/auth/refresh",
        json={},
        headers={"x-csrf-token": csrf},
        cookies={
            "hertex_refresh": client.cookies.get("hertex_refresh"),
            "hertex_csrf": csrf,
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["access_token"]


@pytest.mark.asyncio
async def test_failed_logins_lock_account(client, auth):
    email, password, _ = await _create_auth_user(client, auth, "lockout")
    for _ in range(settings.MAX_FAILED_LOGINS):
        rejected = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert rejected.status_code == 401

    locked = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert locked.status_code == 401
    assert "locked" in locked.json()["detail"].lower()


@pytest.mark.asyncio
async def test_mfa_challenge_and_recovery_code(client, auth):
    email, password, _ = await _create_auth_user(client, auth, "mfa")
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    setup = await client.post("/api/v1/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    from app.db.session import AsyncSessionLocal
    from app.modules.identity.models import User
    async with AsyncSessionLocal() as db:
        stored_user = await db.scalar(select(User).where(User.email == email))
        assert stored_user is not None
        assert stored_user.mfa_secret.startswith("enc:v1:")
    recovery_codes = setup.json()["recovery_codes"]

    enabled = await client.post(
        "/api/v1/auth/mfa/enable",
        headers=headers,
        json={"code": totp_code(secret), "recovery_codes": recovery_codes},
    )
    assert enabled.status_code == 200, enabled.text

    challenged = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert challenged.status_code == 200
    challenge_token = challenged.json()["challenge_token"]
    verified = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"challenge_token": challenge_token, "code": totp_code(secret, int(time.time()) // 30 + 1)},
    )
    assert verified.status_code == 200, verified.text

    challenged = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert challenged.status_code == 200
    recovered = await client.post(
        "/api/v1/auth/mfa/verify",
        json={"challenge_token": challenged.json()["challenge_token"], "recovery_code": recovery_codes[0]},
    )
    assert recovered.status_code == 200, recovered.text


@pytest.mark.asyncio
async def test_revoking_session_invalidates_access_token(client):
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@hertex.dev", "password": "Admin@12345"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    sessions = await client.get("/api/v1/auth/sessions", headers=headers)
    assert sessions.status_code == 200
    current = next(row for row in sessions.json() if row["current"])

    revoked = await client.delete(f"/api/v1/auth/sessions/{current['id']}", headers=headers)
    assert revoked.status_code == 200
    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 401


@pytest.mark.asyncio
async def test_password_reset_flow(client, auth):
    email, password, _ = await _create_auth_user(client, auth, "reset")
    requested = await client.post("/api/v1/auth/forgot-password", json={"email": email})
    assert requested.status_code == 200
    token = requested.json()["dev_token"]
    assert token

    new_password = "N3w!Secure-Pass-2026"
    reset = await client.post(
        "/api/v1/auth/reset-password", json={"token": token, "new_password": new_password}
    )
    assert reset.status_code == 200, reset.text

    old_login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert old_login.status_code == 401
    new_login = await client.post("/api/v1/auth/login", json={"email": email, "password": new_password})
    assert new_login.status_code == 200


@pytest.mark.asyncio
async def test_security_overview(client, auth):
    response = await client.get("/api/v1/auth/security", headers=auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["password_policy"]["min_length"] >= 12
    assert "mfa" in body
    assert any(session["current"] for session in body["sessions"])


@pytest.mark.asyncio
async def test_stock_guard_rejects_unstocked_and_aggregates_duplicate_lines(client, auth):
    marker = uuid4().hex[:10].upper()
    created = await client.post(
        "/api/v1/inventory/products",
        headers=auth,
        json={
            "sku": f"NO-STOCK-{marker}",
            "name": "Unstocked test product",
            "sale_price": "10.00",
            "purchase_price": "5.00",
            "tax_rate": "0",
        },
    )
    assert created.status_code == 201, created.text
    from app.core.exceptions import ConflictError
    from app.db.session import AsyncSessionLocal
    from app.modules.identity.models import User
    from app.modules.inventory.stock_control import lock_products_and_validate_stock
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert user is not None
        with pytest.raises(ConflictError, match="Insufficient stock"):
            await lock_products_and_validate_stock(
                db,
                user,
                [
                    (UUID(created.json()["id"]), Decimal("1")),
                    (UUID(created.json()["id"]), Decimal("1")),
                ],
            )


@pytest.mark.asyncio
async def test_unverified_statutory_rules_cannot_be_activated(client, auth):
    from app.db.session import AsyncSessionLocal
    from app.modules.hr.models import StatutoryRule, StatutoryRuleSet
    from app.modules.identity.models import User
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert user is not None and user.tenant_id is not None
        rule_set = StatutoryRuleSet(
            tenant_id=user.tenant_id, created_by_id=user.id,
            code=f"UNVERIFIED-{uuid4().hex[:8]}", financial_year="2026-27",
            effective_from=date.today(), state_code="IN", status="draft",
        )
        db.add(rule_set)
        await db.flush()
        db.add(StatutoryRule(
            tenant_id=user.tenant_id, created_by_id=user.id, rule_set_id=rule_set.id,
            rule_key="pf", rule_value_json={"verification": "UNVERIFIED"},
            effective_from=date.today(), status="draft",
        ))
        rule_set_id = rule_set.id
        await db.commit()
    response = await client.post(
        f"/api/v1/hr/statutory-rule-sets/{rule_set_id}/activate", headers=auth
    )
    assert response.status_code == 409, response.text
    assert "Unverified statutory rules" in response.text


@pytest.mark.asyncio
async def test_pos_checkout_request_idempotency_replays_and_rejects_payload_reuse(client, auth):
    stock_levels = await client.get("/api/v1/inventory/stock-levels", headers=auth)
    assert stock_levels.status_code == 200, stock_levels.text
    stocked = [row for row in stock_levels.json() if Decimal(row["on_hand"]) > 0]
    assert stocked, "The idempotency test requires a seeded product with available stock"
    product_id = stocked[0]["product_id"]
    session = await client.post(
        "/api/v1/pos/sessions",
        headers=auth,
        json={"terminal_name": "Idempotency counter", "opening_cash": 0},
    )
    assert session.status_code == 201, session.text

    key = f"pos-checkout-{uuid4().hex}"
    headers = {**auth, "Idempotency-Key": key}
    payload = {
        "session_id": session.json()["id"],
        "payment_method": "cash",
        "notes": "idempotency replay test",
        "lines": [{"product_id": product_id, "quantity": 1}],
    }
    first = await client.post("/api/v1/pos/checkout", headers=headers, json=payload)
    assert first.status_code == 201, first.text

    replay = await client.post("/api/v1/pos/checkout", headers=headers, json=payload)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["sales_order_id"] == first.json()["sales_order_id"]
    assert replay.json()["sale_number"] == first.json()["sale_number"]

    changed_payload = {**payload, "notes": "different checkout payload"}
    mismatch = await client.post(
        "/api/v1/pos/checkout", headers=headers, json=changed_payload
    )
    assert mismatch.status_code == 409, mismatch.text


@pytest.mark.asyncio
async def test_pos_checkout_idempotency_record_and_sale_rollback_together(client, auth, monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.modules.finance import service as finance_service
    from app.modules.pos.models import PosCheckoutRequest, PosSale

    stock_levels = await client.get("/api/v1/inventory/stock-levels", headers=auth)
    assert stock_levels.status_code == 200, stock_levels.text
    stocked = [row for row in stock_levels.json() if Decimal(row["on_hand"]) > 0]
    assert stocked, "Rollback test requires a seeded product with available stock"
    product_id = stocked[0]["product_id"]

    key = f"pos-rollback-{uuid4().hex}"
    headers = {**auth, "Idempotency-Key": key}
    payload = {
        "session_id": None,
        "payment_method": "cash",
        "notes": f"rollback test {key}",
        "lines": [{"product_id": product_id, "quantity": 1}],
    }

    async def fail_journal(*args, **kwargs):
        raise RuntimeError("forced failure after idempotency record flush")

    monkeypatch.setattr(finance_service, "post_invoice_journal", fail_journal)
    with pytest.raises(RuntimeError, match="forced failure"):
        await client.post("/api/v1/pos/checkout", headers=headers, json=payload)

    async with AsyncSessionLocal() as db:
        assert await db.scalar(
            select(PosCheckoutRequest).where(PosCheckoutRequest.idempotency_key == key)
        ) is None
        assert await db.scalar(
            select(PosSale).where(PosSale.notes == f"rollback test {key}")
        ) is None

    monkeypatch.undo()
    retry = await client.post("/api/v1/pos/checkout", headers=headers, json=payload)
    assert retry.status_code == 201, retry.text


@pytest.mark.asyncio
async def test_pos_checkout_idempotency_keys_are_isolated_by_tenant():
    from app.db.session import AsyncSessionLocal
    from app.modules.identity.models import Tenant, User
    from app.modules.pos.models import PosCheckoutRequest, PosSale

    marker = uuid4().hex
    key = f"tenant-scope-{marker}"
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        assert user is not None and user.tenant_id is not None
        tenant_a = await db.get(Tenant, user.tenant_id)
        assert tenant_a is not None
        tenant_b = Tenant(name=f"Idempotency tenant {marker}", slug=f"idem-{marker}")
        db.add(tenant_b)
        await db.flush()

        sale_a = PosSale(
            tenant_id=tenant_a.id, sale_number=f"IDEMA-{marker[:12]}",
            subtotal=Decimal("1"), tax=Decimal("0"), total=Decimal("1"),
            payment_method="cash", status="completed",
        )
        sale_b = PosSale(
            tenant_id=tenant_b.id, sale_number=f"IDEMB-{marker[:12]}",
            subtotal=Decimal("1"), tax=Decimal("0"), total=Decimal("1"),
            payment_method="cash", status="completed",
        )
        db.add_all([sale_a, sale_b])
        await db.flush()
        request_a = PosCheckoutRequest(
            tenant_id=tenant_a.id, idempotency_key=key,
            request_hash="a" * 64, sale_id=sale_a.id,
        )
        request_b = PosCheckoutRequest(
            tenant_id=tenant_b.id, idempotency_key=key,
            request_hash="b" * 64, sale_id=sale_b.id,
        )
        db.add_all([request_a, request_b])
        await db.flush()

        rows_a = list((await db.scalars(
            select(PosCheckoutRequest).where(
                PosCheckoutRequest.tenant_id == tenant_a.id,
                PosCheckoutRequest.idempotency_key == key,
            )
        )).all())
        rows_b = list((await db.scalars(
            select(PosCheckoutRequest).where(
                PosCheckoutRequest.tenant_id == tenant_b.id,
                PosCheckoutRequest.idempotency_key == key,
            )
        )).all())
        assert len(rows_a) == 1 and rows_a[0].sale_id == sale_a.id
        assert len(rows_b) == 1 and rows_b[0].sale_id == sale_b.id
        await db.delete(request_a)
        await db.delete(request_b)
        await db.delete(sale_a)
        await db.delete(sale_b)
        await db.delete(tenant_b)
        await db.commit()


@pytest.mark.asyncio
async def test_pos_card_tender_posts_to_mapped_bank_gl_account(client, auth):
    from app.db.session import AsyncSessionLocal
    from app.modules.finance.models import Account, BankAccount

    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(__import__("app.modules.identity.models", fromlist=["User"]).User).where(
            __import__("app.modules.identity.models", fromlist=["User"]).User.email == "admin@hertex.dev"
        ))
        assert user is not None and user.tenant_id is not None
        marker = uuid4().hex[:10].upper()
        bank_ledger = Account(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            code=f"POSBANK{marker}",
            name="POS Card Settlement Clearing",
            account_type="asset",
        )
        db.add(bank_ledger)
        await db.flush()
        bank = BankAccount(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            name="POS Card Settlement",
            bank_name="Test Acquirer Clearing",
            account_number=f"TEST-{marker}",
            currency="INR",
            ledger_account_id=bank_ledger.id,
        )
        db.add(bank)
        await db.commit()
        bank_id = bank.id
        ledger_id = bank_ledger.id

    stock_levels = await client.get("/api/v1/inventory/stock-levels", headers=auth)
    assert stock_levels.status_code == 200, stock_levels.text
    stocked = [row for row in stock_levels.json() if Decimal(row["on_hand"]) > 0]
    assert stocked, "The POS tender test requires a seeded product with available stock"

    checkout = await client.post(
        "/api/v1/pos/checkout",
        headers=auth,
        json={
            "payment_method": "card",
            "bank_account_id": str(bank_id),
            "lines": [{"product_id": stocked[0]["product_id"], "quantity": 1}],
        },
    )
    assert checkout.status_code == 201, checkout.text
    sale = checkout.json()

    invoices = await client.get("/api/v1/finance/invoices", headers=auth, params={"size": 200})
    invoice = next(
        row for row in invoices.json()["items"]
        if row["source_order_id"] == sale["sales_order_id"]
    )
    payments = await client.get(
        "/api/v1/finance/payments", headers=auth, params={"invoice_id": invoice["id"]}
    )
    payment = next(row for row in payments.json()["items"] if row["invoice_id"] == invoice["id"])
    assert payment["method"] == "card"
    assert payment["bank_account_id"] == str(bank_id)

    journals = await client.get("/api/v1/finance/journal-entries", headers=auth, params={"size": 200})
    settlement = next(
        row for row in journals.json()["items"]
        if row["id"] == payment["journal_entry_id"]
    )
    assert settlement["status"] == "posted"
    bank_debits = [
        Decimal(line["debit"]) for line in settlement["lines"]
        if line["account_id"] == str(ledger_id)
    ]
    assert sum(bank_debits) == Decimal(payment["amount"])
    assert sum(Decimal(line["debit"]) for line in settlement["lines"]) == Decimal(payment["amount"])
    assert sum(Decimal(line["credit"]) for line in settlement["lines"]) == Decimal(payment["amount"])

"""PostgreSQL integration test for concurrent POS checkout retries.

Run after migrations and demo seeding with DATABASE_URL pointing at PostgreSQL.
The test intentionally creates one disposable checkout in the CI database.
"""
import asyncio
from decimal import Decimal
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

import app.db.registry  # noqa: F401
from app.core.security import create_access_token
from app.db.session import AsyncSessionLocal
from app.main import create_app
from app.modules.finance.models import Invoice, JournalEntry, Payment
from app.modules.identity.models import User
from app.modules.inventory.models import StockMove
from app.modules.pos.models import PosCheckoutRequest, PosSale
from app.modules.sales.models import SalesOrder


async def main() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    # Build a short-lived test token directly from the seeded CI principal.
    # The login endpoint has its own rate-limit regression tests; this integration
    # test targets checkout concurrency and must not depend on shared login counters.
    async with AsyncSessionLocal() as db:
        admin = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        if admin is None or not admin.is_active or admin.tenant_id is None:
            raise AssertionError("Seeded admin principal is missing or inactive")
        access_token = create_access_token(
            admin.id, tenant_id=admin.tenant_id, token_version=admin.token_version
        )

    async with AsyncClient(transport=transport, base_url="http://hertex.test") as client:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Idempotency-Key": f"pos-pg-concurrency-{uuid4().hex}",
        }
        stock_response = await client.get("/api/v1/inventory/stock-levels", headers=headers)
        if stock_response.status_code != 200:
            raise AssertionError(f"Stock lookup failed: {stock_response.status_code} {stock_response.text}")
        stocked = [
            row for row in stock_response.json()
            if Decimal(str(row["on_hand"])) >= Decimal("1")
        ]
        if not stocked:
            raise AssertionError("PostgreSQL checkout test requires at least one SKU with 1+ on-hand")
        product_id = stocked[0]["product_id"]
        payload = {
            "session_id": None,
            "payment_method": "cash",
            "notes": "PostgreSQL duplicate checkout integration test",
            "lines": [{"product_id": product_id, "quantity": 1}],
        }
        first, second = await asyncio.gather(
            client.post("/api/v1/pos/checkout", headers=headers, json=payload),
            client.post("/api/v1/pos/checkout", headers=headers, json=payload),
        )
        if first.status_code != 201 or second.status_code != 201:
            raise AssertionError(
                f"Expected two successful idempotent responses; got "
                f"{first.status_code}: {first.text}; {second.status_code}: {second.text}"
            )
        if first.json()["id"] != second.json()["id"]:
            raise AssertionError("Concurrent duplicate requests returned different POS sale IDs")
        sale_id = first.json()["id"]
        sale_number = first.json()["sale_number"]
        order_id = first.json()["sales_order_id"]

    async with AsyncSessionLocal() as db:
        sale = await db.scalar(select(PosSale).where(PosSale.id == sale_id))
        if sale is None:
            raise AssertionError("POS sale was not persisted")
        request_count = await db.scalar(
            select(func.count()).select_from(PosCheckoutRequest).where(
                PosCheckoutRequest.idempotency_key == headers["Idempotency-Key"]
            )
        )
        sale_count = await db.scalar(
            select(func.count()).select_from(PosSale).where(PosSale.id == sale_id)
        )
        order_count = await db.scalar(
            select(func.count()).select_from(SalesOrder).where(SalesOrder.id == order_id)
        )
        invoice = await db.scalar(
            select(Invoice).where(Invoice.source_order_id == order_id)
        )
        if invoice is None:
            raise AssertionError("Expected exactly one invoice for the POS order")
        payment_count = await db.scalar(
            select(func.count()).select_from(Payment).where(Payment.invoice_id == invoice.id)
        )
        stock_move_count = await db.scalar(
            select(func.count()).select_from(StockMove).where(
                StockMove.reference == sale_number,
                StockMove.movement_type == "sale",
            )
        )
        invoice_journal_count = await db.scalar(
            select(func.count()).select_from(JournalEntry).where(
                JournalEntry.source_document_id == invoice.id
            )
        )
        if request_count != 1 or sale_count != 1 or order_count != 1:
            raise AssertionError(
                f"Duplicate persistence detected: requests={request_count}, "
                f"sales={sale_count}, orders={order_count}"
            )
        if payment_count != 1 or stock_move_count != 1:
            raise AssertionError(
                f"Duplicate downstream effects: payments={payment_count}, "
                f"sale_stock_moves={stock_move_count}"
            )
        if invoice_journal_count != 1:
            raise AssertionError(
                f"Expected one invoice journal entry, got {invoice_journal_count}"
            )
        payment = await db.scalar(select(Payment).where(Payment.invoice_id == invoice.id))
        if payment is None or payment.journal_entry_id is None:
            raise AssertionError("POS payment did not link to its settlement journal entry")
        print(
            "PASS: concurrent POS retries returned one sale; "
            f"request={request_count}, sale={sale_count}, order={order_count}, "
            f"invoice=1, payment={payment_count}, stock_moves={stock_move_count}, "
            f"invoice_journals={invoice_journal_count}, payment_journal=linked"
        )


if __name__ == "__main__":
    asyncio.run(main())

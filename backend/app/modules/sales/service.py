"""Sales-owned helpers invoked by CRM handoff events.

CRM publishes ``deal.won``; a subscriber calls these helpers so that only the
Sales module ever writes ``customers`` and ``sales_orders`` tables (invariant I1).
"""

import hashlib
from datetime import date
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.sales.models import Customer, SalesOrder, SalesOrderLine
from app.modules.settings.numbering import commit as commit_number
from app.modules.settings.numbering import document_number


def _digits(value: Optional[str]) -> str:
    return "".join(char for char in (value or "") if char.isdigit())


async def find_or_create_customer(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: Optional[UUID] = None,
    name: str,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    gstin: Optional[str] = None,
    billing_address: Optional[str] = None,
    notes: Optional[str] = None,
) -> tuple[Customer, bool]:
    """Return an existing matching customer or create one. Duplicate-safe."""
    existing: Optional[Customer] = None
    if gstin:
        existing = await db.scalar(
            select(Customer).where(
                Customer.tenant_id == tenant_id,
                Customer.gstin == gstin,
                Customer.is_active.is_(True),
            )
        )
    if existing is None and email:
        existing = await db.scalar(
            select(Customer).where(
                Customer.tenant_id == tenant_id,
                Customer.email.is_not(None),
                Customer.is_active.is_(True),
            ).where(Customer.email.ilike(email.strip()))
        )
    if existing is None and phone:
        target = _digits(phone)
        if target:
            rows = (
                await db.scalars(
                    select(Customer).where(
                        Customer.tenant_id == tenant_id,
                        Customer.phone.is_not(None),
                        Customer.is_active.is_(True),
                    )
                )
            ).all()
            existing = next((row for row in rows if _digits(row.phone) == target), None)
    if existing is None and name:
        existing = await db.scalar(
            select(Customer).where(
                Customer.tenant_id == tenant_id,
                Customer.is_active.is_(True),
                Customer.name.ilike(name.strip()),
            )
        )
    if existing is not None:
        if not existing.email and email:
            existing.email = email
        if not existing.phone and phone:
            existing.phone = phone
        if not existing.gstin and gstin:
            existing.gstin = gstin
        await db.flush()
        return existing, False

    digest = hashlib.sha256(f"{name}|{email}|{phone}|{gstin}".encode()).hexdigest()[:8].upper()
    code = f"CRM-{tenant_id.hex[:4].upper()}-{digest}"
    suffix = 1
    while await db.scalar(
        select(Customer.id).where(Customer.tenant_id == tenant_id, Customer.code == code)
    ) is not None:
        suffix += 1
        code = f"CRM-{tenant_id.hex[:4].upper()}-{digest}-{suffix}"
    customer = Customer(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        code=code,
        name=name,
        email=email,
        phone=phone,
        gstin=gstin,
        billing_address=billing_address,
        notes=notes,
    )
    db.add(customer)
    await db.flush()
    return customer, True


async def create_draft_order_from_handoff(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: Optional[UUID] = None,
    customer_id: UUID,
    lines: list[dict[str, Any]],
    notes: Optional[str] = None,
    deal_name: Optional[str] = None,
) -> SalesOrder:
    """Create a draft sales order for a handed-off deal (optional lines)."""
    order_date = date.today()
    subtotal = Decimal("0")
    discount_total = Decimal("0")
    tax_total = Decimal("0")
    computed: list[dict[str, Any]] = []
    for raw in lines:
        quantity = Decimal(str(raw.get("quantity", 0)))
        unit_price = Decimal(str(raw.get("unit_price", 0)))
        discount = Decimal(str(raw.get("discount", 0)))
        tax_rate = Decimal(str(raw.get("tax_rate", 0)))
        base = (quantity * unit_price).quantize(Decimal("0.01"))
        taxable = base - discount
        if taxable < 0:
            taxable = Decimal("0")
        tax = (taxable * tax_rate / Decimal("100")).quantize(Decimal("0.01"))
        subtotal += base
        discount_total += discount
        tax_total += tax
        computed.append(
            {
                "raw": raw,
                "quantity": quantity,
                "unit_price": unit_price,
                "discount": discount,
                "tax_rate": tax_rate,
                "line_total": taxable + tax,
            }
        )

    order_number = await document_number(
        db,
        key="sales_order",
        prefix="SO",
        tenant_id=tenant_id,
        on_date=order_date,
        document_type="SalesOrder",
    )
    order = SalesOrder(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        order_number=str(order_number),
        customer_id=customer_id,
        order_date=order_date,
        channel="crm",
        status="draft",
        notes=notes or (f"CRM deal handoff: {deal_name}" if deal_name else "CRM deal handoff"),
        subtotal=subtotal,
        discount=discount_total,
        tax=tax_total,
        total=subtotal - discount_total + tax_total,
    )
    db.add(order)
    await db.flush()
    await commit_number(
        db,
        order_number,
        document_type="SalesOrder",
        document_id=order.id,
        tenant_id=tenant_id,
    )
    for item in computed:
        raw = item["raw"]
        product_id = raw.get("product_id")
        if not product_id:
            continue
        db.add(
            SalesOrderLine(
                tenant_id=tenant_id,
                created_by_id=actor_id,
                order_id=order.id,
                product_id=UUID(str(product_id)),
                description=raw.get("description"),
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                discount=item["discount"],
                tax_rate=item["tax_rate"],
                tax_code_id=UUID(str(raw["tax_code_id"])) if raw.get("tax_code_id") else None,
                cgst_amount=Decimal("0"),
                sgst_amount=Decimal("0"),
                igst_amount=Decimal("0"),
                line_total=item["line_total"],
            )
        )
    await db.flush()
    return order

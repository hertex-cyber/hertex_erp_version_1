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


def normalize_customer_email(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def normalize_customer_phone(value: Optional[str]) -> str:
    return _digits(value)


def normalize_customer_gstin(value: Optional[str]) -> str:
    return "".join(char for char in (value or "").upper() if char.isalnum())


def normalize_customer_name(value: Optional[str]) -> str:
    return " ".join((value or "").strip().lower().split())


def canonical_customer_match(
    customer: Customer,
    *,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    gstin: Optional[str] = None,
    name: Optional[str] = None,
) -> Optional[str]:
    norm_gstin = normalize_customer_gstin(gstin)
    if norm_gstin and norm_gstin == normalize_customer_gstin(customer.gstin):
        return "gstin"
    norm_email = normalize_customer_email(email)
    if norm_email and norm_email == normalize_customer_email(customer.email):
        return "email"
    norm_phone = normalize_customer_phone(phone)
    if norm_phone and norm_phone == normalize_customer_phone(customer.phone):
        return "phone"
    norm_name = normalize_customer_name(name)
    if norm_name and norm_name == normalize_customer_name(customer.name):
        return "name"
    return None


async def find_customer_by_identity(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    gstin: Optional[str] = None,
    name: Optional[str] = None,
    exclude_id: Optional[UUID] = None,
) -> Optional[Customer]:
    """Canonical identity lookup: GSTIN, then email, phone, then normalized name."""
    stmt = select(Customer).where(
        Customer.tenant_id == tenant_id,
        Customer.is_active.is_(True),
    )
    if exclude_id is not None:
        stmt = stmt.where(Customer.id != exclude_id)
    rows = list((await db.scalars(stmt.order_by(Customer.created_at.asc()))).all())
    checks = (
        ("gstin", normalize_customer_gstin(gstin)),
        ("email", normalize_customer_email(email)),
        ("phone", normalize_customer_phone(phone)),
        ("name", normalize_customer_name(name)),
    )
    for field, target in checks:
        if not target:
            continue
        for row in rows:
            if field == "gstin" and normalize_customer_gstin(row.gstin) == target:
                return row
            if field == "email" and normalize_customer_email(row.email) == target:
                return row
            if field == "phone" and normalize_customer_phone(row.phone) == target:
                return row
            if field == "name" and normalize_customer_name(row.name) == target:
                return row
    return None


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
    normalized_email = normalize_customer_email(email) or None
    normalized_gstin = normalize_customer_gstin(gstin) or None
    existing = await find_customer_by_identity(
        db,
        tenant_id,
        email=normalized_email,
        phone=phone,
        gstin=normalized_gstin,
        name=name,
    )
    if existing is not None:
        if not existing.email and normalized_email:
            existing.email = normalized_email
        if not existing.phone and phone:
            existing.phone = phone.strip()
        if not existing.gstin and normalized_gstin:
            existing.gstin = normalized_gstin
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
        name=name.strip(),
        email=normalized_email,
        phone=phone.strip() if phone else None,
        gstin=normalized_gstin,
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

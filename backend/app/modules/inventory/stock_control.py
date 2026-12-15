"""Shared stock availability enforcement for stock-consuming workflows.

The product row is the serialization point: every stock-consuming transaction
locks products in deterministic order before reading the append-only movement
ledger. This prevents concurrent Sales/POS checkouts from overselling the same
SKU while keeping the movement ledger as the source of truth.
"""
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.identity.models import User
from app.modules.inventory.models import Product, StockMove
from app.modules.settings.service import settings_service


async def lock_products_and_validate_stock(
    db: AsyncSession,
    user: User,
    requested_lines: list[tuple[UUID, Decimal]],
) -> dict[UUID, Product]:
    """Lock tenant products and ensure their posted stock covers requested qty.

    Quantities are aggregated by product so duplicate lines cannot bypass the
    check. Availability is tenant-wide because the current ledger/reporting
    contract does not yet enforce warehouse-level reservations.
    """
    if user.tenant_id is None:
        raise ValidationError("A tenant is required for stock-consuming transactions")

    required: dict[UUID, Decimal] = defaultdict(lambda: Decimal("0"))
    for product_id, raw_quantity in requested_lines:
        quantity = Decimal(raw_quantity)
        if quantity <= 0:
            raise ValidationError("Stock issue quantities must be greater than zero")
        required[product_id] += quantity

    if not required:
        return {}

    product_ids = sorted(required, key=str)
    products = list(
        (
            await db.scalars(
                select(Product)
                .where(
                    Product.tenant_id == user.tenant_id,
                    Product.id.in_(product_ids),
                    Product.is_active.is_(True),
                )
                .order_by(Product.id)
                .with_for_update()
            )
        ).all()
    )
    product_by_id = {product.id: product for product in products}
    missing = set(product_ids) - set(product_by_id)
    if missing:
        raise NotFoundError("One or more active products were not found in this tenant")

    allow_negative = await settings_service.get(
        db,
        tenant_id=user.tenant_id,
        key="inventory.negative_stock_allowed",
        default=False,
    )
    if allow_negative:
        return product_by_id

    on_hand_rows = (
        await db.execute(
            select(
                StockMove.product_id,
                func.coalesce(func.sum(StockMove.quantity), 0).label("on_hand"),
            )
            .where(
                StockMove.tenant_id == user.tenant_id,
                StockMove.product_id.in_(product_ids),
                StockMove.status == "posted",
            )
            .group_by(StockMove.product_id)
        )
    ).all()
    on_hand = {row.product_id: Decimal(row.on_hand or 0) for row in on_hand_rows}

    for product_id, requested in required.items():
        available = on_hand.get(product_id, Decimal("0"))
        if available < requested:
            product = product_by_id[product_id]
            raise ConflictError(
                f"Insufficient stock for {product.sku} ({product.name}): "
                f"available {available}, requested {requested}"
            )

    return product_by_id

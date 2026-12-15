"""PostgreSQL integration check: concurrent stock issues must not oversell."""

import asyncio
from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.core.exceptions import ConflictError
from app.db.session import AsyncSessionLocal
from app.modules.identity.models import User
from app.modules.inventory.models import Product, StockMove
from app.modules.inventory.stock_control import lock_products_and_validate_stock


async def main() -> None:
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == "admin@hertex.dev"))
        if user is None or user.tenant_id is None:
            raise RuntimeError("Seeded tenant admin is required for stock concurrency test")
        product = Product(
            tenant_id=user.tenant_id, created_by_id=user.id,
            sku=f"PG-CONCURRENCY-{uuid4().hex[:12]}", name="Concurrency test stock",
            sale_price=Decimal("1.00"), purchase_price=Decimal("1.00"),
            tax_rate=Decimal("0"),
        )
        db.add(product)
        await db.flush()
        product_id = product.id
        db.add(StockMove(
            tenant_id=user.tenant_id, created_by_id=user.id, product_id=product_id,
            movement_type="receipt", status="posted", movement_date=date.today(),
            quantity=Decimal("1.000"), unit_cost=Decimal("1.00"),
            reason="PostgreSQL concurrency test seed",
        ))
        await db.commit()

    async def attempt_issue() -> str:
        async with AsyncSessionLocal() as db:
            try:
                await lock_products_and_validate_stock(
                    db, user, [(product_id, Decimal("1.000"))]
                )
                db.add(StockMove(
                    tenant_id=user.tenant_id, created_by_id=user.id, product_id=product_id,
                    movement_type="sale", status="posted", movement_date=date.today(),
                    quantity=Decimal("-1.000"), unit_cost=Decimal("1.00"),
                    reason="PostgreSQL concurrency test issue",
                ))
                await db.commit()
                return "issued"
            except ConflictError:
                await db.rollback()
                return "rejected"

    try:
        outcomes = await asyncio.gather(attempt_issue(), attempt_issue())
        if sorted(outcomes) != ["issued", "rejected"]:
            raise AssertionError(f"Expected one issue and one rejection, got {outcomes}")
        async with AsyncSessionLocal() as db:
            balance = await db.scalar(
                select(StockMove.quantity).where(StockMove.product_id == product_id)
            )
            from sqlalchemy import func
            total = await db.scalar(
                select(func.coalesce(func.sum(StockMove.quantity), 0)).where(
                    StockMove.product_id == product_id, StockMove.status == "posted"
                )
            )
            if Decimal(total or 0) != Decimal("0.000"):
                raise AssertionError(f"Expected zero on-hand after one successful issue, got {total}")
            print(f"PASS: concurrent issue outcomes={outcomes}; final on-hand={total}")
    finally:
        async with AsyncSessionLocal() as db:
            moves = list((await db.scalars(select(StockMove).where(StockMove.product_id == product_id))).all())
            for move in moves:
                await db.delete(move)
            product_row = await db.get(Product, product_id)
            if product_row is not None:
                await db.delete(product_row)
            await db.commit()


if __name__ == "__main__":
    asyncio.run(main())

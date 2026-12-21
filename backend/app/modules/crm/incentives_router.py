"""Commission plans, disputes, payouts, statements and reconciliation endpoints."""

from datetime import date
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.crm import incentives as service
from app.modules.crm.incentives_schemas import (
    CommissionAdjustmentCreate,
    CommissionDisputeCreate,
    CommissionDisputeRead,
    CommissionDisputeResolve,
    CommissionPlanCreate,
    CommissionPlanRead,
    CommissionPlanUpdate,
    CommissionPlanVersionCreate,
    CommissionPlanVersionRead,
    CommissionPlanVersionUpdate,
    CommissionRefundCreate,
    CommissionRefundRead,
    PayoutBatchCreate,
    PayoutBatchPost,
    PayoutBatchRead,
)
from app.modules.crm.schemas import CommissionRead
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Commissions"])


@router.get("/commission-plans", response_model=list[CommissionPlanRead])
async def list_commission_plans_endpoint(
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_plans(db, user)


@router.post("/commission-plans", response_model=CommissionPlanRead, status_code=201)
async def create_commission_plan_endpoint(
    payload: CommissionPlanCreate,
    user: User = Depends(require_permissions("crm.commission.plan")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_plan(db, user, payload)


@router.get("/commission-plans/{plan_id}", response_model=CommissionPlanRead)
async def get_commission_plan_endpoint(
    plan_id: UUID,
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_plan_details(db, user, plan_id)


@router.patch("/commission-plans/{plan_id}", response_model=CommissionPlanRead)
async def update_commission_plan_endpoint(
    plan_id: UUID,
    payload: CommissionPlanUpdate,
    user: User = Depends(require_permissions("crm.commission.plan")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_plan(db, user, plan_id, payload)


@router.post(
    "/commission-plans/{plan_id}/versions",
    response_model=CommissionPlanVersionRead,
    status_code=201,
)
async def create_commission_plan_version_endpoint(
    plan_id: UUID,
    payload: CommissionPlanVersionCreate,
    user: User = Depends(require_permissions("crm.commission.plan")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_plan_version(db, user, plan_id, payload)


@router.patch(
    "/commission-plan-versions/{version_id}", response_model=CommissionPlanVersionRead
)
async def update_commission_plan_version_endpoint(
    version_id: UUID,
    payload: CommissionPlanVersionUpdate,
    user: User = Depends(require_permissions("crm.commission.plan")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_plan_version(db, user, version_id, payload)


@router.post(
    "/commission-plan-versions/{version_id}/activate",
    response_model=CommissionPlanVersionRead,
)
async def activate_commission_plan_version_endpoint(
    version_id: UUID,
    user: User = Depends(require_permissions("crm.commission.plan")),
    db: AsyncSession = Depends(get_db),
):
    return await service.activate_plan_version(db, user, version_id)


@router.post(
    "/commission-adjustments", response_model=CommissionRead, status_code=201
)
async def create_commission_adjustment_endpoint(
    payload: CommissionAdjustmentCreate,
    user: User = Depends(require_permissions("crm.commission.adjust")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_manual_adjustment(db, user, payload)


@router.post(
    "/commission-refunds", response_model=CommissionRefundRead, status_code=201
)
async def create_commission_refund_endpoint(
    payload: CommissionRefundCreate,
    user: User = Depends(require_permissions("crm.commission.adjust")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_refund_clawback(db, user, payload)


@router.get("/commission-disputes", response_model=list[CommissionDisputeRead])
async def list_commission_disputes_endpoint(
    commission_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None),
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_disputes(
        db, user, commission_id=commission_id, status=status
    )


@router.post(
    "/commissions/{commission_id}/disputes",
    response_model=CommissionDisputeRead,
    status_code=201,
)
async def create_commission_dispute_endpoint(
    commission_id: UUID,
    payload: CommissionDisputeCreate,
    user: User = Depends(require_permissions("crm.commission.dispute")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_dispute(db, user, commission_id, payload)


@router.post(
    "/commission-disputes/{dispute_id}/resolve",
    response_model=CommissionDisputeRead,
)
async def resolve_commission_dispute_endpoint(
    dispute_id: UUID,
    payload: CommissionDisputeResolve,
    user: User = Depends(require_permissions("crm.commission.resolve")),
    db: AsyncSession = Depends(get_db),
):
    return await service.resolve_dispute(db, user, dispute_id, payload)


@router.get("/commission-payout-batches", response_model=list[PayoutBatchRead])
async def list_commission_payout_batches_endpoint(
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_payout_batches(db, user, status=status, limit=limit)


@router.post(
    "/commission-payout-batches", response_model=PayoutBatchRead, status_code=201
)
async def create_commission_payout_batch_endpoint(
    payload: PayoutBatchCreate,
    user: User = Depends(require_permissions("crm.commission.payout")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_payout_batch(db, user, payload)


@router.get(
    "/commission-payout-batches/{batch_id}", response_model=PayoutBatchRead
)
async def get_commission_payout_batch_endpoint(
    batch_id: UUID,
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_payout_batch(db, user, batch_id)


@router.post(
    "/commission-payout-batches/{batch_id}/approve", response_model=PayoutBatchRead
)
async def approve_commission_payout_batch_endpoint(
    batch_id: UUID,
    user: User = Depends(require_permissions("crm.commission.approve")),
    db: AsyncSession = Depends(get_db),
):
    return await service.approve_payout_batch(db, user, batch_id)


@router.post(
    "/commission-payout-batches/{batch_id}/post", response_model=PayoutBatchRead
)
async def post_commission_payout_batch_endpoint(
    batch_id: UUID,
    payload: PayoutBatchPost,
    user: User = Depends(require_permissions("crm.commission.payout")),
    db: AsyncSession = Depends(get_db),
):
    return await service.post_payout_batch(db, user, batch_id, payload)


@router.get("/commission-statements/{owner_id}")
async def commission_statement_endpoint(
    owner_id: UUID,
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    currency: Optional[str] = Query(None),
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await service.commission_statement(
        db,
        user,
        owner_id,
        period_start=period_start,
        period_end=period_end,
        currency=currency,
    )


@router.get("/commission-reconciliation")
async def commission_reconciliation_endpoint(
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    currency: Optional[str] = Query(None),
    user: User = Depends(require_permissions("crm.commission.read")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await service.commission_reconciliation(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        currency=currency,
    )


@router.get("/commission-audit-export")
async def commission_audit_export_endpoint(
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    currency: Optional[str] = Query(None),
    user: User = Depends(require_permissions("crm.commission.export")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await service.commission_audit_export(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        currency=currency,
    )

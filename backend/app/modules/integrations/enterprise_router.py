from typing import Any

from fastapi import APIRouter, Body, Depends, Header, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.identity.models import User
from app.modules.integrations.enterprise_schemas import (
    EnterpriseSyncRequest,
    IntegrationExternalRecordRead,
    IntegrationSyncRunRead,
    ReconciliationRead,
)
from app.modules.integrations.enterprise_service import enterprise_integrations_service
from app.modules.integrations.external_credentials import (
    PROVIDER_SAP_S4HANA,
    PROVIDER_ZOHO_BOOKS,
    PROVIDER_ZOHO_INVENTORY,
)

router = APIRouter(prefix="/integrations/enterprise")
webhook_router = APIRouter(prefix="/integrations")

read_enterprise = require_permissions(
    "integrations.channel.manage", "settings.setting.read"
)
write_enterprise = require_permissions(
    "integrations.enterprise.sync",
    "integrations.channel.manage",
    "system.settings.manage",
)


@router.post(
    "/sync",
    response_model=IntegrationSyncRunRead,
    tags=["Integrations · Enterprise"],
)
async def run_enterprise_sync(
    payload: EnterpriseSyncRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(write_enterprise),
    db: AsyncSession = Depends(get_db),
):
    return await enterprise_integrations_service.run_sync(
        db,
        user,
        payload=payload,
        idempotency_header=idempotency_key,
        request=request,
    )


@router.get(
    "/sync-runs",
    response_model=list[IntegrationSyncRunRead],
    tags=["Integrations · Enterprise"],
)
async def list_enterprise_sync_runs(
    provider: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(read_enterprise),
    db: AsyncSession = Depends(get_db),
):
    return await enterprise_integrations_service.list_runs(
        db, user.tenant_id, provider=provider, limit=limit
    )


@router.get(
    "/records",
    response_model=list[IntegrationExternalRecordRead],
    tags=["Integrations · Enterprise"],
)
async def list_enterprise_records(
    provider: str | None = Query(default=None),
    external_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(read_enterprise),
    db: AsyncSession = Depends(get_db),
):
    return await enterprise_integrations_service.list_records(
        db,
        user.tenant_id,
        provider=provider,
        external_type=external_type,
        status=status,
        limit=limit,
    )


@router.get(
    "/reconciliation",
    response_model=ReconciliationRead,
    tags=["Integrations · Enterprise"],
)
async def enterprise_reconciliation(
    user: User = Depends(read_enterprise),
    db: AsyncSession = Depends(get_db),
):
    items, total = await enterprise_integrations_service.reconciliation(db, user.tenant_id)
    return {"items": items, "total_records": total}


@webhook_router.post(
    "/zoho/webhook",
    tags=["Integrations · Webhooks"],
)
async def zoho_webhook(
    request: Request,
    payload: dict[str, Any] = Body(...),
    db: AsyncSession = Depends(get_db),
):
    raw = await request.body()
    return await enterprise_integrations_service.ingest_webhook(
        db,
        provider=PROVIDER_ZOHO_BOOKS,
        raw=raw,
        headers=request.headers,
        payload=payload,
        request=request,
    )


@webhook_router.post(
    "/zoho/inventory/webhook",
    tags=["Integrations · Webhooks"],
)
async def zoho_inventory_webhook(
    request: Request,
    payload: dict[str, Any] = Body(...),
    db: AsyncSession = Depends(get_db),
):
    raw = await request.body()
    return await enterprise_integrations_service.ingest_webhook(
        db,
        provider=PROVIDER_ZOHO_INVENTORY,
        raw=raw,
        headers=request.headers,
        payload=payload,
        request=request,
    )


@webhook_router.post(
    "/sap/webhook",
    tags=["Integrations · Webhooks"],
)
async def sap_webhook(
    request: Request,
    payload: dict[str, Any] = Body(...),
    db: AsyncSession = Depends(get_db),
):
    raw = await request.body()
    return await enterprise_integrations_service.ingest_webhook(
        db,
        provider=PROVIDER_SAP_S4HANA,
        raw=raw,
        headers=request.headers,
        payload=payload,
        request=request,
    )

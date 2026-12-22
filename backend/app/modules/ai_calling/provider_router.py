from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import provider_service as service
from app.modules.ai_calling.call_schemas import (
    ProviderCatalogItem,
    ProviderConnectionRead,
    ProviderConnectionUpsert,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Providers"])


@router.get("/providers", response_model=list[ProviderCatalogItem])
async def list_providers_endpoint(
    user: User = Depends(
        require_ai_calling_permission("ai_calling.providerconnection.read")
    ),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_provider_catalog(db, user)


@router.put("/providers/{provider}/connection", response_model=ProviderConnectionRead)
async def upsert_provider_connection_endpoint(
    provider: str,
    payload: ProviderConnectionUpsert,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.provider.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.upsert_connection(db, user, provider, payload, request=request)


@router.post("/providers/{provider}/validate", response_model=ProviderConnectionRead)
async def validate_provider_connection_endpoint(
    provider: str,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.provider.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.validate_connection(db, user, provider, request=request)

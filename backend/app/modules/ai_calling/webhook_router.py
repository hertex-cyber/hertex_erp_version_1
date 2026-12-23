from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import call_service as service
from app.modules.ai_calling.call_schemas import WebhookResultRead

router = APIRouter(tags=["AI Calling · Webhooks"])


@router.post("/webhooks/{provider}", response_model=WebhookResultRead)
async def provider_webhook_endpoint(
    provider: str,
    request: Request,
    connection_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
):
    body = await request.body()
    form = None
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("application/x-www-form-urlencoded"):
        parsed = await request.form()
        form = {str(key): str(value) for key, value in parsed.multi_items()}
    return await service.process_provider_webhook(
        db,
        provider=provider,
        connection_id=connection_id,
        body=body,
        headers=dict(request.headers),
        url=str(request.url),
        form=form,
    )

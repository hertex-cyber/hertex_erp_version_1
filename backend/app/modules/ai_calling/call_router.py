from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import call_service as service
from app.modules.ai_calling.call_schemas import (
    CallCancelRequest,
    CallCreateRequest,
    CallJobRead,
    CallRead,
    CallStateEventRead,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Calls"])


@router.get("/calls", response_model=list[CallRead])
async def list_calls_endpoint(
    status: str | None = Query(None),
    agent_id: UUID | None = Query(None),
    provider: str | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.call.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_calls(
        db, user, status=status, agent_id=agent_id, provider=provider, limit=limit
    )


@router.post("/calls", response_model=CallRead, status_code=201)
async def create_call_endpoint(
    payload: CallCreateRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.call.dispatch")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_call(db, user, payload, request=request)


@router.get("/calls/{call_id}", response_model=CallRead)
async def get_call_endpoint(
    call_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.call.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_call(db, user, call_id)


@router.get("/calls/{call_id}/job", response_model=CallJobRead)
async def get_call_job_endpoint(
    call_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.calljob.read")),
    db: AsyncSession = Depends(get_db),
):
    job = await service.get_call_job(db, user, call_id)
    if job is None:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Call job not found")
    return job


@router.get("/calls/{call_id}/events", response_model=list[CallStateEventRead])
async def list_call_events_endpoint(
    call_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.call.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_call_events(db, user, call_id)


@router.post("/calls/{call_id}/cancel", response_model=CallRead)
async def cancel_call_endpoint(
    call_id: UUID,
    payload: CallCancelRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.call.cancel")),
    db: AsyncSession = Depends(get_db),
):
    return await service.cancel_call(
        db, user, call_id, payload.reason, request=request
    )


@router.post("/calls/{call_id}/retry", response_model=CallRead, status_code=201)
async def retry_call_endpoint(
    call_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.call.dispatch")),
    db: AsyncSession = Depends(get_db),
):
    return await service.retry_call(db, user, call_id, request=request)

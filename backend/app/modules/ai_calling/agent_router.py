from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import agent_service as service
from app.modules.ai_calling.agent_schemas import (
    AgentCreate,
    AgentPublishRequest,
    AgentRead,
    AgentRollbackRequest,
    AgentTestCallRead,
    AgentTestCallRequest,
    AgentUpdate,
    AgentVersionCreate,
    AgentVersionRead,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Agents"])


@router.get("/agents", response_model=list[AgentRead])
async def list_agents_endpoint(
    q: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_agents(db, user, q=q, status=status, limit=limit)


@router.post("/agents", response_model=AgentRead, status_code=201)
async def create_agent_endpoint(
    payload: AgentCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_agent(db, user, payload, request=request)


@router.get("/agents/{agent_id}", response_model=AgentRead)
async def get_agent_endpoint(
    agent_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_agent(db, user, agent_id)


@router.patch("/agents/{agent_id}", response_model=AgentRead)
async def update_agent_endpoint(
    agent_id: UUID,
    payload: AgentUpdate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_agent(db, user, agent_id, payload, request=request)


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent_endpoint(
    agent_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.delete")),
    db: AsyncSession = Depends(get_db),
):
    await service.delete_agent(db, user, agent_id, request=request)
    return None


@router.get("/agents/{agent_id}/versions", response_model=list[AgentVersionRead])
async def list_agent_versions_endpoint(
    agent_id: UUID,
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_versions(db, user, agent_id, limit=limit)


@router.get(
    "/agents/{agent_id}/versions/{version_number}", response_model=AgentVersionRead
)
async def get_agent_version_endpoint(
    agent_id: UUID,
    version_number: int,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_version(db, user, agent_id, version_number)


@router.post(
    "/agents/{agent_id}/versions", response_model=AgentVersionRead, status_code=201
)
async def create_agent_version_endpoint(
    agent_id: UUID,
    payload: AgentVersionCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_version(db, user, agent_id, payload, request=request)


@router.post("/agents/{agent_id}/publish", response_model=AgentRead)
async def publish_agent_endpoint(
    agent_id: UUID,
    payload: AgentPublishRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.publish")),
    db: AsyncSession = Depends(get_db),
):
    return await service.publish_agent(db, user, agent_id, payload, request=request)


@router.post("/agents/{agent_id}/rollback", response_model=AgentRead)
async def rollback_agent_endpoint(
    agent_id: UUID,
    payload: AgentRollbackRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.agent.rollback")),
    db: AsyncSession = Depends(get_db),
):
    return await service.rollback_agent(db, user, agent_id, payload, request=request)


@router.post("/agents/{agent_id}/test-call", response_model=AgentTestCallRead)
async def test_call_agent_endpoint(
    agent_id: UUID,
    payload: AgentTestCallRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.call.dispatch")),
    db: AsyncSession = Depends(get_db),
):
    return await service.prepare_test_call(db, user, agent_id, payload, request=request)

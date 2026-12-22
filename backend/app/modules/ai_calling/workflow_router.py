from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import workflow_service as service
from app.modules.ai_calling.campaign_schemas import (
    WorkflowCreate,
    WorkflowPublishRequest,
    WorkflowRead,
    WorkflowUpdate,
    WorkflowVersionCreate,
    WorkflowVersionRead,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Workflows"])


@router.get("/workflows", response_model=list[WorkflowRead])
async def list_workflows_endpoint(
    q: str | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_workflows(db, user, q=q, limit=limit)


@router.post("/workflows", response_model=WorkflowRead, status_code=201)
async def create_workflow_endpoint(
    payload: WorkflowCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_workflow(db, user, payload, request=request)


@router.get("/workflows/{workflow_id}", response_model=WorkflowRead)
async def get_workflow_endpoint(
    workflow_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_workflow(db, user, workflow_id)


@router.patch("/workflows/{workflow_id}", response_model=WorkflowRead)
async def update_workflow_endpoint(
    workflow_id: UUID,
    payload: WorkflowUpdate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_workflow(db, user, workflow_id, payload, request=request)


@router.delete("/workflows/{workflow_id}", status_code=204)
async def delete_workflow_endpoint(
    workflow_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.delete")),
    db: AsyncSession = Depends(get_db),
):
    await service.delete_workflow(db, user, workflow_id, request=request)
    return None


@router.get("/workflows/{workflow_id}/versions", response_model=list[WorkflowVersionRead])
async def list_workflow_versions_endpoint(
    workflow_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_versions(db, user, workflow_id)


@router.post(
    "/workflows/{workflow_id}/versions",
    response_model=WorkflowVersionRead,
    status_code=201,
)
async def create_workflow_version_endpoint(
    workflow_id: UUID,
    payload: WorkflowVersionCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_version(db, user, workflow_id, payload, request=request)


@router.post("/workflows/{workflow_id}/publish", response_model=WorkflowRead)
async def publish_workflow_endpoint(
    workflow_id: UUID,
    payload: WorkflowPublishRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.workflow.publish")),
    db: AsyncSession = Depends(get_db),
):
    return await service.publish_workflow(db, user, workflow_id, payload, request=request)

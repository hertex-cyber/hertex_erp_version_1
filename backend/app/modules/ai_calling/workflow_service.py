from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.ai_calling.campaign_schemas import (
    WorkflowCreate,
    WorkflowPublishRequest,
    WorkflowRead,
    WorkflowUpdate,
    WorkflowVersionCreate,
    WorkflowVersionRead,
)
from app.modules.ai_calling.models import CallingWorkflow, CallingWorkflowVersion
from app.modules.ai_calling.service import record_calling_audit
from app.modules.identity.models import User


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


async def _workflow_or_404(db: AsyncSession, tenant_id: UUID, workflow_id: UUID) -> CallingWorkflow:
    row = await db.scalar(
        select(CallingWorkflow).where(
            CallingWorkflow.id == workflow_id,
            CallingWorkflow.tenant_id == tenant_id,
            CallingWorkflow.is_active.is_(True),
        )
    )
    if row is None:
        raise NotFoundError("AI calling workflow not found")
    return row


async def _version_or_404(
    db: AsyncSession, tenant_id: UUID, workflow_id: UUID, version_number: int
) -> CallingWorkflowVersion:
    row = await db.scalar(
        select(CallingWorkflowVersion).where(
            CallingWorkflowVersion.tenant_id == tenant_id,
            CallingWorkflowVersion.workflow_id == workflow_id,
            CallingWorkflowVersion.version_number == version_number,
        )
    )
    if row is None:
        raise NotFoundError("AI calling workflow version not found")
    return row


async def _optional_version(
    db: AsyncSession, tenant_id: UUID, workflow_id: UUID, version_number: Optional[int]
) -> Optional[CallingWorkflowVersion]:
    if version_number is None:
        return None
    row = await db.scalar(
        select(CallingWorkflowVersion).where(
            CallingWorkflowVersion.tenant_id == tenant_id,
            CallingWorkflowVersion.workflow_id == workflow_id,
            CallingWorkflowVersion.version_number == version_number,
        )
    )
    return row


async def _read(db: AsyncSession, tenant_id: UUID, workflow: CallingWorkflow) -> WorkflowRead:
    draft = await _optional_version(db, tenant_id, workflow.id, workflow.draft_version_number)
    published = await _optional_version(
        db, tenant_id, workflow.id, workflow.published_version_number
    )
    return WorkflowRead(
        id=workflow.id,
        tenant_id=workflow.tenant_id,
        name=workflow.name,
        description=workflow.description,
        status=workflow.status,
        latest_version_number=workflow.latest_version_number,
        draft_version_number=workflow.draft_version_number,
        published_version_number=workflow.published_version_number,
        draft_version=WorkflowVersionRead.model_validate(draft) if draft else None,
        published_version=WorkflowVersionRead.model_validate(published) if published else None,
        created_at=workflow.created_at,
        updated_at=workflow.updated_at,
    )


async def list_workflows(
    db: AsyncSession, user: User, *, q: Optional[str] = None, limit: int = 200
) -> list[WorkflowRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingWorkflow).where(
        CallingWorkflow.tenant_id == tenant_id,
        CallingWorkflow.is_active.is_(True),
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(CallingWorkflow.name.ilike(pattern), CallingWorkflow.description.ilike(pattern))
        )
    rows = list((await db.scalars(stmt.order_by(CallingWorkflow.updated_at.desc()).limit(limit))).all())
    return [await _read(db, tenant_id, row) for row in rows]


async def get_workflow(db: AsyncSession, user: User, workflow_id: UUID) -> WorkflowRead:
    tenant_id = _tenant_id(user)
    return await _read(db, tenant_id, await _workflow_or_404(db, tenant_id, workflow_id))


async def create_workflow(
    db: AsyncSession, user: User, payload: WorkflowCreate, request: Optional[Request] = None
) -> WorkflowRead:
    tenant_id = _tenant_id(user)
    workflow = CallingWorkflow(
        tenant_id=tenant_id,
        created_by_id=user.id,
        name=payload.name,
        description=payload.description,
        status="draft",
        latest_version_number=1,
        draft_version_number=1,
    )
    db.add(workflow)
    await db.flush()
    version = CallingWorkflowVersion(
        tenant_id=tenant_id,
        workflow_id=workflow.id,
        version_number=1,
        status="draft",
        config=payload.config.model_dump(mode="json"),
        created_by_id=user.id,
    )
    db.add(version)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="workflow.created",
        entity_type="workflow",
        entity_id=workflow.id,
        payload={"name": workflow.name, "version_number": 1},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(workflow)
    return await _read(db, tenant_id, workflow)


async def update_workflow(
    db: AsyncSession,
    user: User,
    workflow_id: UUID,
    payload: WorkflowUpdate,
    request: Optional[Request] = None,
) -> WorkflowRead:
    tenant_id = _tenant_id(user)
    workflow = await _workflow_or_404(db, tenant_id, workflow_id)
    if payload.name is not None:
        workflow.name = payload.name
    if payload.description is not None:
        workflow.description = payload.description
    if payload.config is not None:
        if workflow.draft_version_number is not None:
            draft = await _version_or_404(db, tenant_id, workflow.id, workflow.draft_version_number)
            if draft.status != "draft":
                raise ConflictError("Published workflow versions are immutable")
            draft.config = payload.config.model_dump(mode="json")
        else:
            number = workflow.latest_version_number + 1
            db.add(
                CallingWorkflowVersion(
                    tenant_id=tenant_id,
                    workflow_id=workflow.id,
                    version_number=number,
                    status="draft",
                    config=payload.config.model_dump(mode="json"),
                    created_by_id=user.id,
                )
            )
            workflow.latest_version_number = number
            workflow.draft_version_number = number
            if workflow.status == "archived":
                workflow.status = "draft"
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="workflow.updated",
        entity_type="workflow",
        entity_id=workflow.id,
        payload={"config_changed": payload.config is not None},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(workflow)
    return await _read(db, tenant_id, workflow)


async def create_version(
    db: AsyncSession,
    user: User,
    workflow_id: UUID,
    payload: WorkflowVersionCreate,
    request: Optional[Request] = None,
) -> WorkflowVersionRead:
    tenant_id = _tenant_id(user)
    workflow = await _workflow_or_404(db, tenant_id, workflow_id)
    if workflow.draft_version_number is not None:
        draft = await _optional_version(db, tenant_id, workflow.id, workflow.draft_version_number)
        if draft is not None and draft.status == "draft":
            draft.status = "archived"
    number = workflow.latest_version_number + 1
    version = CallingWorkflowVersion(
        tenant_id=tenant_id,
        workflow_id=workflow.id,
        version_number=number,
        status="draft",
        config=payload.config.model_dump(mode="json"),
        notes=payload.notes,
        created_by_id=user.id,
    )
    db.add(version)
    workflow.latest_version_number = number
    workflow.draft_version_number = number
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="workflow.version.created",
        entity_type="workflow_version",
        entity_id=version.id,
        payload={"workflow_id": str(workflow.id), "version_number": number},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(version)
    return WorkflowVersionRead.model_validate(version)


async def list_versions(
    db: AsyncSession, user: User, workflow_id: UUID
) -> list[WorkflowVersionRead]:
    tenant_id = _tenant_id(user)
    workflow = await _workflow_or_404(db, tenant_id, workflow_id)
    rows = list(
        (
            await db.scalars(
                select(CallingWorkflowVersion)
                .where(
                    CallingWorkflowVersion.tenant_id == tenant_id,
                    CallingWorkflowVersion.workflow_id == workflow.id,
                )
                .order_by(CallingWorkflowVersion.version_number.desc())
            )
        ).all()
    )
    return [WorkflowVersionRead.model_validate(row) for row in rows]


async def publish_workflow(
    db: AsyncSession,
    user: User,
    workflow_id: UUID,
    payload: WorkflowPublishRequest,
    request: Optional[Request] = None,
) -> WorkflowRead:
    tenant_id = _tenant_id(user)
    workflow = await _workflow_or_404(db, tenant_id, workflow_id)
    number = payload.version_number or workflow.draft_version_number
    if number is None:
        raise ValidationError("No draft workflow version is available to publish")
    target = await _version_or_404(db, tenant_id, workflow.id, number)
    if target.status == "published":
        raise ConflictError("Workflow version is already published")
    if target.status != "draft":
        raise ValidationError("Only draft workflow versions can be published")
    previous_number = workflow.published_version_number
    if previous_number is not None and previous_number != number:
        previous = await _optional_version(db, tenant_id, workflow.id, previous_number)
        if previous is not None:
            previous.status = "archived"
        await db.flush()
    target.status = "published"
    target.published_at = datetime.now(timezone.utc)
    target.published_by_id = user.id
    workflow.published_version_number = number
    if workflow.draft_version_number == number:
        workflow.draft_version_number = None
    workflow.status = "active"
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="workflow.published",
        entity_type="workflow_version",
        entity_id=target.id,
        payload={
            "workflow_id": str(workflow.id),
            "version_number": number,
            "previous_version_number": previous_number,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(workflow)
    return await _read(db, tenant_id, workflow)


async def delete_workflow(
    db: AsyncSession, user: User, workflow_id: UUID, request: Optional[Request] = None
) -> None:
    tenant_id = _tenant_id(user)
    workflow = await _workflow_or_404(db, tenant_id, workflow_id)
    published = await _optional_version(
        db, tenant_id, workflow.id, workflow.published_version_number
    )
    if published is not None:
        published.status = "archived"
    draft = await _optional_version(db, tenant_id, workflow.id, workflow.draft_version_number)
    if draft is not None:
        draft.status = "archived"
    workflow.is_active = False
    workflow.status = "archived"
    workflow.draft_version_number = None
    workflow.published_version_number = None
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="workflow.deleted",
        entity_type="workflow",
        entity_id=workflow.id,
        payload={"name": workflow.name},
        user=user,
        request=request,
    )
    await db.commit()

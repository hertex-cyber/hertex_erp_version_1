from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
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
from app.modules.ai_calling.models import CallingAgent, CallingAgentVersion
from app.modules.ai_calling.service import record_calling_audit
from app.modules.identity.models import User


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


async def _agent_or_404(db: AsyncSession, tenant_id: UUID, agent_id: UUID) -> CallingAgent:
    agent = await db.scalar(
        select(CallingAgent).where(
            CallingAgent.id == agent_id,
            CallingAgent.tenant_id == tenant_id,
            CallingAgent.is_active.is_(True),
        )
    )
    if agent is None:
        raise NotFoundError("AI calling agent not found")
    return agent


async def _version_or_404(
    db: AsyncSession, tenant_id: UUID, agent_id: UUID, version_number: int
) -> CallingAgentVersion:
    version = await db.scalar(
        select(CallingAgentVersion).where(
            CallingAgentVersion.tenant_id == tenant_id,
            CallingAgentVersion.agent_id == agent_id,
            CallingAgentVersion.version_number == version_number,
        )
    )
    if version is None:
        raise NotFoundError("AI calling agent version not found")
    return version


async def _optional_version(
    db: AsyncSession, tenant_id: UUID, agent_id: UUID, version_number: Optional[int]
) -> Optional[CallingAgentVersion]:
    if version_number is None:
        return None
    return await db.scalar(
        select(CallingAgentVersion).where(
            CallingAgentVersion.tenant_id == tenant_id,
            CallingAgentVersion.agent_id == agent_id,
            CallingAgentVersion.version_number == version_number,
        )
    )


def _version_read(version: Optional[CallingAgentVersion]) -> Optional[AgentVersionRead]:
    return AgentVersionRead.model_validate(version) if version is not None else None


async def _agent_read(
    db: AsyncSession, tenant_id: UUID, agent: CallingAgent
) -> AgentRead:
    draft = await _optional_version(
        db, tenant_id, agent.id, agent.draft_version_number
    )
    published = await _optional_version(
        db, tenant_id, agent.id, agent.published_version_number
    )
    return AgentRead(
        id=agent.id,
        tenant_id=agent.tenant_id,
        name=agent.name,
        description=agent.description,
        status=agent.status,
        latest_version_number=agent.latest_version_number,
        draft_version_number=agent.draft_version_number,
        published_version_number=agent.published_version_number,
        draft_version=_version_read(draft),
        published_version=_version_read(published),
        created_at=agent.created_at,
        updated_at=agent.updated_at,
    )


async def list_agents(
    db: AsyncSession,
    user: User,
    *,
    q: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 200,
) -> list[AgentRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingAgent).where(
        CallingAgent.tenant_id == tenant_id,
        CallingAgent.is_active.is_(True),
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(CallingAgent.name.ilike(pattern), CallingAgent.description.ilike(pattern))
        )
    if status:
        stmt = stmt.where(CallingAgent.status == status)
    stmt = stmt.order_by(CallingAgent.updated_at.desc()).limit(limit)
    agents = list((await db.scalars(stmt)).all())
    return [await _agent_read(db, tenant_id, agent) for agent in agents]


async def get_agent(db: AsyncSession, user: User, agent_id: UUID) -> AgentRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    return await _agent_read(db, tenant_id, agent)


async def create_agent(
    db: AsyncSession,
    user: User,
    payload: AgentCreate,
    request: Optional[Request] = None,
) -> AgentRead:
    tenant_id = _tenant_id(user)
    agent = CallingAgent(
        tenant_id=tenant_id,
        created_by_id=user.id,
        name=payload.name,
        description=payload.description,
        status="draft",
        latest_version_number=1,
        draft_version_number=1,
        published_version_number=None,
    )
    db.add(agent)
    await db.flush()
    version = CallingAgentVersion(
        tenant_id=tenant_id,
        agent_id=agent.id,
        version_number=1,
        status="draft",
        config=payload.config.model_dump(mode="json"),
        created_by_id=user.id,
    )
    db.add(version)
    await db.flush()
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.created",
        entity_type="agent",
        entity_id=agent.id,
        payload={"name": agent.name, "version_number": 1},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(agent)
    return await _agent_read(db, tenant_id, agent)


async def update_agent(
    db: AsyncSession,
    user: User,
    agent_id: UUID,
    payload: AgentUpdate,
    request: Optional[Request] = None,
) -> AgentRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    if payload.name is not None:
        agent.name = payload.name
    if payload.description is not None:
        agent.description = payload.description
    draft_version_number = agent.draft_version_number
    if payload.config is not None:
        if agent.draft_version_number is not None:
            draft = await _version_or_404(db, tenant_id, agent.id, agent.draft_version_number)
            if draft.status != "draft":
                raise ConflictError("Published agent versions are immutable")
            draft.config = payload.config.model_dump(mode="json")
            draft_version_number = draft.version_number
        else:
            new_number = agent.latest_version_number + 1
            draft = CallingAgentVersion(
                tenant_id=tenant_id,
                agent_id=agent.id,
                version_number=new_number,
                status="draft",
                config=payload.config.model_dump(mode="json"),
                created_by_id=user.id,
            )
            db.add(draft)
            await db.flush()
            agent.draft_version_number = new_number
            agent.latest_version_number = new_number
            draft_version_number = new_number
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.updated",
        entity_type="agent",
        entity_id=agent.id,
        payload={
            "name": agent.name,
            "description_changed": payload.description is not None,
            "config_changed": payload.config is not None,
            "draft_version_number": draft_version_number,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(agent)
    return await _agent_read(db, tenant_id, agent)


async def create_version(
    db: AsyncSession,
    user: User,
    agent_id: UUID,
    payload: AgentVersionCreate,
    request: Optional[Request] = None,
) -> AgentVersionRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    if agent.draft_version_number is not None:
        existing_draft = await _optional_version(
            db, tenant_id, agent.id, agent.draft_version_number
        )
        if existing_draft is not None and existing_draft.status == "draft":
            existing_draft.status = "archived"
            await db.flush()
    new_number = agent.latest_version_number + 1
    version = CallingAgentVersion(
        tenant_id=tenant_id,
        agent_id=agent.id,
        version_number=new_number,
        status="draft",
        config=payload.config.model_dump(mode="json"),
        notes=payload.notes,
        created_by_id=user.id,
    )
    db.add(version)
    await db.flush()
    agent.draft_version_number = new_number
    agent.latest_version_number = new_number
    if agent.status == "archived":
        agent.status = "draft"
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.version.created",
        entity_type="agent_version",
        entity_id=version.id,
        payload={"agent_id": str(agent.id), "version_number": new_number},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(version)
    return AgentVersionRead.model_validate(version)


async def list_versions(
    db: AsyncSession, user: User, agent_id: UUID, limit: int = 200
) -> list[AgentVersionRead]:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    versions = list(
        (
            await db.scalars(
                select(CallingAgentVersion)
                .where(
                    CallingAgentVersion.tenant_id == tenant_id,
                    CallingAgentVersion.agent_id == agent.id,
                )
                .order_by(CallingAgentVersion.version_number.desc())
                .limit(limit)
            )
        ).all()
    )
    return [AgentVersionRead.model_validate(version) for version in versions]


async def get_version(
    db: AsyncSession, user: User, agent_id: UUID, version_number: int
) -> AgentVersionRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    version = await _version_or_404(db, tenant_id, agent.id, version_number)
    return AgentVersionRead.model_validate(version)


async def publish_agent(
    db: AsyncSession,
    user: User,
    agent_id: UUID,
    payload: AgentPublishRequest,
    request: Optional[Request] = None,
) -> AgentRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    target_number = payload.version_number or agent.draft_version_number
    if target_number is None:
        raise ValidationError("No draft agent version is available to publish")
    target = await _version_or_404(db, tenant_id, agent.id, target_number)
    if target.status == "published":
        raise ConflictError("Agent version is already published")
    if target.status != "draft":
        raise ValidationError("Only draft agent versions can be published; use rollback for archived versions")
    previous_number = agent.published_version_number
    if previous_number is not None and previous_number != target.version_number:
        previous = await _optional_version(db, tenant_id, agent.id, previous_number)
        if previous is not None:
            previous.status = "archived"
        await db.flush()
    target.status = "published"
    target.published_at = datetime.now(timezone.utc)
    target.published_by_id = user.id
    agent.published_version_number = target.version_number
    if agent.draft_version_number == target.version_number:
        agent.draft_version_number = None
    agent.status = "active"
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.published",
        entity_type="agent_version",
        entity_id=target.id,
        payload={
            "agent_id": str(agent.id),
            "version_number": target.version_number,
            "previous_version_number": previous_number,
            "notes": payload.notes,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(agent)
    await db.refresh(target)
    return await _agent_read(db, tenant_id, agent)


async def rollback_agent(
    db: AsyncSession,
    user: User,
    agent_id: UUID,
    payload: AgentRollbackRequest,
    request: Optional[Request] = None,
) -> AgentRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    target = await _version_or_404(db, tenant_id, agent.id, payload.version_number)
    if target.status == "published":
        raise ConflictError("Agent version is already published")
    if target.published_at is None or target.status != "archived":
        raise ValidationError("Rollback target must be a previously published agent version")
    previous_number = agent.published_version_number
    if previous_number is not None and previous_number != target.version_number:
        previous = await _optional_version(db, tenant_id, agent.id, previous_number)
        if previous is not None:
            previous.status = "archived"
        await db.flush()
    target.status = "published"
    agent.published_version_number = target.version_number
    agent.status = "active"
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.rolled_back",
        entity_type="agent_version",
        entity_id=target.id,
        payload={
            "agent_id": str(agent.id),
            "from_version_number": previous_number,
            "to_version_number": target.version_number,
            "reason": payload.reason,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(agent)
    return await _agent_read(db, tenant_id, agent)


async def delete_agent(
    db: AsyncSession,
    user: User,
    agent_id: UUID,
    request: Optional[Request] = None,
) -> None:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    published = await _optional_version(
        db, tenant_id, agent.id, agent.published_version_number
    )
    if published is not None and published.status == "published":
        published.status = "archived"
    draft = await _optional_version(db, tenant_id, agent.id, agent.draft_version_number)
    if draft is not None and draft.status == "draft":
        draft.status = "archived"
    agent.is_active = False
    agent.status = "archived"
    agent.draft_version_number = None
    agent.published_version_number = None
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.deleted",
        entity_type="agent",
        entity_id=agent.id,
        payload={"name": agent.name},
        user=user,
        request=request,
    )
    await db.commit()


async def prepare_test_call(
    db: AsyncSession,
    user: User,
    agent_id: UUID,
    payload: AgentTestCallRequest,
    request: Optional[Request] = None,
) -> AgentTestCallRead:
    tenant_id = _tenant_id(user)
    agent = await _agent_or_404(db, tenant_id, agent_id)
    if payload.version_number is not None:
        version = await _version_or_404(db, tenant_id, agent.id, payload.version_number)
    else:
        version_number = agent.draft_version_number or agent.published_version_number
        if version_number is None:
            raise ValidationError("Agent has no version available for a test call")
        version = await _version_or_404(db, tenant_id, agent.id, version_number)
    config = version.config or {}
    test_call_config = config.get("test_call") or {}
    if test_call_config.get("enabled") is False:
        raise ValidationError("Test calls are disabled for this agent version")
    summary = {
        "primary_language": config.get("primary_language"),
        "languages": config.get("languages", []),
        "voice": config.get("voice"),
        "max_call_duration_seconds": config.get("max_call_duration_seconds"),
        "silence_timeout_seconds": config.get("silence_timeout_seconds"),
        "recording_enabled": bool((config.get("recording") or {}).get("enabled", False)),
        "consent_required": bool((config.get("compliance") or {}).get("consent_required", True)),
    }
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="agent.test_call.ready",
        entity_type="agent_version",
        entity_id=version.id,
        payload={
            "agent_id": str(agent.id),
            "version_number": version.version_number,
            "dry_run": payload.dry_run,
            "destination_last4": payload.destination_phone[-4:],
        },
        user=user,
        request=request,
    )
    await db.commit()
    return AgentTestCallRead(
        agent_id=agent.id,
        version_number=version.version_number,
        version_status=version.status,
        destination_phone=payload.destination_phone,
        dry_run=payload.dry_run,
        configuration_summary=summary,
    )

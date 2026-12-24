from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.correlation import get_correlation_id
from app.db.session import get_db
from app.modules.ai_calling import event_service as service
from app.modules.ai_calling.automation_schemas import (
    CallAutomationActionRead,
    CallAutomationPolicyCreate,
    CallAutomationPolicyRead,
    CallAutomationPolicyUpdate,
    CallFollowUpRead,
    CallFollowUpUpdate,
)
from app.modules.ai_calling.event_schemas import (
    CrmIntegrationHealthRead,
    CrmIntegrationSettingsRead,
    CrmIntegrationSettingsUpdate,
    CrmLeadEventIngestRead,
    CrmLeadEventIngestRequest,
    DeadLetterReplayRead,
    IntegrationProcessRead,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Integrations"])


@router.get("/integrations/crm/health", response_model=CrmIntegrationHealthRead)
async def crm_integration_health_endpoint(
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    return await service.get_crm_integration_health(db, tenant_id=user.tenant_id)


@router.get("/integrations/crm", response_model=CrmIntegrationSettingsRead)
async def get_crm_integration_endpoint(
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    return await service.get_crm_integration_settings(db, tenant_id=user.tenant_id)


@router.put("/integrations/crm", response_model=CrmIntegrationSettingsRead)
async def update_crm_integration_endpoint(
    payload: CrmIntegrationSettingsUpdate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_crm_integration_settings(db, user, payload, request=request)


@router.post(
    "/integrations/crm/lead-events",
    response_model=CrmLeadEventIngestRead,
    status_code=201,
)
async def ingest_crm_lead_event_endpoint(
    payload: CrmLeadEventIngestRequest,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    return await service.ingest_crm_lead_event(
        db,
        tenant_id=user.tenant_id,
        payload=payload,
        correlation_id=get_correlation_id(),
    )


@router.post("/integrations/crm/process", response_model=IntegrationProcessRead)
async def process_crm_events_endpoint(
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    inbox, outbox = await service.retry_crm_integration_now(
        db, tenant_id=user.tenant_id, limit=limit
    )
    return IntegrationProcessRead(inbox=inbox, outbox=outbox)


@router.post("/integrations/crm/events/retry", response_model=DeadLetterReplayRead)
async def retry_dead_letter_events_endpoint(
    kind: Optional[str] = Query(None, pattern="^(inbox|outbox)$"),
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    return await service.replay_dead_letter_events(
        db, tenant_id=user.tenant_id, kind=kind
    )


@router.get(
    "/integrations/crm/policies", response_model=list[CallAutomationPolicyRead]
)
async def list_crm_policies_endpoint(
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import list_policies

    return await list_policies(db, tenant_id=user.tenant_id)


@router.post(
    "/integrations/crm/policies",
    response_model=CallAutomationPolicyRead,
    status_code=201,
)
async def create_crm_policy_endpoint(
    payload: CallAutomationPolicyCreate,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import create_policy

    return await create_policy(
        db,
        tenant_id=user.tenant_id,
        actor_id=user.id,
        **payload.model_dump(),
    )


@router.patch(
    "/integrations/crm/policies/{policy_id}",
    response_model=CallAutomationPolicyRead,
)
async def update_crm_policy_endpoint(
    policy_id: UUID,
    payload: CallAutomationPolicyUpdate,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import update_policy

    return await update_policy(
        db,
        tenant_id=user.tenant_id,
        policy_id=policy_id,
        data=payload.model_dump(exclude_unset=True),
    )


@router.delete("/integrations/crm/policies/{policy_id}", status_code=204)
async def delete_crm_policy_endpoint(
    policy_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import delete_policy

    await delete_policy(db, tenant_id=user.tenant_id, policy_id=policy_id)
    return Response(status_code=204)


@router.get(
    "/integrations/crm/actions", response_model=list[CallAutomationActionRead]
)
async def list_crm_action_audits_endpoint(
    lead_id: Optional[UUID] = Query(None),
    call_id: Optional[UUID] = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import list_action_audits

    return await list_action_audits(
        db,
        tenant_id=user.tenant_id,
        lead_id=lead_id,
        call_id=call_id,
        limit=limit,
    )


@router.get(
    "/integrations/crm/follow-ups",
    response_model=list[CallFollowUpRead],
)
async def list_crm_call_follow_ups_endpoint(
    lead_id: Optional[UUID] = Query(None),
    call_id: Optional[UUID] = Query(None),
    assigned_to_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(
        None, pattern="^(open|in_progress|completed|cancelled|escalated)$"
    ),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import list_follow_ups

    return await list_follow_ups(
        db,
        tenant_id=user.tenant_id,
        lead_id=lead_id,
        call_id=call_id,
        assigned_to_id=assigned_to_id,
        status=status,
        limit=limit,
    )


@router.patch(
    "/integrations/crm/follow-ups/{follow_up_id}",
    response_model=CallFollowUpRead,
)
async def update_crm_call_follow_up_endpoint(
    follow_up_id: UUID,
    payload: CallFollowUpUpdate,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    from app.modules.crm.call_automation import update_follow_up

    return await update_follow_up(
        db,
        tenant_id=user.tenant_id,
        follow_up_id=follow_up_id,
        status=payload.status,
        priority=payload.priority,
        assigned_to_id=payload.assigned_to_id,
        update_assignment="assigned_to_id" in payload.model_fields_set,
        actor_id=user.id,
    )

"""Customer 360, lifecycle, onboarding, health and opportunity endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.crm import customer_lifecycle as service
from app.modules.crm.customer_lifecycle_schemas import (
    Customer360Read,
    CustomerLinkRead,
    CustomerLinkRequest,
    CustomerMergeRead,
    CustomerMergeRequest,
    DuplicateCustomerGroup,
    HealthRefreshRequest,
    HealthScoreRead,
    LifecycleJourneyTriggerRead,
    LifecycleJourneyTriggerRequest,
    LifecycleOutcomeCreate,
    LifecycleOutcomeRead,
    LifecycleStageCreate,
    LifecycleStageRead,
    LifecycleStageUpdate,
    LifecycleStateRead,
    LifecycleTransitionRead,
    LifecycleTransitionRequest,
    OnboardingMilestoneCreate,
    OnboardingMilestoneRead,
    OnboardingMilestoneUpdate,
    OnboardingPlanCreate,
    OnboardingPlanRead,
    OnboardingPlanUpdate,
    OpportunityCreate,
    OpportunityRead,
    OpportunityUpdate,
)
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Customer Lifecycle"])


@router.get(
    "/customers/duplicates",
    response_model=list[DuplicateCustomerGroup],
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def duplicate_customers_endpoint(
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_duplicate_customers(db, user)


@router.post(
    "/customers/merge",
    response_model=CustomerMergeRead,
    dependencies=[Depends(require_permissions("crm.customer.merge"))],
)
async def merge_customers_endpoint(
    payload: CustomerMergeRequest,
    user: User = Depends(require_permissions("crm.customer.merge")),
    db: AsyncSession = Depends(get_db),
):
    return await service.merge_customers(db, user, payload.primary_id, payload.duplicate_id)


@router.get(
    "/customers/{customer_id}/360",
    response_model=Customer360Read,
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def customer_360_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.build_customer_360(db, user, customer_id)


@router.post(
    "/customers/{customer_id}/links",
    response_model=CustomerLinkRead,
    dependencies=[Depends(require_permissions("crm.customer.merge"))],
)
async def link_customer_endpoint(
    customer_id: UUID,
    payload: CustomerLinkRequest,
    user: User = Depends(require_permissions("crm.customer.merge")),
    db: AsyncSession = Depends(get_db),
):
    return await service.link_customer_records(db, user, customer_id, payload)


@router.get(
    "/lifecycle-stages",
    response_model=list[LifecycleStageRead],
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def list_lifecycle_stages_endpoint(
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_lifecycle_stages(db, user)


@router.post(
    "/lifecycle-stages",
    response_model=LifecycleStageRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.lifecycle.manage"))],
)
async def create_lifecycle_stage_endpoint(
    payload: LifecycleStageCreate,
    user: User = Depends(require_permissions("crm.lifecycle.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_lifecycle_stage(db, user, payload)


@router.patch(
    "/lifecycle-stages/{stage_id}",
    response_model=LifecycleStageRead,
    dependencies=[Depends(require_permissions("crm.lifecycle.manage"))],
)
async def update_lifecycle_stage_endpoint(
    stage_id: UUID,
    payload: LifecycleStageUpdate,
    user: User = Depends(require_permissions("crm.lifecycle.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_lifecycle_stage(db, user, stage_id, payload)


@router.get(
    "/customers/{customer_id}/lifecycle",
    response_model=LifecycleStateRead,
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def lifecycle_state_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_lifecycle_state(db, user, customer_id)


@router.post(
    "/customers/{customer_id}/lifecycle/transition",
    response_model=LifecycleTransitionRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.lifecycle.transition"))],
)
async def transition_lifecycle_endpoint(
    customer_id: UUID,
    payload: LifecycleTransitionRequest,
    user: User = Depends(require_permissions("crm.lifecycle.transition")),
    db: AsyncSession = Depends(get_db),
):
    return await service.transition_customer_lifecycle(db, user, customer_id, payload)


@router.get(
    "/customers/{customer_id}/lifecycle/history",
    response_model=list[LifecycleTransitionRead],
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def lifecycle_history_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_lifecycle_transitions(db, user, customer_id)


@router.get(
    "/customers/{customer_id}/onboarding-plans",
    response_model=list[OnboardingPlanRead],
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def list_onboarding_plans_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_onboarding_plans(db, user, customer_id)


@router.post(
    "/customers/{customer_id}/onboarding-plans",
    response_model=OnboardingPlanRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.onboarding.manage"))],
)
async def create_onboarding_plan_endpoint(
    customer_id: UUID,
    payload: OnboardingPlanCreate,
    user: User = Depends(require_permissions("crm.onboarding.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_onboarding_plan(db, user, customer_id, payload)


@router.patch(
    "/onboarding-plans/{plan_id}",
    response_model=OnboardingPlanRead,
    dependencies=[Depends(require_permissions("crm.onboarding.manage"))],
)
async def update_onboarding_plan_endpoint(
    plan_id: UUID,
    payload: OnboardingPlanUpdate,
    user: User = Depends(require_permissions("crm.onboarding.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_onboarding_plan(db, user, plan_id, payload)


@router.post(
    "/onboarding-plans/{plan_id}/milestones",
    response_model=OnboardingMilestoneRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.onboarding.manage"))],
)
async def create_onboarding_milestone_endpoint(
    plan_id: UUID,
    payload: OnboardingMilestoneCreate,
    user: User = Depends(require_permissions("crm.onboarding.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_onboarding_milestone(db, user, plan_id, payload)


@router.patch(
    "/onboarding-milestones/{milestone_id}",
    response_model=OnboardingMilestoneRead,
    dependencies=[Depends(require_permissions("crm.onboarding.manage"))],
)
async def update_onboarding_milestone_endpoint(
    milestone_id: UUID,
    payload: OnboardingMilestoneUpdate,
    user: User = Depends(require_permissions("crm.onboarding.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_onboarding_milestone(db, user, milestone_id, payload)


@router.get(
    "/customers/{customer_id}/health",
    response_model=HealthScoreRead,
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def customer_health_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_customer_health(db, user, customer_id)


@router.post(
    "/customers/{customer_id}/health/refresh",
    response_model=HealthScoreRead,
    dependencies=[Depends(require_permissions("crm.health.refresh"))],
)
async def refresh_customer_health_endpoint(
    customer_id: UUID,
    payload: HealthRefreshRequest,
    user: User = Depends(require_permissions("crm.health.refresh")),
    db: AsyncSession = Depends(get_db),
):
    return await service.refresh_customer_health(db, user, customer_id, payload)


@router.get(
    "/customers/{customer_id}/risk-signals",
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def customer_risk_signals_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_customer_risk_signals(db, user, customer_id)


@router.get(
    "/customers/{customer_id}/opportunities",
    response_model=list[OpportunityRead],
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def list_customer_opportunities_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_opportunities(db, user, customer_id)


@router.post(
    "/customers/{customer_id}/opportunities",
    response_model=OpportunityRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.opportunity.manage"))],
)
async def create_customer_opportunity_endpoint(
    customer_id: UUID,
    payload: OpportunityCreate,
    user: User = Depends(require_permissions("crm.opportunity.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_opportunity(db, user, customer_id, payload)


@router.patch(
    "/customer-opportunities/{opportunity_id}",
    response_model=OpportunityRead,
    dependencies=[Depends(require_permissions("crm.opportunity.manage"))],
)
async def update_customer_opportunity_endpoint(
    opportunity_id: UUID,
    payload: OpportunityUpdate,
    user: User = Depends(require_permissions("crm.opportunity.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_opportunity(db, user, opportunity_id, payload)


@router.get(
    "/customers/{customer_id}/outcomes",
    response_model=list[LifecycleOutcomeRead],
    dependencies=[Depends(require_permissions("crm.customer360.read"))],
)
async def list_customer_outcomes_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("crm.customer360.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_lifecycle_outcomes(db, user, customer_id)


@router.post(
    "/customers/{customer_id}/outcomes",
    response_model=LifecycleOutcomeRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.lifecycle.outcome"))],
)
async def record_customer_outcome_endpoint(
    customer_id: UUID,
    payload: LifecycleOutcomeCreate,
    user: User = Depends(require_permissions("crm.lifecycle.outcome")),
    db: AsyncSession = Depends(get_db),
):
    return await service.record_lifecycle_outcome(db, user, customer_id, payload)


@router.post(
    "/customers/{customer_id}/journeys/trigger",
    response_model=LifecycleJourneyTriggerRead,
    dependencies=[Depends(require_permissions("crm.lifecycle.journey.trigger"))],
)
async def trigger_customer_journey_endpoint(
    customer_id: UUID,
    payload: LifecycleJourneyTriggerRequest,
    user: User = Depends(require_permissions("crm.lifecycle.journey.trigger")),
    db: AsyncSession = Depends(get_db),
):
    return await service.trigger_customer_journeys(db, user, customer_id, payload.trigger_event)

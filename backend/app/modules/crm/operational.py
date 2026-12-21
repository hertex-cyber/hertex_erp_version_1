"""Tenant-scoped operational health summary for CRM revenue workflows."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from app.core.crud import tenant_scoped
from app.modules.crm.incentives_models import CommissionPayoutBatch
from app.modules.crm.models import Activity, Lead, OutboxEvent
from app.modules.identity.models import User
from app.modules.marketing.models import CampaignRecipient
from app.modules.support.models import Ticket


async def get_operational_health(db, user: User) -> dict[str, Any]:
    now = datetime.now(timezone.utc)

    unassigned = await db.scalar(
        tenant_scoped(
            select(func.count(Lead.id)).where(
                Lead.owner_id.is_(None),
                Lead.status.in_(["new", "contacted", "qualified", "nurturing"]),
            ),
            Lead,
            user,
        )
    )

    overdue_activities = await db.scalar(
        tenant_scoped(
            select(func.count(Activity.id)).where(
                Activity.completed.is_(False),
                Activity.cancelled_at.is_(None),
                Activity.due_at.is_not(None),
                Activity.due_at < now,
            ),
            Activity,
            user,
        )
    )

    ticket_breaches = await db.scalar(
        tenant_scoped(
            select(func.count(Ticket.id)).where(
                Ticket.status.not_in(["resolved", "closed", "cancelled"]),
                Ticket.breached_at.is_not(None),
            ),
            Ticket,
            user,
        )
    )

    failed_campaign_recipients = await db.scalar(
        tenant_scoped(
            select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.status.in_(["failed", "dead_letter", "terminal"])
            ),
            CampaignRecipient,
            user,
        )
    )

    dead_letter_outbox = await db.scalar(
        tenant_scoped(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.status.in_(["failed", "dead_letter", "terminal"])
            ),
            OutboxEvent,
            user,
        )
    )

    payout_failures = await db.scalar(
        tenant_scoped(
            select(func.count(CommissionPayoutBatch.id)).where(
                CommissionPayoutBatch.status.in_(["failed", "posting_failed", "dead_letter"])
            ),
            CommissionPayoutBatch,
            user,
        )
    )

    return {
        "generated_at": now,
        "unassigned_leads": int(unassigned or 0),
        "overdue_activities": int(overdue_activities or 0),
        "support_sla_breaches": int(ticket_breaches or 0),
        "failed_campaign_recipients": int(failed_campaign_recipients or 0),
        "crm_dead_letter_events": int(dead_letter_outbox or 0),
        "payout_failures": int(payout_failures or 0),
        "alerts": [
            {"code": "unassigned_leads", "count": int(unassigned or 0)}
            if unassigned
            else None,
            {"code": "overdue_activities", "count": int(overdue_activities or 0)}
            if overdue_activities
            else None,
            {"code": "support_sla_breach", "count": int(ticket_breaches or 0)}
            if ticket_breaches
            else None,
            {"code": "failed_campaign_recipient", "count": int(failed_campaign_recipients or 0)}
            if failed_campaign_recipients
            else None,
            {"code": "crm_dead_letter", "count": int(dead_letter_outbox or 0)}
            if dead_letter_outbox
            else None,
            {"code": "payout_failure", "count": int(payout_failures or 0)}
            if payout_failures
            else None,
        ],
    }

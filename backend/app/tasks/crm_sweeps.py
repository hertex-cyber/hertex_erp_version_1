from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.crm.journeys import process_journeys, process_task_reminders
from app.modules.crm.models import Activity, JourneyEnrollment
from app.modules.identity.models import User
from app.tasks.settings_sweeps import TaskSessionLocal

Sweep = Callable[[AsyncSession], Awaitable[dict]]


async def _journeys(db: AsyncSession) -> dict:
    tenant_ids = list(
        (
            await db.scalars(
                select(JourneyEnrollment.tenant_id)
                .where(JourneyEnrollment.status.in_(("active", "waiting")))
                .distinct()
            )
        ).all()
    )
    processed = 0
    tenants = 0
    for tenant_id in tenant_ids:
        if tenant_id is None:
            continue
        user = await db.scalar(
            select(User)
            .where(User.tenant_id == tenant_id, User.is_active.is_(True))
            .order_by(User.created_at.asc())
            .limit(1)
        )
        if user is None:
            continue
        processed += await process_journeys(db, user)
        tenants += 1
    return {"tenants": tenants, "enrollments": processed}


async def _tasks(db: AsyncSession) -> dict:
    tenant_ids = list(
        (
            await db.scalars(
                select(Activity.tenant_id)
                .where(
                    Activity.completed.is_(False),
                    Activity.due_at.is_not(None),
                )
                .distinct()
            )
        ).all()
    )
    reminders = 0
    escalated = 0
    for tenant_id in tenant_ids:
        if tenant_id is None:
            continue
        counts = await process_task_reminders(db, tenant_id)
        reminders += counts.get("reminders_sent", 0)
        escalated += counts.get("escalated", 0)
    return {"reminders_sent": reminders, "escalated": escalated}


def crm_journeys() -> dict:
    return asyncio.run(_with_session(_journeys))


def crm_tasks() -> dict:
    return asyncio.run(_with_session(_tasks))


async def _with_session(sweep: Sweep) -> dict:
    async with TaskSessionLocal() as db:
        return await sweep(db)


TASKS = {
    "hertex.crm.journeys": crm_journeys,
    "hertex.crm.tasks": crm_tasks,
}

BEAT_SCHEDULE = {
    "crm-journeys": {"task": "hertex.crm.journeys", "schedule": 60.0},
    "crm-task-reminders": {"task": "hertex.crm.tasks", "schedule": 300.0},
}


def register(celery_app) -> None:
    for task_name, task_fn in TASKS.items():
        celery_app.task(
            name=task_name,
            ignore_result=True,
            autoretry_for=(Exception,),
            retry_backoff=5,
            retry_backoff_max=300,
            retry_jitter=True,
            max_retries=3,
            soft_time_limit=300,
            time_limit=600,
        )(task_fn)

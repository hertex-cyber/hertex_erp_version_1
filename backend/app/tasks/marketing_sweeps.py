from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.marketing.service import launch_due_campaigns, process_due_campaigns
from app.tasks.settings_sweeps import TaskSessionLocal


async def _dispatch(db: AsyncSession) -> dict:
    await launch_due_campaigns(db)
    return await process_due_campaigns(db)


def marketing_dispatch() -> dict:
    return asyncio.run(_run_dispatch())


async def _run_dispatch() -> dict:
    async with TaskSessionLocal() as db:
        return await _dispatch(db)


TASKS = {"hertex.marketing.dispatch": marketing_dispatch}
BEAT_SCHEDULE = {
    "marketing-campaign-dispatch": {"task": "hertex.marketing.dispatch", "schedule": 60.0},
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

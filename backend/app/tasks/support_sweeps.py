from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.support.service import process_sla_breaches
from app.tasks.settings_sweeps import TaskSessionLocal


async def _sla(db: AsyncSession) -> dict:
    return await process_sla_breaches(db)


def support_sla() -> dict:
    return asyncio.run(_run_sla())


async def _run_sla() -> dict:
    async with TaskSessionLocal() as db:
        return await _sla(db)


TASKS = {"hertex.support.sla": support_sla}
BEAT_SCHEDULE = {
    "support-sla-breaches": {"task": "hertex.support.sla", "schedule": 60.0},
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

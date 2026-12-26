from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.attendance import process_due_import_batches
from app.modules.hr.outbox import dispatch_outbox
from app.tasks.settings_sweeps import TaskSessionLocal


async def _dispatch(db: AsyncSession) -> dict:
    return await dispatch_outbox(db, limit=200)


def hr_outbox_dispatch() -> dict:
    return asyncio.run(_run_dispatch())


async def _run_dispatch() -> dict:
    async with TaskSessionLocal() as db:
        result = await _dispatch(db)
        await db.commit()
        return result


async def _process_batches(db: AsyncSession) -> dict:
    return await process_due_import_batches(db, limit=20)


def hr_attendance_batches() -> dict:
    return asyncio.run(_run_batches())


async def _run_batches() -> dict:
    async with TaskSessionLocal() as db:
        result = await _process_batches(db)
        await db.commit()
        return result


TASKS = {
    "hertex.hr.outbox.dispatch": hr_outbox_dispatch,
    "hertex.hr.attendance.process_batches": hr_attendance_batches,
}
BEAT_SCHEDULE = {
    "hr-outbox-dispatch": {"task": "hertex.hr.outbox.dispatch", "schedule": 60.0},
    "hr-attendance-batches": {
        "task": "hertex.hr.attendance.process_batches",
        "schedule": 60.0,
    },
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

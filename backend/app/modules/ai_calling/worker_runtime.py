import asyncio
import logging

from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.event_service import (
    dispatch_outbox_events,
    process_inbox_events,
)
from app.modules.ai_calling.worker import dispatch_due_jobs
from app.modules.crm.call_automation import process_due_follow_up_escalations

logger = logging.getLogger("hertex.ai_calling.worker_runtime")


async def run_once() -> None:
    async with AsyncSessionLocal() as db:
        summary = await dispatch_due_jobs(db)
        inbox = await process_inbox_events(db)
        outbox = await dispatch_outbox_events(db)
        follow_ups_escalated = await process_due_follow_up_escalations(db)
    counts = (
        summary.recovered,
        summary.claimed,
        summary.dispatched,
        summary.retried,
        summary.dead_lettered,
        inbox.claimed,
        inbox.processed,
        inbox.retried,
        inbox.dead_lettered,
        outbox.claimed,
        outbox.dispatched,
        outbox.retried,
        outbox.dead_lettered,
        follow_ups_escalated,
    )
    if not any(counts):
        return
    logger.info(
        "ai_calling_worker calls[recovered=%s claimed=%s dispatched=%s retried=%s dead_lettered=%s] "
        "inbox[claimed=%s processed=%s retried=%s dead_lettered=%s] "
        "outbox[claimed=%s dispatched=%s retried=%s dead_lettered=%s] "
        "follow_ups[escalated=%s]",
        summary.recovered,
        summary.claimed,
        summary.dispatched,
        summary.retried,
        summary.dead_lettered,
        inbox.claimed,
        inbox.processed,
        inbox.retried,
        inbox.dead_lettered,
        outbox.claimed,
        outbox.dispatched,
        outbox.retried,
        outbox.dead_lettered,
        follow_ups_escalated,
    )


async def run_worker_loop(interval_seconds: float = 2.0) -> None:
    logger.info("AI Calling embedded worker started")
    try:
        while True:
            try:
                await run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - long-running guard
                logger.exception("AI Calling worker poll failed")
            await asyncio.sleep(max(interval_seconds, 0.5))
    finally:
        logger.info("AI Calling embedded worker stopped")

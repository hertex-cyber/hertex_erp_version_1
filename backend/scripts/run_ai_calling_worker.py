import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import AsyncSessionLocal, engine  # noqa: E402
from app.modules.ai_calling.event_service import (  # noqa: E402
    dispatch_outbox_events,
    process_inbox_events,
)
from app.modules.ai_calling.worker import dispatch_due_jobs  # noqa: E402
from app.modules.crm.call_automation import (  # noqa: E402
    process_due_follow_up_escalations,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("hertex.ai_calling.worker.cli")


async def run_once() -> None:
    async with AsyncSessionLocal() as db:
        summary = await dispatch_due_jobs(db)
        inbox = await process_inbox_events(db)
        outbox = await dispatch_outbox_events(db)
        follow_ups_escalated = await process_due_follow_up_escalations(db)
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


async def main() -> None:
    if os.environ.get("AI_CALLING_WORKER_ONCE", "").lower() in {"1", "true", "yes"}:
        await run_once()
        await engine.dispose()
        return
    logger.info("AI Calling worker started")
    try:
        while True:
            try:
                await run_once()
            except Exception:  # pragma: no cover - long-running guard
                logger.exception("AI Calling worker poll failed")
            await asyncio.sleep(2)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.modules.identity.models import Tenant
from app.modules.marketing import service as marketing_service
from app.modules.marketing.models import (
    Campaign,
    CampaignRecipient,
    MarketingTemplate,
    MarketingTemplateVersion,
)

POSTGRES_URL = os.getenv("WHATSAPP_POSTGRES_TEST_URL")

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL,
    reason="set WHATSAPP_POSTGRES_TEST_URL to a migrated PostgreSQL database/schema",
)


@pytest.mark.asyncio
async def test_concurrent_campaign_workers_do_not_duplicate_sends(monkeypatch):
    engine = create_async_engine(POSTGRES_URL, pool_size=4, max_overflow=0)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    marker = uuid4().hex[:10]
    sends: list[str] = []
    send_lock = asyncio.Lock()

    async def fake_evaluate(*args, **kwargs):
        return {
            "eligible": True,
            "reason": "",
            "address": "919900000000",
            "details": {},
            "consent_status": "opted_in",
            "checks": [],
        }

    async def fake_send(db, **kwargs):
        payload = kwargs.get("payload") or {}
        recipient_id = str(payload.get("marketing_recipient_id"))
        async with send_lock:
            sends.append(recipient_id)
        await asyncio.sleep(0.05)
        return SimpleNamespace(
            id=None,
            external_id=f"wamid.concurrent.{recipient_id}",
            status="sent",
            payload={},
        )

    monkeypatch.setattr(marketing_service, "evaluate_recipient", fake_evaluate)
    monkeypatch.setattr(marketing_service, "send_message", fake_send)

    async with Session() as db:
        tenant = Tenant(name=f"Concurrency {marker}", slug=f"conc-{marker}")
        db.add(tenant)
        await db.flush()
        template = MarketingTemplate(
            tenant_id=tenant.id,
            name=f"Concurrency Template {marker}",
            channel="whatsapp",
            language="en",
            status="approved",
            current_version=1,
            approved_version=1,
        )
        db.add(template)
        await db.flush()
        version = MarketingTemplateVersion(
            tenant_id=tenant.id,
            template_id=template.id,
            version=1,
            language="en",
            body="Hello {{name}}",
            variables=["name"],
            status="approved",
            provider_status="approved",
            provider_template_name=f"concurrency_{marker}",
            provider_components=[{"type": "body", "text": "Hello {{1}}"}],
            parameter_mapping={"body": ["name"]},
        )
        db.add(version)
        await db.flush()
        campaign = Campaign(
            tenant_id=tenant.id,
            name=f"Concurrency Campaign {marker}",
            channel="whatsapp",
            status="running",
            template_id=template.id,
            template_version_id=version.id,
            batch_size=100,
            rate_limit_per_minute=1000,
            max_attempts=3,
            retry_backoff_seconds=0,
        )
        db.add(campaign)
        await db.flush()
        for index in range(20):
            db.add(
                CampaignRecipient(
                    tenant_id=tenant.id,
                    campaign_id=campaign.id,
                    template_version_id=version.id,
                    recipient_type="lead",
                    recipient_id=uuid4(),
                    address=f"91990000{index:04d}",
                    channel="whatsapp",
                    idempotency_key=f"lead:concurrent-{index}",
                    unsubscribe_token=f"tok-{marker}-{index}",
                    status="queued",
                    attempts=0,
                    max_attempts=3,
                    variables={"name": f"Lead {index}"},
                    queued_at=datetime.now(timezone.utc),
                )
            )
        await db.commit()
        tenant_id = tenant.id
        campaign_id = campaign.id

    async def worker():
        async with Session() as db:
            campaign = await db.get(Campaign, campaign_id)
            result = await marketing_service.execute_campaign(
                db, campaign, now=datetime.now(timezone.utc)
            )
            await db.commit()
            return result

    results = await asyncio.gather(worker(), worker())
    async with Session() as db:
        recipients = list(
            (
                await db.scalars(
                    select(CampaignRecipient).where(
                        CampaignRecipient.campaign_id == campaign_id
                    )
                )
            ).all()
        )
        assert len(recipients) == 20
        assert len(sends) == 20, f"duplicate sends detected: {len(sends)} calls for 20 recipients"
        assert len(set(sends)) == 20
        assert all(recipient.status == "sent" for recipient in recipients)
        assert sum(result.get("sent", 0) for result in results) == 20
        await db.execute(delete(CampaignRecipient).where(CampaignRecipient.tenant_id == tenant_id))
        await db.execute(delete(Campaign).where(Campaign.tenant_id == tenant_id))
        await db.execute(
            delete(MarketingTemplateVersion).where(MarketingTemplateVersion.tenant_id == tenant_id)
        )
        await db.execute(delete(MarketingTemplate).where(MarketingTemplate.tenant_id == tenant_id))
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await db.commit()
    await engine.dispose()

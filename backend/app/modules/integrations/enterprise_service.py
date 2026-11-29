import hashlib
import hmac
import logging
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.events import publish
from app.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.modules.identity.models import User
from app.modules.integrations.enterprise_models import IntegrationExternalRecord, IntegrationSyncRun
from app.modules.integrations.enterprise_schemas import EnterpriseSyncRequest
from app.modules.integrations.external_adapters import (
    SAP_OPERATIONS,
    ZOHO_OPERATIONS,
    ExternalRecord,
    build_adapter,
)
from app.modules.integrations.external_credentials import (
    FIELD_WEBHOOK_SECRET,
    LIVE_PROVIDERS,
    PROVIDER_SAP_S4HANA,
    secret_key,
    validate_provider,
)
from app.modules.integrations.service import payload_hash, record_webhook_event, resolve_tenant_id
from app.modules.settings.secrets import secrets_service

logger = logging.getLogger("hertex.enterprise_integrations")

WEBHOOK_TOLERANCE_SECONDS = 300
RUN_LEASE_SECONDS = 900


def _supported_operations(provider: str) -> dict[str, Any]:
    if provider in ZOHO_OPERATIONS:
        return ZOHO_OPERATIONS[provider]
    if provider == PROVIDER_SAP_S4HANA:
        return SAP_OPERATIONS
    raise ValidationError(
        f"Provider '{provider}' does not support enterprise sync",
        code="integrations.enterprise.unsupported_provider",
    )


def _first_value(payload: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = payload.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def _event_fields(provider: str, payload: dict[str, Any]) -> tuple[str, str]:
    if provider in ZOHO_OPERATIONS:
        event_id = _first_value(payload, ("event_id", "eventId", "id", "notification_id"))
        event_type = _first_value(payload, ("event_type", "eventType", "event", "type"))
    else:
        event_id = _first_value(payload, ("id", "eventId", "event_id", "messageId"))
        event_type = _first_value(payload, ("type", "eventType", "event_type", "event"))
    if not event_type:
        event_type = f"{provider}.webhook"
    if not event_id:
        event_id = payload_hash(payload)
    return event_id[:160], event_type[:60]


def _external_ref(provider: str, payload: dict[str, Any]) -> str:
    if provider in ZOHO_OPERATIONS:
        ref = _first_value(
            payload,
            ("organization_id", "organizationId", "organisation_id", "organisationId"),
        )
    else:
        ref = _first_value(
            payload,
            ("companyCode", "CompanyCode", "tenantId", "TenantId", "sap_client"),
        )
    return ref[:160]


async def _webhook_secrets(
    db: AsyncSession, *, tenant_id: Any, key: str
) -> list[str]:
    values: list[str] = []
    for intent in ("outbound", "verify"):
        value = await secrets_service.get_plaintext(
            db, tenant_id=tenant_id, key=key, intent=intent
        )
        if value and value not in values:
            values.append(value)
    return values


async def _credentials(
    db: AsyncSession, tenant_id: Any, provider: str
) -> tuple[Any, dict[str, str]]:
    descriptor = validate_provider(provider)
    values: dict[str, str] = {}
    for name in descriptor.fields:
        key = secret_key(provider, name)
        value = await secrets_service.get_plaintext(db, tenant_id=tenant_id, key=key)
        if value:
            values[name] = value
    return descriptor, values


async def _record_upsert(
    db: AsyncSession,
    *,
    tenant_id: Any,
    provider: str,
    operation: str,
    record: ExternalRecord,
    now: datetime,
) -> str:
    checksum = payload_hash(record.payload)
    existing = await db.scalar(
        select(IntegrationExternalRecord).where(
            IntegrationExternalRecord.tenant_id == tenant_id,
            IntegrationExternalRecord.provider == provider,
            IntegrationExternalRecord.external_type == operation,
            IntegrationExternalRecord.external_id == record.external_id[:160],
        )
    )
    if existing is not None:
        if existing.payload_hash != checksum or existing.status != "active":
            existing.payload = record.payload
            existing.payload_hash = checksum
            existing.status = "active"
            existing.last_synced_at = now
            return "updated"
        return "unchanged"
    db.add(
        IntegrationExternalRecord(
            tenant_id=tenant_id,
            provider=provider,
            external_type=operation,
            external_id=record.external_id[:160],
            local_type=None,
            local_id=None,
            status="active",
            payload=record.payload,
            payload_hash=checksum,
            last_synced_at=now,
        )
    )
    return "created"


class EnterpriseIntegrationsService:
    async def run_sync(
        self,
        db: AsyncSession,
        user: User,
        *,
        payload: EnterpriseSyncRequest,
        idempotency_header: str | None = None,
        request: Any = None,
    ) -> IntegrationSyncRun:
        descriptor, values = await _credentials(db, user.tenant_id, payload.provider)
        operations = _supported_operations(payload.provider)
        if descriptor.key not in LIVE_PROVIDERS:
            raise ValidationError(
                f"Provider '{descriptor.key}' does not support enterprise sync",
                code="integrations.enterprise.unsupported_provider",
            )
        if payload.operation not in operations:
            raise ValidationError(
                f"Unsupported {descriptor.key} sync operation '{payload.operation}'",
                code="integrations.enterprise.unsupported_operation",
            )

        derived_key = (
            f"{descriptor.key}:{payload.operation}:{payload.external_ref or 'all'}:"
            f"{datetime.now(timezone.utc).strftime('%Y%m%d%H')}"
        )
        idempotency_key = (
            payload.idempotency_key or idempotency_header or derived_key
        )[:180]
        existing = await db.scalar(
            select(IntegrationSyncRun).where(
                IntegrationSyncRun.tenant_id == user.tenant_id,
                IntegrationSyncRun.provider == descriptor.key,
                IntegrationSyncRun.operation == payload.operation,
                IntegrationSyncRun.idempotency_key == idempotency_key,
            )
        )
        now = datetime.now(timezone.utc)
        if existing is not None:
            if existing.status == "completed":
                return existing
            if existing.status == "running":
                started_at = existing.started_at or now
                if started_at.tzinfo is None:
                    started_at = started_at.replace(tzinfo=timezone.utc)
                if now - started_at < timedelta(seconds=RUN_LEASE_SECONDS):
                    return existing

        run = existing or IntegrationSyncRun(
            tenant_id=user.tenant_id,
            provider=descriptor.key,
            operation=payload.operation,
            idempotency_key=idempotency_key,
        )
        run.status = "running"
        run.external_ref = payload.external_ref
        run.payload = {
            "operation": payload.operation,
            "max_records": payload.max_records,
            "external_ref": payload.external_ref,
        }
        run.last_error = None
        run.finished_at = None
        run.records_processed = 0
        run.records_created = 0
        run.records_updated = 0
        run.records_failed = 0
        if run not in db.new:
            db.add(run)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            existing = await db.scalar(
                select(IntegrationSyncRun).where(
                    IntegrationSyncRun.tenant_id == user.tenant_id,
                    IntegrationSyncRun.provider == descriptor.key,
                    IntegrationSyncRun.operation == payload.operation,
                    IntegrationSyncRun.idempotency_key == idempotency_key,
                )
            )
            if existing is not None and existing.status in {"running", "completed"}:
                return existing
            raise

        try:
            async with build_adapter(
                provider=descriptor.key,
                required_fields=descriptor.fields,
                credentials=values,
            ) as adapter:
                records = await adapter.fetch_records(payload.operation, payload.max_records)
            seen_ids: set[str] = set()
            for record in records:
                run.records_processed += 1
                if not record.external_id:
                    run.records_failed += 1
                    continue
                external_id = record.external_id[:160]
                seen_ids.add(external_id)
                outcome = await _record_upsert(
                    db,
                    tenant_id=user.tenant_id,
                    provider=descriptor.key,
                    operation=payload.operation,
                    record=ExternalRecord(external_id=external_id, payload=record.payload),
                    now=now,
                )
                if outcome == "created":
                    run.records_created += 1
                elif outcome == "updated":
                    run.records_updated += 1
            if len(records) < payload.max_records:
                active_records = await db.scalars(
                    select(IntegrationExternalRecord).where(
                        IntegrationExternalRecord.tenant_id == user.tenant_id,
                        IntegrationExternalRecord.provider == descriptor.key,
                        IntegrationExternalRecord.external_type == payload.operation,
                        IntegrationExternalRecord.status == "active",
                    )
                )
                for active_record in active_records.all():
                    if active_record.external_id not in seen_ids:
                        active_record.status = "stale"
                        active_record.last_synced_at = now
            run.status = "completed"
        except Exception as exc:
            run.status = "failed"
            run.last_error = str(exc)[:1000]
            run.finished_at = datetime.now(timezone.utc)
            await db.commit()
            logger.exception(
                "enterprise.sync.failed provider=%s operation=%s",
                descriptor.key,
                payload.operation,
            )
            raise
        run.finished_at = datetime.now(timezone.utc)
        await record_audit(
            db,
            user=user,
            action="integrations.enterprise.sync",
            module="integrations",
            entity="IntegrationSyncRun",
            entity_id=str(run.id),
            changes={
                "provider": descriptor.key,
                "operation": payload.operation,
                "status": run.status,
                "records_processed": run.records_processed,
                "records_created": run.records_created,
                "records_updated": run.records_updated,
            },
            request=request,
        )
        await db.commit()
        await publish(
            f"integration.sync.{run.status}",
            {
                "sync_run_id": str(run.id),
                "tenant_id": str(user.tenant_id),
                "provider": descriptor.key,
                "operation": payload.operation,
            },
        )
        await db.refresh(run)
        return run

    async def list_runs(
        self,
        db: AsyncSession,
        tenant_id: Any,
        *,
        provider: str | None = None,
        limit: int = 50,
    ) -> list[IntegrationSyncRun]:
        stmt = select(IntegrationSyncRun).where(IntegrationSyncRun.tenant_id == tenant_id)
        if provider:
            stmt = stmt.where(IntegrationSyncRun.provider == provider)
        stmt = stmt.order_by(IntegrationSyncRun.started_at.desc()).limit(min(max(limit, 1), 200))
        return list((await db.scalars(stmt)).all())

    async def list_records(
        self,
        db: AsyncSession,
        tenant_id: Any,
        *,
        provider: str | None = None,
        external_type: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[IntegrationExternalRecord]:
        stmt = select(IntegrationExternalRecord).where(
            IntegrationExternalRecord.tenant_id == tenant_id
        )
        if provider:
            stmt = stmt.where(IntegrationExternalRecord.provider == provider)
        if external_type:
            stmt = stmt.where(IntegrationExternalRecord.external_type == external_type)
        if status:
            stmt = stmt.where(IntegrationExternalRecord.status == status)
        stmt = stmt.order_by(IntegrationExternalRecord.last_synced_at.desc()).limit(
            min(max(limit, 1), 500)
        )
        return list((await db.scalars(stmt)).all())

    async def reconciliation(
        self, db: AsyncSession, tenant_id: Any
    ) -> tuple[list[dict[str, Any]], int]:
        stmt = (
            select(
                IntegrationExternalRecord.provider,
                IntegrationExternalRecord.external_type,
                IntegrationExternalRecord.status,
                func.count(IntegrationExternalRecord.id),
            )
            .where(IntegrationExternalRecord.tenant_id == tenant_id)
            .group_by(
                IntegrationExternalRecord.provider,
                IntegrationExternalRecord.external_type,
                IntegrationExternalRecord.status,
            )
            .order_by(
                IntegrationExternalRecord.provider,
                IntegrationExternalRecord.external_type,
                IntegrationExternalRecord.status,
            )
        )
        rows = (await db.execute(stmt)).all()
        items = [
            {
                "provider": row[0],
                "external_type": row[1],
                "status": row[2],
                "count": int(row[3]),
            }
            for row in rows
        ]
        total = sum(item["count"] for item in items)
        return items, total

    async def ingest_webhook(
        self,
        db: AsyncSession,
        *,
        provider: str,
        raw: bytes,
        headers: Mapping[str, str],
        payload: dict[str, Any],
        request: Any = None,
    ) -> dict[str, Any]:
        descriptor = validate_provider(provider)
        if descriptor.key not in LIVE_PROVIDERS:
            raise ValidationError(
                f"Provider '{descriptor.key}' does not support enterprise webhooks",
                code="integrations.enterprise.unsupported_provider",
            )
        external_ref = _external_ref(descriptor.key, payload)
        tenant_id = await resolve_tenant_id(db, descriptor.key, external_ref)
        if tenant_id is None:
            raise NotFoundError(
                f"No active {descriptor.key} tenant binding for external ref '{external_ref}'"
            )

        secrets = await _webhook_secrets(
            db,
            tenant_id=tenant_id,
            key=secret_key(descriptor.key, FIELD_WEBHOOK_SECRET),
        )
        if not secrets:
            raise NotFoundError(f"{descriptor.key} webhook secret is not configured")

        lower_headers = {key.lower(): value for key, value in headers.items()}
        if descriptor.key in ZOHO_OPERATIONS:
            supplied = lower_headers.get("x-hertex-webhook-token", "")
            if not supplied or not any(
                hmac.compare_digest(supplied, secret) for secret in secrets
            ):
                raise ForbiddenError("Invalid Zoho webhook token")
        else:
            digest = lower_headers.get("x-hertex-signature", "")
            timestamp = lower_headers.get("x-hertex-timestamp", "")
            expected = [
                "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
                for secret in secrets
            ]
            if not digest or not any(hmac.compare_digest(digest, value) for value in expected):
                raise ForbiddenError("Invalid SAP webhook signature")
            try:
                sent_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ForbiddenError("Invalid SAP webhook timestamp") from exc
            if sent_at.tzinfo is None:
                sent_at = sent_at.replace(tzinfo=timezone.utc)
            age = abs((datetime.now(timezone.utc) - sent_at).total_seconds())
            if age > WEBHOOK_TOLERANCE_SECONDS:
                raise ForbiddenError("SAP webhook timestamp is outside the accepted window")

        event_id, event_type = _event_fields(descriptor.key, payload)
        event = await record_webhook_event(
            db,
            tenant_id=tenant_id,
            provider=descriptor.key,
            event_type=event_type,
            external_event_id=event_id,
            payload=payload,
            signature_valid=True,
        )
        received = 1 if event is not None else 0
        duplicates = 0 if event is not None else 1
        await record_audit(
            db,
            user=None,
            action="integrations.enterprise.webhook",
            module="integrations",
            entity="WebhookEvent",
            entity_id=event_id,
            changes={
                "provider": descriptor.key,
                "event_type": event_type,
                "status": "received" if received else "duplicate",
            },
            request=request,
        )
        await db.commit()
        if event is not None:
            await publish(
                "integration.webhook.received",
                {
                    "provider": descriptor.key,
                    "event_type": event_type,
                    "event_id": str(event.id),
                    "tenant_id": str(tenant_id),
                    "webhook_event_id": event_id,
                },
            )
        return {
            "status": "ok",
            "provider": descriptor.key,
            "event_type": event_type,
            "received": received,
            "duplicates": duplicates,
        }


enterprise_integrations_service = EnterpriseIntegrationsService()

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import Field

from app.core.schemas import ORMModel


class EnterpriseSyncRequest(ORMModel):
    provider: str = Field(min_length=1, max_length=40)
    operation: str = Field(min_length=1, max_length=60)
    external_ref: Optional[str] = Field(default=None, max_length=160)
    max_records: int = Field(default=100, ge=1, le=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=180)


class IntegrationSyncRunRead(ORMModel):
    id: UUID
    tenant_id: Optional[UUID] = None
    provider: str
    operation: str
    status: str
    idempotency_key: str
    external_ref: Optional[str] = None
    records_processed: int
    records_created: int
    records_updated: int
    records_failed: int
    last_error: Optional[str] = None
    payload: dict[str, Any]
    started_at: datetime
    finished_at: Optional[datetime] = None
    created_at: datetime


class IntegrationExternalRecordRead(ORMModel):
    id: UUID
    tenant_id: Optional[UUID] = None
    provider: str
    external_type: str
    external_id: str
    local_type: Optional[str] = None
    local_id: Optional[UUID] = None
    status: str
    payload: dict[str, Any]
    payload_hash: str
    last_synced_at: Optional[datetime] = None
    created_at: datetime


class ReconciliationItemRead(ORMModel):
    provider: str
    external_type: str
    status: str
    count: int


class ReconciliationRead(ORMModel):
    items: list[ReconciliationItemRead]
    total_records: int


class EnterpriseWebhookResult(ORMModel):
    status: str
    provider: str
    event_type: str
    received: int
    duplicates: int

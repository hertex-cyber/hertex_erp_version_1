from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import JSON, DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import BaseModel, SoftDeleteMixin, TenantMixin


class IntegrationSyncRun(BaseModel, TenantMixin, SoftDeleteMixin):
    __tablename__ = "integration_sync_runs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "provider",
            "operation",
            "idempotency_key",
            name="uq_integration_sync_run_tenant_provider_operation_key",
        ),
    )

    provider: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="running", nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    external_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    records_processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )


class IntegrationExternalRecord(BaseModel, TenantMixin, SoftDeleteMixin):
    __tablename__ = "integration_external_records"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "provider",
            "external_type",
            "external_id",
            name="uq_integration_external_record_tenant_provider_type_external",
        ),
    )

    provider: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    external_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    local_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True, index=True)
    local_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active", nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

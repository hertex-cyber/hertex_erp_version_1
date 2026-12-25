from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class CallingUsageAgentRead(BaseModel):
    agent_id: UUID
    agent_name: str
    calls: int
    completed_calls: int
    duration_seconds: int


class CallingUsageDayRead(BaseModel):
    date: str
    calls: int
    completed_calls: int
    duration_seconds: int


class CallingUsageRead(BaseModel):
    tenant_id: UUID
    period_days: int
    generated_at: datetime
    total_calls: int
    completed_calls: int
    connected_calls: int
    failed_calls: int
    active_calls: int
    total_duration_seconds: int
    connected_minutes: float
    average_duration_seconds: float
    assessment_count: int
    assessments_pending_review: int
    assessments_reviewed: int
    by_agent: list[CallingUsageAgentRead] = []
    by_day: list[CallingUsageDayRead] = []
    cost_note: str = (
        "Usage reflects recorded call duration only. Provider charges and "
        "customer-billable amounts require approved rate cards and reconciliation."
    )


class CallingComplianceSettingsRead(BaseModel):
    confidence_threshold: float
    transcript_retention_days: int


class CallingComplianceSettingsUpdate(BaseModel):
    confidence_threshold: Optional[float] = Field(default=None, ge=0, le=1)
    transcript_retention_days: Optional[int] = Field(default=None, ge=1, le=3650)

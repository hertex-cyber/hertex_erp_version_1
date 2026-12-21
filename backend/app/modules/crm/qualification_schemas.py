"""Schemas for qualification models, evidence, predictions and next-best actions."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import ORMModel


class QualificationModelTrainRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=160)
    test_size: float = Field(default=0.25, ge=0.1, le=0.5)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    notes: Optional[str] = Field(default=None, max_length=2000)


class QualificationModelApproveRequest(BaseModel):
    notes: Optional[str] = Field(default=None, max_length=2000)


class QualificationModelRead(ORMModel):
    id: UUID
    name: str
    version: str
    model_type: str
    status: str
    feature_names: list[str] = Field(default_factory=list)
    training_summary: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    baseline_metrics: dict[str, Any] = Field(default_factory=dict)
    comparison: dict[str, Any] = Field(default_factory=dict)
    data_quality: dict[str, Any] = Field(default_factory=dict)
    trained_at: datetime
    approved_by_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None
    retired_at: Optional[datetime] = None
    notes: Optional[str] = None
    created_by_id: Optional[UUID] = None
    created_at: datetime


class QualificationPredictionRead(ORMModel):
    id: UUID
    lead_id: UUID
    model_id: Optional[UUID] = None
    model_version: str
    score: int
    grade: str
    confidence: float
    components: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    top_features: list[dict[str, Any]] = Field(default_factory=list)
    missing_data: list[dict[str, Any]] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    baseline_score: int
    baseline_grade: str
    requires_review: bool
    stale_model: bool
    fallback_reason: Optional[str] = None
    predicted_at: datetime
    created_at: datetime


class QualificationRecommendationRead(ORMModel):
    id: UUID
    lead_id: UUID
    prediction_id: UUID
    model_version: str
    action: str
    rationale: str
    confidence: float
    priority: str
    due_in_days: int
    status: str
    override_action: Optional[str] = None
    override_reason: Optional[str] = None
    reviewed_by_id: Optional[UUID] = None
    reviewed_at: Optional[datetime] = None
    created_at: datetime


class QualificationPredictionResponse(BaseModel):
    prediction: QualificationPredictionRead
    recommendation: QualificationRecommendationRead


class QualificationRecommendationReview(BaseModel):
    decision: str = Field(pattern="^(accepted|rejected|overridden)$")
    override_action: Optional[str] = Field(default=None, max_length=160)
    override_reason: Optional[str] = Field(default=None, max_length=2000)


class QualificationDatasetReport(BaseModel):
    model_version: str
    baseline_metrics: dict[str, Any]
    data_quality: dict[str, Any]
    generated_at: datetime


class QualificationMonitoringRead(BaseModel):
    model_id: Optional[UUID] = None
    model_version: str
    prediction_count: int
    evaluated_count: int
    metrics: dict[str, Any]
    baseline_metrics: dict[str, Any]
    comparison: dict[str, Any]
    drift: dict[str, Any]
    fairness: dict[str, Any]
    business_lift: dict[str, Any]
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    evaluated_at: datetime


class QualificationRollbackResponse(BaseModel):
    status: str
    retired_model_ids: list[UUID] = Field(default_factory=list)
    active_model_version: str
    rolled_back_at: datetime

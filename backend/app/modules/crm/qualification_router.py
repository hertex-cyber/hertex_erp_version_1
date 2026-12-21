"""Qualification evidence, predictive model lifecycle and next-best-action endpoints."""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.crm import qualification as service
from app.modules.crm.qualification_schemas import (
    QualificationDatasetReport,
    QualificationModelApproveRequest,
    QualificationModelRead,
    QualificationModelTrainRequest,
    QualificationMonitoringRead,
    QualificationPredictionRead,
    QualificationPredictionResponse,
    QualificationRecommendationRead,
    QualificationRecommendationReview,
    QualificationRollbackResponse,
)
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Qualification"])


@router.get("/qualification/dataset", response_model=QualificationDatasetReport)
async def qualification_dataset_endpoint(
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_dataset_report(db, user)


@router.get("/qualification/models", response_model=list[QualificationModelRead])
async def list_qualification_models_endpoint(
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_models(db, user, limit=limit)


@router.post(
    "/qualification/models/train", response_model=QualificationModelRead, status_code=201
)
async def train_qualification_model_endpoint(
    payload: QualificationModelTrainRequest,
    user: User = Depends(require_permissions("crm.qualification.train")),
    db: AsyncSession = Depends(get_db),
):
    return await service.train_model(db, user, payload)


@router.get(
    "/qualification/models/{model_id}", response_model=QualificationModelRead
)
async def get_qualification_model_endpoint(
    model_id: UUID,
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_model(db, user, model_id)


@router.post(
    "/qualification/models/{model_id}/approve", response_model=QualificationModelRead
)
async def approve_qualification_model_endpoint(
    model_id: UUID,
    payload: QualificationModelApproveRequest,
    user: User = Depends(require_permissions("crm.qualification.approve")),
    db: AsyncSession = Depends(get_db),
):
    return await service.approve_model(db, user, model_id, payload)


@router.post("/qualification/rollback", response_model=QualificationRollbackResponse)
async def rollback_qualification_scoring_endpoint(
    user: User = Depends(require_permissions("crm.qualification.approve")),
    db: AsyncSession = Depends(get_db),
):
    return await service.rollback_scoring(db, user)


@router.post(
    "/qualification/leads/{lead_id}/predict",
    response_model=QualificationPredictionResponse,
    status_code=201,
)
async def predict_lead_endpoint(
    lead_id: UUID,
    user: User = Depends(require_permissions("crm.qualification.predict")),
    db: AsyncSession = Depends(get_db),
):
    return await service.predict_lead(db, user, lead_id)


@router.get(
    "/qualification/leads/{lead_id}", response_model=QualificationPredictionResponse
)
async def latest_qualification_endpoint(
    lead_id: UUID,
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.latest_prediction(db, user, lead_id)


@router.get(
    "/qualification/leads/{lead_id}/history",
    response_model=list[QualificationPredictionRead],
)
async def qualification_history_endpoint(
    lead_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.prediction_history(db, user, lead_id, limit=limit)


@router.get(
    "/qualification/recommendations", response_model=list[QualificationRecommendationRead]
)
async def list_qualification_recommendations_endpoint(
    lead_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_recommendations(
        db, user, lead_id=lead_id, status=status, limit=limit
    )


@router.post(
    "/qualification/recommendations/{recommendation_id}/review",
    response_model=QualificationRecommendationRead,
)
async def review_qualification_recommendation_endpoint(
    recommendation_id: UUID,
    payload: QualificationRecommendationReview,
    user: User = Depends(require_permissions("crm.qualification.review")),
    db: AsyncSession = Depends(get_db),
):
    return await service.review_recommendation(db, user, recommendation_id, payload)


@router.get("/qualification/monitoring", response_model=QualificationMonitoringRead)
async def qualification_monitoring_endpoint(
    model_id: Optional[UUID] = Query(None),
    user: User = Depends(require_permissions("crm.qualification.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.monitoring(db, user, model_id=model_id)

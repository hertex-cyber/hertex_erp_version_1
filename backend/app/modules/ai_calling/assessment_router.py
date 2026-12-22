from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import assessment_service as service
from app.modules.ai_calling.assessment_schemas import (
    AssessmentReviewRequest,
    CallAssessmentInput,
    CallAssessmentRead,
    RetentionPurgeRead,
    TranscriptIngestRequest,
    TranscriptRead,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Transcripts & Assessments"])


@router.get("/assessments", response_model=list[CallAssessmentRead])
async def list_assessments_endpoint(
    status: Optional[str] = Query(None, max_length=40),
    outcome: Optional[str] = Query(None, max_length=40),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.assessment.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_assessments(
        db, user, status=status, outcome=outcome, limit=limit
    )


@router.post("/calls/{call_id}/transcript", response_model=TranscriptRead, status_code=201)
async def ingest_transcript_endpoint(
    call_id: UUID,
    payload: TranscriptIngestRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.transcript.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.ingest_transcript(db, user, call_id, payload, request=request)


@router.get("/calls/{call_id}/transcript", response_model=TranscriptRead)
async def get_transcript_endpoint(
    call_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.transcript.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_transcript(db, user, call_id)


@router.post("/calls/{call_id}/assessments", response_model=CallAssessmentRead, status_code=201)
async def create_assessment_endpoint(
    call_id: UUID,
    payload: CallAssessmentInput,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.assessment.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_assessment(db, user, call_id, payload, request=request)


@router.get("/calls/{call_id}/assessment", response_model=CallAssessmentRead)
async def get_assessment_endpoint(
    call_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.assessment.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_assessment(db, user, call_id)


@router.post("/calls/{call_id}/assessment/review", response_model=CallAssessmentRead)
async def review_assessment_endpoint(
    call_id: UUID,
    payload: AssessmentReviewRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.assessment.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.review_assessment(db, user, call_id, payload, request=request)


@router.post("/retention/purge", response_model=RetentionPurgeRead)
async def purge_retention_endpoint(
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.transcript.delete")),
    db: AsyncSession = Depends(get_db),
):
    return await service.purge_retention(db, user, request=request)

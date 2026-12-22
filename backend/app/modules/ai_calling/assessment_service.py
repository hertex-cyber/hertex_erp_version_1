import re
from datetime import timedelta
from typing import Any, Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.modules.ai_calling.assessment_schemas import (
    AssessmentReviewRequest,
    CallAssessmentInput,
    CallAssessmentRead,
    RetentionPurgeRead,
    TranscriptIngestRequest,
    TranscriptRead,
    TranscriptSegmentRead,
)
from app.modules.ai_calling.call_service import ensure_utc, transition_call, utcnow
from app.modules.ai_calling.contact_service import upsert_suppression
from app.modules.ai_calling.event_service import emit_call_assessed_event
from app.modules.ai_calling.models import (
    CallingCall,
    CallingCallAssessment,
    CallingTranscriptSegment,
)
from app.modules.ai_calling.service import record_calling_audit
from app.modules.identity.models import User
from app.modules.settings.service import settings_service

CONFIDENCE_THRESHOLD_KEY = "ai_calling.assessment.confidence_threshold"
RETENTION_DAYS_KEY = "ai_calling.retention.transcript_days"
LOW_CONFIDENCE_OUTCOMES_NEED_REVIEW = True


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


async def _call_or_404(db: AsyncSession, tenant_id: UUID, call_id: UUID) -> CallingCall:
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.id == call_id,
            CallingCall.tenant_id == tenant_id,
            CallingCall.is_active.is_(True),
        )
    )
    if call is None:
        raise NotFoundError("Call not found")
    return call


async def _segments_for_call(
    db: AsyncSession, tenant_id: UUID, call_id: UUID
) -> list[CallingTranscriptSegment]:
    return list(
        (
            await db.scalars(
                select(CallingTranscriptSegment)
                .where(
                    CallingTranscriptSegment.tenant_id == tenant_id,
                    CallingTranscriptSegment.call_id == call_id,
                )
                .order_by(CallingTranscriptSegment.sequence.asc())
            )
        ).all()
    )


def _transcript_read(
    call: CallingCall, segments: list[CallingTranscriptSegment]
) -> TranscriptRead:
    duration_ms = max((segment.end_ms for segment in segments), default=0)
    full_text = "\n".join(
        f"{segment.speaker}: {segment.text}" for segment in segments
    )
    return TranscriptRead(
        call_id=call.id,
        segment_count=len(segments),
        duration_ms=duration_ms,
        sources=sorted({segment.source for segment in segments}),
        full_text=full_text,
        segments=[TranscriptSegmentRead.model_validate(segment) for segment in segments],
    )


async def ingest_transcript(
    db: AsyncSession,
    user: User,
    call_id: UUID,
    payload: TranscriptIngestRequest,
    request: Optional[Request] = None,
) -> TranscriptRead:
    tenant_id = _tenant_id(user)
    call = await _call_or_404(db, tenant_id, call_id)
    if call.status in {"queued", "scheduled", "dispatching"}:
        raise ConflictError("Transcript cannot be ingested before the call is dispatched")
    existing_rows = await _segments_for_call(db, tenant_id, call.id)
    existing = {row.sequence: row for row in existing_rows}
    created = 0
    updated = 0
    for segment in payload.segments:
        row = existing.get(segment.sequence)
        if row is None:
            db.add(
                CallingTranscriptSegment(
                    tenant_id=tenant_id,
                    call_id=call.id,
                    sequence=segment.sequence,
                    speaker=segment.speaker,
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    text=segment.text,
                    confidence=segment.confidence,
                    provider_segment_id=segment.provider_segment_id,
                    is_final=segment.is_final,
                    source=payload.source,
                )
            )
            created += 1
            continue
        changed = (
            row.speaker != segment.speaker
            or row.start_ms != segment.start_ms
            or row.end_ms != segment.end_ms
            or row.text != segment.text
            or row.confidence != segment.confidence
            or row.provider_segment_id != segment.provider_segment_id
            or row.is_final != segment.is_final
            or row.source != payload.source
        )
        if changed:
            row.speaker = segment.speaker
            row.start_ms = segment.start_ms
            row.end_ms = segment.end_ms
            row.text = segment.text
            row.confidence = segment.confidence
            row.provider_segment_id = segment.provider_segment_id
            row.is_final = segment.is_final
            row.source = payload.source
            updated += 1
    await db.flush()
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="transcript.ingested",
        entity_type="call",
        entity_id=call.id,
        payload={
            "source": payload.source,
            "received_count": len(payload.segments),
            "created_count": created,
            "updated_count": updated,
        },
        user=user,
        request=request,
    )
    await db.commit()
    rows = await _segments_for_call(db, tenant_id, call.id)
    return _transcript_read(call, rows)


async def get_transcript(
    db: AsyncSession, user: User, call_id: UUID
) -> TranscriptRead:
    tenant_id = _tenant_id(user)
    call = await _call_or_404(db, tenant_id, call_id)
    rows = await _segments_for_call(db, tenant_id, call.id)
    return _transcript_read(call, rows)


def _normalize_quote(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _validate_evidence(
    payload: CallAssessmentInput,
    segments: list[CallingTranscriptSegment],
) -> list[int]:
    by_sequence = {segment.sequence: segment for segment in segments}
    cited: set[int] = set()
    all_refs: list[tuple[str, Any]] = []
    for signal in payload.signals:
        all_refs.extend((f"signal:{signal.name}", ref) for ref in signal.evidence)
    for requirement in payload.requirements:
        all_refs.extend(("requirement", ref) for ref in requirement.evidence)
    for objection in payload.objections:
        all_refs.extend(("objection", ref) for ref in objection.evidence)
    for label, ref in all_refs:
        texts: list[str] = []
        for sequence in ref.segment_sequences:
            segment = by_sequence.get(sequence)
            if segment is None:
                raise ValidationError(
                    f"{label} references missing transcript segment {sequence}",
                    code="assessment_evidence_invalid",
                )
            cited.add(sequence)
            texts.append(segment.text)
        if _normalize_quote(ref.quote) not in _normalize_quote(" ".join(texts)):
            raise ValidationError(
                f"{label} quote was not found in the cited transcript segments",
                code="assessment_evidence_invalid",
            )
    return sorted(cited)


def calculate_confidence(
    payload: CallAssessmentInput,
    *,
    cited_sequences: list[int],
    total_segments: int,
) -> float:
    if not payload.signals or total_segments <= 0:
        return 0.0
    signal_confidence = sum(signal.confidence for signal in payload.signals) / len(
        payload.signals
    )
    coverage = min(1.0, len(set(cited_sequences)) / max(1, total_segments))
    return round(max(0.0, min(1.0, signal_confidence * (0.7 + 0.3 * coverage))), 4)


async def _threshold(db: AsyncSession, tenant_id: UUID) -> float:
    value = await settings_service.get(
        db, tenant_id=tenant_id, key=CONFIDENCE_THRESHOLD_KEY, default=0.75
    )
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.75


async def _record_assessment_failure(
    db: AsyncSession,
    user: User,
    call: CallingCall,
    *,
    error_code: str,
    error_message: str,
    request: Optional[Request] = None,
) -> CallingCallAssessment:
    now = utcnow()
    assessment = CallingCallAssessment(
        tenant_id=call.tenant_id,
        call_id=call.id,
        created_by_id=user.id,
        status="failed",
        confidence=0.0,
        confidence_threshold=await _threshold(db, call.tenant_id),
        low_confidence=True,
        signals=[],
        requirements=[],
        objections=[],
        requires_human_review=True,
        error_code=error_code,
        error_message=error_message[:2000],
    )
    db.add(assessment)
    if call.status == "processing":
        await transition_call(
            db,
            call,
            "assessment_failed",
            reason="assessment_failed",
            user=user,
            payload={"error_code": error_code},
            occurred_at=now,
        )
    await record_calling_audit(
        db,
        tenant_id=call.tenant_id,
        action="assessment.failed",
        entity_type="call",
        entity_id=call.id,
        payload={"error_code": error_code},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(assessment)
    return assessment


async def create_assessment(
    db: AsyncSession,
    user: User,
    call_id: UUID,
    payload: CallAssessmentInput,
    request: Optional[Request] = None,
) -> CallAssessmentRead:
    tenant_id = _tenant_id(user)
    call = await _call_or_404(db, tenant_id, call_id)
    existing = await db.scalar(
        select(CallingCallAssessment).where(
            CallingCallAssessment.tenant_id == tenant_id,
            CallingCallAssessment.call_id == call.id,
        )
    )
    if existing is not None:
        raise ConflictError("An assessment already exists for this call")
    if call.status not in {"completed", "processing"}:
        raise ConflictError(
            f"Call in status '{call.status}' cannot be assessed",
            code="call_not_assessable",
        )
    if call.status == "completed":
        await transition_call(
            db,
            call,
            "processing",
            reason="assessment_started",
            user=user,
            payload={"outcome": payload.outcome},
        )
        await db.flush()
    segments = await _segments_for_call(db, tenant_id, call.id)
    if not segments:
        await _record_assessment_failure(
            db,
            user,
            call,
            error_code="transcript_missing",
            error_message="No transcript segments are available for assessment",
            request=request,
        )
        raise ValidationError(
            "No transcript segments are available for assessment",
            code="assessment_transcript_missing",
        )
    try:
        cited_sequences = _validate_evidence(payload, segments)
    except ValidationError as exc:
        await _record_assessment_failure(
            db,
            user,
            call,
            error_code=exc.code,
            error_message=exc.detail,
            request=request,
        )
        raise
    confidence = calculate_confidence(
        payload,
        cited_sequences=cited_sequences,
        total_segments=len(segments),
    )
    threshold = await _threshold(db, tenant_id)
    low_confidence = confidence < threshold
    requires_review = (
        payload.requires_human_review
        or low_confidence
        or not payload.signals
        or payload.recommended_next_action == "human_review"
    )
    status = "needs_review" if requires_review else "validated"
    assessment = CallingCallAssessment(
        tenant_id=tenant_id,
        call_id=call.id,
        created_by_id=user.id,
        status=status,
        outcome=payload.outcome,
        qualification_score=payload.qualification_score,
        confidence=confidence,
        confidence_threshold=threshold,
        low_confidence=low_confidence,
        signals=[item.model_dump(mode="json") for item in payload.signals],
        requirements=[item.model_dump(mode="json") for item in payload.requirements],
        objections=[item.model_dump(mode="json") for item in payload.objections],
        summary=payload.summary,
        recommended_next_action=payload.recommended_next_action,
        callback_at=payload.callback_at,
        requires_human_review=requires_review,
    )
    db.add(assessment)
    await db.flush()
    if payload.outcome == "opted_out":
        await upsert_suppression(
            db,
            tenant_id,
            call.to_number,
            reason="opt_out",
            source="assessment",
            call_id=call.id,
            user=user,
        )
    if not requires_review:
        await transition_call(
            db,
            call,
            "assessed",
            reason="assessment_validated",
            user=user,
            payload={"confidence": confidence, "outcome": payload.outcome},
        )
        await emit_call_assessed_event(db, call, assessment)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="assessment.created",
        entity_type="call",
        entity_id=call.id,
        payload={
            "status": status,
            "outcome": payload.outcome,
            "confidence": confidence,
            "confidence_threshold": threshold,
            "low_confidence": low_confidence,
            "requires_human_review": requires_review,
            "evidence_refs": len(cited_sequences),
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(assessment)
    return CallAssessmentRead.model_validate(assessment)


async def list_assessments(
    db: AsyncSession,
    user: User,
    *,
    status: Optional[str] = None,
    outcome: Optional[str] = None,
    limit: int = 100,
) -> list[CallAssessmentRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingCallAssessment).where(
        CallingCallAssessment.tenant_id == tenant_id,
    )
    if status:
        stmt = stmt.where(CallingCallAssessment.status == status)
    if outcome:
        stmt = stmt.where(CallingCallAssessment.outcome == outcome)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(CallingCallAssessment.created_at.desc()).limit(limit)
            )
        ).all()
    )
    return [CallAssessmentRead.model_validate(row) for row in rows]


async def get_assessment(
    db: AsyncSession, user: User, call_id: UUID
) -> CallAssessmentRead:
    tenant_id = _tenant_id(user)
    call = await _call_or_404(db, tenant_id, call_id)
    assessment = await db.scalar(
        select(CallingCallAssessment).where(
            CallingCallAssessment.tenant_id == tenant_id,
            CallingCallAssessment.call_id == call.id,
        )
    )
    if assessment is None:
        raise NotFoundError("Assessment not found for this call")
    return CallAssessmentRead.model_validate(assessment)


async def review_assessment(
    db: AsyncSession,
    user: User,
    call_id: UUID,
    payload: AssessmentReviewRequest,
    request: Optional[Request] = None,
) -> CallAssessmentRead:
    tenant_id = _tenant_id(user)
    call = await _call_or_404(db, tenant_id, call_id)
    assessment = await db.scalar(
        select(CallingCallAssessment).where(
            CallingCallAssessment.tenant_id == tenant_id,
            CallingCallAssessment.call_id == call.id,
        )
    )
    if assessment is None:
        raise NotFoundError("Assessment not found for this call")
    if assessment.status != "needs_review":
        raise ConflictError(
            f"Assessment in status '{assessment.status}' is not awaiting review",
            code="assessment_not_reviewable",
        )
    now = utcnow()
    if payload.decision == "approved":
        assessment.status = "reviewed"
        assessment.review_decision = "approved"
        if call.status == "processing":
            await transition_call(
                db,
                call,
                "assessed",
                reason="assessment_review_approved",
                user=user,
                payload={"outcome": assessment.outcome},
                occurred_at=now,
            )
    else:
        assessment.status = "rejected"
        assessment.review_decision = "rejected"
        if call.status == "processing":
            await transition_call(
                db,
                call,
                "assessment_failed",
                reason="assessment_review_rejected",
                user=user,
                payload={"outcome": assessment.outcome},
                occurred_at=now,
            )
    if payload.decision == "approved":
        await emit_call_assessed_event(db, call, assessment)
    assessment.review_notes = payload.notes
    assessment.reviewed_by_id = user.id
    assessment.reviewed_at = now
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="assessment.reviewed",
        entity_type="call",
        entity_id=call.id,
        payload={
            "assessment_id": str(assessment.id),
            "decision": payload.decision,
            "status": assessment.status,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(assessment)
    return CallAssessmentRead.model_validate(assessment)


async def purge_retention(
    db: AsyncSession, user: User, request: Optional[Request] = None
) -> RetentionPurgeRead:
    tenant_id = _tenant_id(user)
    raw_days = await settings_service.get(
        db, tenant_id=tenant_id, key=RETENTION_DAYS_KEY, default=365
    )
    try:
        retention_days = max(1, int(raw_days))
    except (TypeError, ValueError):
        retention_days = 365
    now = utcnow()
    cutoff = now - timedelta(days=retention_days)
    calls = list(
        (
            await db.scalars(
                select(CallingCall).where(
                    CallingCall.tenant_id == tenant_id,
                    CallingCall.is_active.is_(True),
                )
            )
        ).all()
    )
    expired_call_ids: list[UUID] = []
    for call in calls:
        anchor = ensure_utc(call.ended_at or call.created_at)
        if anchor is not None and anchor < cutoff:
            expired_call_ids.append(call.id)
    segments_deleted = 0
    assessments_deleted = 0
    if expired_call_ids:
        segment_result = await db.execute(
            delete(CallingTranscriptSegment).where(
                CallingTranscriptSegment.tenant_id == tenant_id,
                CallingTranscriptSegment.call_id.in_(expired_call_ids),
            )
        )
        segments_deleted = int(segment_result.rowcount or 0)
        assessment_result = await db.execute(
            delete(CallingCallAssessment).where(
                CallingCallAssessment.tenant_id == tenant_id,
                CallingCallAssessment.call_id.in_(expired_call_ids),
            )
        )
        assessments_deleted = int(assessment_result.rowcount or 0)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="retention.purged",
        entity_type="tenant",
        entity_id=tenant_id,
        payload={
            "retention_days": retention_days,
            "calls_affected": len(expired_call_ids),
            "segments_deleted": segments_deleted,
            "assessments_deleted": assessments_deleted,
        },
        user=user,
        request=request,
    )
    await db.commit()
    return RetentionPurgeRead(
        retention_days=retention_days,
        cutoff=cutoff,
        calls_affected=len(expired_call_ids),
        segments_deleted=segments_deleted,
        assessments_deleted=assessments_deleted,
    )

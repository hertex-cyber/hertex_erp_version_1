from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TranscriptSegmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sequence: int = Field(ge=0)
    speaker: Literal["agent", "customer", "system"]
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=20000)
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    provider_segment_id: Optional[str] = Field(default=None, max_length=200)
    is_final: bool = True

    @model_validator(mode="after")
    def validate_timing(self) -> "TranscriptSegmentInput":
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        return self


class TranscriptIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(default="api", min_length=1, max_length=40)
    segments: list[TranscriptSegmentInput] = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def validate_unique_sequences(self) -> "TranscriptIngestRequest":
        sequences = [segment.sequence for segment in self.segments]
        if len(sequences) != len(set(sequences)):
            raise ValueError("Transcript segment sequences must be unique")
        return self


class TranscriptSegmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    call_id: UUID
    sequence: int
    speaker: str
    start_ms: int
    end_ms: int
    text: str
    confidence: Optional[float] = None
    provider_segment_id: Optional[str] = None
    is_final: bool
    source: str
    created_at: datetime
    updated_at: datetime


class TranscriptRead(BaseModel):
    call_id: UUID
    segment_count: int
    duration_ms: int
    sources: list[str] = []
    full_text: str
    segments: list[TranscriptSegmentRead] = []


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    segment_sequences: list[int] = Field(min_length=1)
    quote: str = Field(min_length=1, max_length=2000)


class AssessmentSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=200)
    confidence: float = Field(ge=0, le=1)
    evidence: list[EvidenceRef] = Field(min_length=1)


class AssessmentRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=500)
    evidence: list[EvidenceRef] = Field(min_length=1)


class AssessmentObjection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objection: str = Field(min_length=1, max_length=500)
    evidence: list[EvidenceRef] = Field(min_length=1)


class CallAssessmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal[
        "qualified",
        "interested",
        "callback_requested",
        "not_interested",
        "no_answer",
        "wrong_number",
        "opted_out",
        "needs_human",
        "unknown",
    ]
    qualification_score: int = Field(ge=0, le=100)
    signals: list[AssessmentSignal] = Field(default_factory=list)
    requirements: list[AssessmentRequirement] = Field(default_factory=list)
    objections: list[AssessmentObjection] = Field(default_factory=list)
    summary: str = Field(min_length=1, max_length=5000)
    recommended_next_action: Literal[
        "sales_follow_up",
        "schedule_callback",
        "nurture",
        "retry",
        "mark_invalid",
        "suppress",
        "human_review",
        "close",
    ]
    callback_at: Optional[datetime] = None
    requires_human_review: bool = False

    @field_validator("callback_at")
    @classmethod
    def require_timezone_for_callback(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None and value.tzinfo is None:
            raise ValueError("callback_at must include a timezone")
        return value


class CallAssessmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    call_id: UUID
    status: str
    outcome: Optional[str] = None
    qualification_score: Optional[int] = None
    confidence: float
    confidence_threshold: float
    low_confidence: bool
    signals: list[dict[str, Any]] = []
    requirements: list[dict[str, Any]] = []
    objections: list[dict[str, Any]] = []
    summary: Optional[str] = None
    recommended_next_action: Optional[str] = None
    callback_at: Optional[datetime] = None
    requires_human_review: bool
    review_decision: Optional[str] = None
    review_notes: Optional[str] = None
    reviewed_by_id: Optional[UUID] = None
    reviewed_at: Optional[datetime] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class AssessmentReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    notes: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def require_rejection_notes(self) -> "AssessmentReviewRequest":
        if self.decision == "rejected" and len(self.notes.strip()) < 3:
            raise ValueError("Rejection requires review notes")
        return self


class RetentionPurgeRead(BaseModel):
    retention_days: int
    cutoff: datetime
    calls_affected: int
    segments_deleted: int
    assessments_deleted: int

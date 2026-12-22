from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PHONE_PATTERN = r"^\+?[1-9]\d{6,14}$"


class WorkflowBranch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=120)
    operator: Literal["equals", "not_equals", "contains", "gt", "lt", "exists"]
    value: Any = None
    next_step: str = Field(min_length=1, max_length=120)


class WorkflowStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=120)
    type: Literal["message", "question", "condition", "transfer", "end"] = "question"
    text: str = Field(default="", max_length=4000)
    next_step: Optional[str] = Field(default=None, max_length=120)
    branches: list[WorkflowBranch] = Field(default_factory=list)


class WorkflowConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_step: str = Field(min_length=1, max_length=120)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=500)
    fallback_step: Optional[str] = Field(default=None, max_length=120)
    variables: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_graph(self) -> "WorkflowConfig":
        keys = [step.key for step in self.steps]
        if len(keys) != len(set(keys)):
            raise ValueError("Workflow step keys must be unique")
        key_set = set(keys)
        if self.start_step not in key_set:
            raise ValueError("start_step must reference a step")
        if self.fallback_step is not None and self.fallback_step not in key_set:
            raise ValueError("fallback_step must reference a step")
        for step in self.steps:
            if step.next_step is not None and step.next_step not in key_set:
                raise ValueError(f"step '{step.key}' next_step is missing")
            for branch in step.branches:
                if branch.next_step not in key_set:
                    raise ValueError(
                        f"step '{step.key}' branch next_step '{branch.next_step}' is missing"
                    )
        return self


class WorkflowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    config: WorkflowConfig


class WorkflowUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    config: Optional[WorkflowConfig] = None


class WorkflowVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: WorkflowConfig
    notes: Optional[str] = Field(default=None, max_length=2000)


class WorkflowPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_number: Optional[int] = Field(default=None, ge=1)
    notes: Optional[str] = Field(default=None, max_length=2000)


class WorkflowVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    workflow_id: UUID
    version_number: int
    status: str
    config: dict[str, Any]
    notes: Optional[str] = None
    published_at: Optional[datetime] = None
    published_by_id: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime


class WorkflowRead(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    description: Optional[str] = None
    status: str
    latest_version_number: int
    draft_version_number: Optional[int] = None
    published_version_number: Optional[int] = None
    draft_version: Optional[WorkflowVersionRead] = None
    published_version: Optional[WorkflowVersionRead] = None
    created_at: datetime
    updated_at: datetime


class ContactBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(default="", max_length=160)
    phone: str = Field(pattern=PHONE_PATTERN)
    email: Optional[str] = Field(default=None, max_length=255)
    company: Optional[str] = Field(default=None, max_length=200)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)
    language: str = Field(default="en", max_length=16)
    consent_status: Literal["unknown", "consented", "revoked"] = "unknown"
    consent_source: Optional[str] = Field(default=None, max_length=120)
    consent_at: Optional[datetime] = None
    source: Optional[str] = Field(default=None, max_length=80)
    attributes: dict[str, Any] = Field(default_factory=dict)


class ContactCreate(ContactBase):
    pass


class ContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: Optional[str] = Field(default=None, max_length=160)
    phone: Optional[str] = Field(default=None, pattern=PHONE_PATTERN)
    email: Optional[str] = Field(default=None, max_length=255)
    company: Optional[str] = Field(default=None, max_length=200)
    timezone: Optional[str] = Field(default=None, max_length=64)
    language: Optional[str] = Field(default=None, max_length=16)
    consent_status: Optional[Literal["unknown", "consented", "revoked"]] = None
    consent_source: Optional[str] = Field(default=None, max_length=120)
    consent_at: Optional[datetime] = None
    source: Optional[str] = Field(default=None, max_length=80)
    attributes: Optional[dict[str, Any]] = None
    status: Optional[Literal["active", "invalid", "archived"]] = None


class ContactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    full_name: str
    phone: str
    email: Optional[str] = None
    company: Optional[str] = None
    timezone: str
    language: str
    consent_status: str
    consent_source: Optional[str] = None
    consent_at: Optional[datetime] = None
    status: str
    source: Optional[str] = None
    attributes: dict[str, Any] = {}
    created_at: datetime
    updated_at: datetime


class ContactImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contacts: list[ContactCreate] = Field(min_length=1, max_length=1000)

    @field_validator("contacts")
    @classmethod
    def enforce_unique_phones(cls, value: list[ContactCreate]) -> list[ContactCreate]:
        phones = [contact.phone for contact in value]
        if len(phones) != len(set(phones)):
            raise ValueError("Imported contacts must have unique phone numbers")
        return value


class ContactImportRead(BaseModel):
    received: int
    created: int
    updated: int
    skipped: int
    contact_ids: list[UUID]


class SuppressionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(pattern=PHONE_PATTERN)
    reason: Literal["manual", "opt_out", "do_not_call", "complaint", "wrong_number"] = "manual"
    source: Optional[str] = Field(default=None, max_length=80)
    notes: Optional[str] = Field(default=None, max_length=2000)
    call_id: Optional[UUID] = None


class SuppressionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    phone: str
    reason: str
    source: Optional[str] = None
    notes: Optional[str] = None
    call_id: Optional[UUID] = None
    status: str
    created_at: datetime
    updated_at: datetime


class SuppressionCheckRead(BaseModel):
    phone: str
    suppressed: bool
    suppression_id: Optional[UUID] = None
    reason: Optional[str] = None


class CampaignCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    agent_id: UUID
    workflow_id: Optional[UUID] = None
    workflow_version_number: Optional[int] = Field(default=None, ge=1)
    provider: Optional[str] = Field(default=None, max_length=50)
    from_number: Optional[str] = Field(default=None, max_length=30)
    settings: dict[str, Any] = Field(default_factory=dict)


class CampaignUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    provider: Optional[str] = Field(default=None, max_length=50)
    from_number: Optional[str] = Field(default=None, max_length=30)
    settings: Optional[dict[str, Any]] = None


class CampaignRecipientsAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    recipients: list[ContactCreate] = Field(default_factory=list, max_length=1000)


class CampaignRecipientsAddRead(BaseModel):
    received: int
    created: int
    skipped_existing: int
    skipped_suppressed: int
    skipped_consent: int
    recipients: list["CampaignRecipientRead"] = []


class CampaignScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_start_at: Optional[datetime] = None


class CampaignRecipientRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    campaign_id: UUID
    contact_id: Optional[UUID] = None
    phone: str
    full_name: str
    status: str
    call_id: Optional[UUID] = None
    attempt_count: int
    context: dict[str, Any] = {}
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    last_attempt_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class CampaignRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    name: str
    description: Optional[str] = None
    status: str
    agent_id: UUID
    workflow_id: Optional[UUID] = None
    workflow_version_number: Optional[int] = None
    provider: Optional[str] = None
    from_number: Optional[str] = None
    scheduled_start_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    paused_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    settings: dict[str, Any] = {}
    created_at: datetime
    updated_at: datetime


CampaignRecipientsAddRead.model_rebuild()

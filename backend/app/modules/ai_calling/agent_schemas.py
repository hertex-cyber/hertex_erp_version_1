from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AgentQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=1000)
    field_type: Literal["text", "number", "boolean", "choice", "date"] = "text"
    required: bool = False
    choices: list[str] = Field(default_factory=list)
    validation: str = ""


class KnowledgeBaseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=20000)
    source: str = Field(default="", max_length=500)


class ObjectionRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objection: str = Field(min_length=1, max_length=500)
    response: str = Field(min_length=1, max_length=2000)


class HumanHandoffConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    triggers: list[str] = Field(default_factory=list)
    destination_phone: Optional[str] = Field(default=None, max_length=30)
    message: str = ""


class RecordingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    consent_message: str = ""
    retention_days: Optional[int] = Field(default=None, ge=1, le=3650)


class ComplianceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consent_required: bool = True
    allowed_countries: list[str] = Field(default_factory=list)
    calling_hours_start: str = Field(
        default="09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$"
    )
    calling_hours_end: str = Field(
        default="20:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$"
    )
    timezone: str = "Asia/Kolkata"
    suppress_optouts: bool = True
    recording_notice: str = ""


class TestCallConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    destination_phone: Optional[str] = Field(default=None, max_length=30)
    dry_run_default: bool = True
    max_duration_seconds: int = Field(default=60, ge=10, le=600)


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_name: str = ""
    identity_disclosure: str = ""
    primary_language: str = "en"
    languages: list[str] = Field(default_factory=lambda: ["en"])
    voice: str = "default"
    speech_settings: dict[str, Any] = Field(default_factory=dict)
    system_instructions: str = ""
    personality: str = "professional"
    calling_objective: str = ""
    questions: list[AgentQuestion] = Field(default_factory=list)
    required_data_fields: list[str] = Field(default_factory=list)
    branches: list[dict[str, Any]] = Field(default_factory=list)
    knowledge_base: list[KnowledgeBaseItem] = Field(default_factory=list)
    objection_handling: list[ObjectionRule] = Field(default_factory=list)
    human_handoff: HumanHandoffConfig = Field(default_factory=HumanHandoffConfig)
    max_call_duration_seconds: int = Field(default=180, ge=30, le=3600)
    silence_timeout_seconds: int = Field(default=8, ge=1, le=120)
    interruption_enabled: bool = True
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    compliance: ComplianceConfig = Field(default_factory=ComplianceConfig)
    test_call: TestCallConfig = Field(default_factory=TestCallConfig)


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    config: AgentConfig = Field(default_factory=AgentConfig)


class AgentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    config: Optional[AgentConfig] = None


class AgentVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: AgentConfig
    notes: Optional[str] = Field(default=None, max_length=2000)


class AgentPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_number: Optional[int] = Field(default=None, ge=1)
    notes: Optional[str] = Field(default=None, max_length=2000)


class AgentRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_number: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=2000)


class AgentTestCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destination_phone: str = Field(pattern=r"^\+?[1-9]\d{6,14}$")
    version_number: Optional[int] = Field(default=None, ge=1)
    dry_run: bool = True


class AgentVersionSummary(BaseModel):
    version_number: int
    status: str
    notes: Optional[str] = None
    created_at: datetime
    published_at: Optional[datetime] = None


class AgentVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    agent_id: UUID
    version_number: int
    status: str
    config: dict[str, Any]
    notes: Optional[str] = None
    published_at: Optional[datetime] = None
    published_by_id: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime


class AgentRead(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    description: Optional[str] = None
    status: str
    latest_version_number: int
    draft_version_number: Optional[int] = None
    published_version_number: Optional[int] = None
    draft_version: Optional[AgentVersionRead] = None
    published_version: Optional[AgentVersionRead] = None
    created_at: datetime
    updated_at: datetime


class AgentTestCallRead(BaseModel):
    agent_id: UUID
    version_number: int
    version_status: str
    destination_phone: str
    dry_run: bool
    status: Literal["ready"] = "ready"
    configuration_summary: dict[str, Any]

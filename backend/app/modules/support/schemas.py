from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import Field, field_validator

from app.core.schemas import ORMModel


class TicketMessageCreate(ORMModel):
    body: str = Field(min_length=1)
    is_internal: bool = False
    channel: str = "web"
    direction: str = "outbound"
    message_type: Optional[str] = None
    attachment_ids: list[UUID] = Field(default_factory=list)
    channel_message_id: Optional[UUID] = None
    external_message_id: Optional[str] = None

    @field_validator("direction")
    @classmethod
    def validate_direction(cls, value: str) -> str:
        if value not in {"inbound", "outbound"}:
            raise ValueError("direction must be inbound or outbound")
        return value


class TicketMessageRead(ORMModel):
    id: UUID
    ticket_id: UUID
    author_id: Optional[UUID] = None
    author_name: str
    body: str
    is_internal: bool
    channel: str
    direction: str = "outbound"
    message_type: str = "text"
    attachment_ids: list[UUID] = Field(default_factory=list)
    channel_message_id: Optional[UUID] = None
    external_message_id: Optional[str] = None
    created_at: datetime


class TicketBase(ORMModel):
    subject: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    customer_id: Optional[UUID] = None
    linked_lead_id: Optional[UUID] = None
    linked_contact_id: Optional[UUID] = None
    requester_name: Optional[str] = None
    requester_email: Optional[str] = None
    requester_phone: Optional[str] = None
    channel: str = "web"
    priority: str = "medium"
    status: str = "open"
    assignee_id: Optional[UUID] = None
    queue_id: Optional[UUID] = None
    sla_due_at: Optional[datetime] = None
    needs_project_work: bool = False
    tags: list[str] = Field(default_factory=list)
    required_skills: list[str] = Field(default_factory=list)


class TicketCreate(TicketBase):
    pass


class TicketUpdate(ORMModel):
    subject: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    assignee_id: Optional[UUID] = None
    queue_id: Optional[UUID] = None
    sla_due_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None
    resolution_note: Optional[str] = None
    resolution_category: Optional[str] = None
    needs_project_work: Optional[bool] = None
    tags: Optional[list[str]] = None
    required_skills: Optional[list[str]] = None
    is_active: Optional[bool] = None


class TicketRead(ORMModel):
    id: UUID
    ticket_number: str
    subject: str
    description: Optional[str] = None
    customer_id: Optional[UUID] = None
    linked_lead_id: Optional[UUID] = None
    linked_contact_id: Optional[UUID] = None
    requester_name: Optional[str] = None
    requester_email: Optional[str] = None
    requester_phone: Optional[str] = None
    channel: str
    priority: str
    status: str
    assignee_id: Optional[UUID] = None
    queue_id: Optional[UUID] = None
    sla_policy_id: Optional[UUID] = None
    sla_due_at: Optional[datetime] = None
    sla_started_at: Optional[datetime] = None
    first_response_due_at: Optional[datetime] = None
    first_response_at: Optional[datetime] = None
    first_response_breached_at: Optional[datetime] = None
    resolution_breached_at: Optional[datetime] = None
    breached_at: Optional[datetime] = None
    escalated_at: Optional[datetime] = None
    escalated_to_id: Optional[UUID] = None
    resolution_window_minutes: Optional[int] = None
    resolution_note: Optional[str] = None
    resolution_category: Optional[str] = None
    resolved_at: Optional[datetime] = None
    reopened_count: int = 0
    csat_rating: Optional[int] = None
    tags: list[str] = Field(default_factory=list)
    required_skills: list[str] = Field(default_factory=list)
    needs_project_work: bool
    project_work_item_id: Optional[UUID] = None
    is_active: bool
    created_at: datetime
    messages: list[TicketMessageRead] = []


class TicketResolveRequest(ORMModel):
    resolution_note: Optional[str] = None
    resolution_category: Optional[str] = None


class TicketReopenRequest(ORMModel):
    reason: Optional[str] = None


class TicketAssignRequest(ORMModel):
    assignee_id: Optional[UUID] = None
    queue_id: Optional[UUID] = None
    note: Optional[str] = None


class TicketEscalateRequest(ORMModel):
    reason: Optional[str] = None
    escalated_to_id: Optional[UUID] = None
    priority: Optional[str] = None


class TicketCsatRequest(ORMModel):
    rating: int = Field(ge=1, le=5)
    comment: Optional[str] = None


class TicketCsatRead(ORMModel):
    id: UUID
    ticket_id: UUID
    rating: Optional[int] = None
    comment: Optional[str] = None
    asked_at: Optional[datetime] = None
    answered_at: Optional[datetime] = None
    created_at: datetime


class TicketEventRead(ORMModel):
    id: UUID
    ticket_id: UUID
    event_type: str
    actor_id: Optional[UUID] = None
    note: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)
    at: datetime
    created_at: datetime


class TicketAttachmentCreate(ORMModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=120)
    size_bytes: int = Field(ge=1)
    storage_key: str = Field(min_length=1, max_length=500)
    scan_status: str = "safe"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class TicketAttachmentRead(ORMModel):
    id: UUID
    ticket_id: UUID
    uploaded_by_id: Optional[UUID] = None
    filename: str
    content_type: str
    size_bytes: int
    storage_key: str
    scan_status: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class SupportSlaPolicyBase(ORMModel):
    name: str = Field(min_length=1, max_length=120)
    priority: str = "medium"
    channel: str = "*"
    first_response_minutes: int = Field(default=240, ge=1)
    resolution_minutes: int = Field(default=1440, ge=1)
    business_hours_only: bool = False
    business_calendar: dict[str, Any] = Field(default_factory=dict)
    reopen_window_hours: int = Field(default=168, ge=1)
    escalation_user_id: Optional[UUID] = None
    description: Optional[str] = None


class SupportSlaPolicyCreate(SupportSlaPolicyBase):
    pass


class SupportSlaPolicyUpdate(ORMModel):
    name: Optional[str] = None
    priority: Optional[str] = None
    channel: Optional[str] = None
    first_response_minutes: Optional[int] = Field(default=None, ge=1)
    resolution_minutes: Optional[int] = Field(default=None, ge=1)
    business_hours_only: Optional[bool] = None
    business_calendar: Optional[dict[str, Any]] = None
    reopen_window_hours: Optional[int] = Field(default=None, ge=1)
    escalation_user_id: Optional[UUID] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None


class SupportSlaPolicyRead(SupportSlaPolicyBase):
    id: UUID
    is_active: bool
    created_at: datetime


class SupportQueueBase(ORMModel):
    name: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=40)
    description: Optional[str] = None
    channels: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    strategy: str = "round_robin"
    priority: int = 0

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, value: str) -> str:
        if value not in {"round_robin", "least_open", "manual"}:
            raise ValueError("strategy must be round_robin, least_open or manual")
        return value


class SupportQueueCreate(SupportQueueBase):
    pass


class SupportQueueUpdate(ORMModel):
    name: Optional[str] = None
    description: Optional[str] = None
    channels: Optional[list[str]] = None
    skills: Optional[list[str]] = None
    strategy: Optional[str] = None
    priority: Optional[int] = None
    is_active: Optional[bool] = None

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in {"round_robin", "least_open", "manual"}:
            raise ValueError("strategy must be round_robin, least_open or manual")
        return value


class SupportQueueRead(SupportQueueBase):
    id: UUID
    cursor: int = 0
    is_active: bool
    created_at: datetime


class SupportQueueMemberCreate(ORMModel):
    user_id: UUID
    skills: list[str] = Field(default_factory=list)
    is_available: bool = True
    capacity: int = Field(default=10, ge=0)


class SupportQueueMemberUpdate(ORMModel):
    skills: Optional[list[str]] = None
    is_available: Optional[bool] = None
    capacity: Optional[int] = Field(default=None, ge=0)


class SupportQueueMemberRead(ORMModel):
    id: UUID
    queue_id: UUID
    user_id: UUID
    skills: list[str] = Field(default_factory=list)
    is_available: bool
    capacity: int
    is_active: bool
    created_at: datetime


class SupportCustomer360Read(ORMModel):
    customer_id: UUID
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    total_tickets: int
    open_tickets: int
    breached_tickets: int
    csat_average: Optional[float] = None
    tickets: list[TicketRead] = []

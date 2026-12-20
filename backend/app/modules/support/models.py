from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import TenantBaseModel


class SupportSlaPolicy(TenantBaseModel):
    __tablename__ = "support_sla_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_support_sla_policies_tenant_name"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    priority: Mapped[str] = mapped_column(String(20), default="medium", nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(30), default="*", nullable=False, index=True)
    first_response_minutes: Mapped[int] = mapped_column(Integer, default=240, nullable=False)
    resolution_minutes: Mapped[int] = mapped_column(Integer, default=1440, nullable=False)
    business_hours_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    business_calendar: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reopen_window_hours: Mapped[int] = mapped_column(Integer, default=168, nullable=False)
    escalation_user_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class SupportQueue(TenantBaseModel):
    __tablename__ = "support_queues"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_support_queues_tenant_code"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    channels: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    skills: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    strategy: Mapped[str] = mapped_column(String(30), default="round_robin", nullable=False)
    cursor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    members: Mapped[list["SupportQueueMember"]] = relationship(
        back_populates="queue", lazy="selectin", cascade="all, delete-orphan"
    )


class SupportQueueMember(TenantBaseModel):
    __tablename__ = "support_queue_members"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "queue_id", "user_id", name="uq_support_queue_members_tenant_queue_user"
        ),
    )

    queue_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("support_queues.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skills: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    capacity: Mapped[int] = mapped_column(Integer, default=10, nullable=False)

    queue: Mapped[SupportQueue] = relationship(back_populates="members")


class Ticket(TenantBaseModel):
    __tablename__ = "support_tickets"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "ticket_number",
            name="uq_support_tickets_tenant_number",
        ),
    )

    ticket_number: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requester_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    requester_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    requester_phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(30), default="web", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="medium", index=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    assignee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    queue_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("support_queues.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sla_policy_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("support_sla_policies.id", ondelete="SET NULL"), nullable=True
    )
    sla_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    sla_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_response_due_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    first_response_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_response_breached_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolution_breached_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    breached_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    escalated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_to_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_window_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    resolution_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolution_category: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reopened_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    csat_rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tags: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    required_skills: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    needs_project_work: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    project_work_item_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("project_tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )

    messages: Mapped[list["TicketMessage"]] = relationship(
        back_populates="ticket", lazy="selectin", cascade="all, delete-orphan"
    )


class TicketMessage(TenantBaseModel):
    __tablename__ = "support_ticket_messages"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "channel_message_id",
            name="uq_support_ticket_messages_tenant_channel_message",
        ),
    )

    ticket_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author_name: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=False)
    channel: Mapped[str] = mapped_column(String(30), default="web")
    direction: Mapped[str] = mapped_column(String(20), default="outbound", nullable=False)
    message_type: Mapped[str] = mapped_column(String(20), default="text", nullable=False)
    attachment_ids: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    channel_message_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("channel_messages.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    external_message_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)

    ticket: Mapped[Ticket] = relationship(back_populates="messages")


class SupportTicketEvent(TenantBaseModel):
    __tablename__ = "support_ticket_events"

    ticket_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    actor_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class SupportCsat(TenantBaseModel):
    __tablename__ = "support_csat"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ticket_id", name="uq_support_csat_tenant_ticket"),
    )

    ticket_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    asked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class SupportAttachment(TenantBaseModel):
    __tablename__ = "support_attachments"

    ticket_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    uploaded_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    scan_status: Mapped[str] = mapped_column(String(20), default="safe", nullable=False, index=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

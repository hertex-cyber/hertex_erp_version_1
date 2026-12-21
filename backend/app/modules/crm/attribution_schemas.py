from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import ORMModel


class CampaignSpendCreate(BaseModel):
    campaign_ref: str = Field(min_length=1, max_length=160)
    campaign_id: Optional[UUID] = None
    adset_ref: Optional[str] = Field(default=None, max_length=160)
    ad_ref: Optional[str] = Field(default=None, max_length=160)
    creative_ref: Optional[str] = Field(default=None, max_length=160)
    provider: str = Field(default="manual", max_length=40)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    period_start: date
    period_end: date
    amount: Decimal = Field(ge=0)
    idempotency_key: str = Field(min_length=1, max_length=160)


class CampaignSpendRead(ORMModel):
    id: UUID
    campaign_id: Optional[UUID]
    campaign_ref: str
    adset_ref: Optional[str]
    ad_ref: Optional[str]
    creative_ref: Optional[str]
    provider: str
    currency: str
    period_start: date
    period_end: date
    amount: Decimal
    idempotency_key: str
    created_at: datetime


class AttributionConversionCreate(BaseModel):
    lead_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    customer_id: Optional[UUID] = None
    order_id: Optional[UUID] = None
    invoice_id: Optional[UUID] = None
    event_type: str = Field(min_length=1, max_length=40)
    occurred_at: Optional[datetime] = None
    amount: Decimal = Field(default=Decimal("0"), ge=0)
    gross_profit: Optional[Decimal] = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    idempotency_key: str = Field(min_length=1, max_length=160)


class AttributionConversionRead(ORMModel):
    id: UUID
    lead_id: Optional[UUID]
    deal_id: Optional[UUID]
    customer_id: Optional[UUID]
    order_id: Optional[UUID]
    invoice_id: Optional[UUID]
    event_type: str
    occurred_at: datetime
    amount: Decimal
    gross_profit: Decimal
    currency: str
    idempotency_key: str
    created_at: datetime

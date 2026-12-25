import math
import re
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.crud import build_crud_router
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, ValidationError
from app.core.schemas import Page
from app.db.session import get_db
from app.modules.identity.models import User
from app.modules.integrations.whatsapp_service import sync_templates_from_meta, resolve_account as resolve_whatsapp_account
from app.modules.marketing.models import (
    Campaign,
    CampaignRecipient,
    CampaignSend,
    MarketingSuppression,
    MarketingTemplate,
    MarketingTemplateVersion,
    Segment,
)
from app.modules.marketing.schemas import (
    CampaignCreate,
    CampaignTestSendRequest,
    CampaignLaunchResponse,
    CampaignPreviewRead,
    CampaignProcessResponse,
    CampaignRead,
    CampaignRecipientRead,
    CampaignReportRead,
    CampaignSendCreate,
    CampaignSendRead,
    CampaignSendUpdate,
    CampaignUpdate,
    MarketingConversionCreate,
    MarketingConversionRead,
    MarketingSuppressionCreate,
    MarketingSuppressionRead,
    MarketingSuppressionUpdate,
    MarketingTemplateApproveRequest,
    MarketingTemplateCreate,
    MarketingTemplateRead,
    MarketingTemplateRejectRequest,
    MarketingTemplateUpdate,
    MarketingTemplateVersionCreate,
    MarketingTemplateVersionRead,
    MarketingUnsubscribeResponse,
    MarketingWebhookRequest,
    MarketingWebhookResponse,
    SegmentCreate,
    SegmentPreviewRead,
    SegmentRead,
    SegmentUpdate,
)
from app.modules.marketing.service import (
    _extract_template_variables,
    _validate_template_content,
    after_suppression_create,
    approve_template_version,
    campaign_approve,
    campaign_launch,
    campaign_test_send,
    campaign_pause,
    campaign_report,
    campaign_resume,
    create_conversion,
    create_template,
    create_template_version,
    get_campaign_scoped,
    get_segment_scoped,
    get_template_scoped,
    get_template_version_scoped,
    normalize_suppression_data,
    preview_campaign,
    preview_segment,
    process_campaign,
    process_marketing_webhook,
    reject_template_version,
    replay_recipient,
    submit_template_version,
    unsubscribe_by_token,
    validate_campaign_data,
    validate_segment_filters,
    verify_marketing_signature,
)

router = APIRouter(prefix="/marketing")


def _include(**kwargs):
    child, _ = build_crud_router(module="marketing", **kwargs)
    router.include_router(child)


def _segment_before_write(data: dict) -> dict:
    if "filters" in data and data["filters"] is not None:
        validate_segment_filters(data["filters"])
    return data


async def _segment_after_update(db, user, obj, data, request):
    if "filters" in data:
        obj.version = (obj.version or 1) + 1
        await db.commit()
        await db.refresh(obj)


def _campaign_before_write(data: dict) -> dict:
    return validate_campaign_data(data)


async def _campaign_update_guard(db, user, item_id, data: dict) -> None:
    campaign = await get_campaign_scoped(db, user, UUID(str(item_id)))
    if data.get("status") in {"approved", "running", "paused", "completed"}:
        raise ConflictError("Use campaign workflow endpoints to change execution status")
    execution_fields = {
        "channel",
        "segment_id",
        "template_id",
        "template_version_id",
        "batch_size",
        "rate_limit_per_minute",
        "max_attempts",
        "retry_backoff_seconds",
        "quiet_hours",
        "channel_window",
    }
    if campaign.status in {"approved", "running", "paused", "completed"}:
        changed = execution_fields.intersection(data)
        if changed:
            raise ConflictError(
                "Campaign execution configuration cannot change after approval; "
                f"locked fields: {', '.join(sorted(changed))}"
            )


_include(
    model=Campaign,
    read_schema=CampaignRead,
    create_schema=CampaignCreate,
    update_schema=CampaignUpdate,
    prefix="/campaigns",
    tags=["Marketing · Campaigns"],
    permission_prefix="marketing.campaign",
    entity="Campaign",
    search_fields=("name", "goal", "description"),
    filter_fields=("channel", "status", "segment_id", "template_id"),
    before_write=_campaign_before_write,
    update_guard=_campaign_update_guard,
)

_include(
    model=Segment,
    read_schema=SegmentRead,
    create_schema=SegmentCreate,
    update_schema=SegmentUpdate,
    prefix="/segments",
    tags=["Marketing · Segments"],
    permission_prefix="marketing.segment",
    entity="Segment",
    search_fields=("name", "description"),
    before_write=_segment_before_write,
    after_update=_segment_after_update,
)

_include(
    model=CampaignSend,
    read_schema=CampaignSendRead,
    create_schema=CampaignSendCreate,
    update_schema=CampaignSendUpdate,
    prefix="/sends",
    tags=["Marketing · Sends"],
    permission_prefix="marketing.campaignsend",
    entity="CampaignSend",
    search_fields=(),
    filter_fields=("campaign_id", "segment_id", "status", "channel"),
    soft_delete=False,
)

_include(
    model=MarketingSuppression,
    read_schema=MarketingSuppressionRead,
    create_schema=MarketingSuppressionCreate,
    update_schema=MarketingSuppressionUpdate,
    prefix="/suppressions",
    tags=["Marketing · Suppressions"],
    permission_prefix="marketing.suppression",
    entity="MarketingSuppression",
    search_fields=("address", "reason", "source"),
    filter_fields=("channel", "reason"),
    before_write=normalize_suppression_data,
    after_create=after_suppression_create,
    after_update=after_suppression_create,
)


async def _template_payload(
    db: AsyncSession, template: MarketingTemplate, version: MarketingTemplateVersion | None = None
) -> dict:
    if version is None:
        version = await db.scalar(
            select(MarketingTemplateVersion)
            .where(
                MarketingTemplateVersion.template_id == template.id,
                MarketingTemplateVersion.version == (template.current_version or 1),
            )
            .limit(1)
        )
    data = MarketingTemplateRead.model_validate(template).model_dump()
    data["latest_version"] = (
        MarketingTemplateVersionRead.model_validate(version).model_dump()
        if version is not None
        else None
    )
    return data


@router.get(
    "/segments/{segment_id}/preview",
    response_model=SegmentPreviewRead,
    dependencies=[Depends(require_permissions("marketing.segment.read"))],
)
async def preview_segment_endpoint(
    segment_id: UUID,
    channel: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    at: str | None = Query(None),
    user: User = Depends(require_permissions("marketing.segment.read")),
    db: AsyncSession = Depends(get_db),
):
    segment = await get_segment_scoped(db, user, segment_id)
    now = None
    if at:
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError("at must be an ISO datetime") from exc
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    return await preview_segment(
        db,
        segment.tenant_id,
        segment,
        channel=channel,
        now=now,
        limit=limit,
    )


@router.get(
    "/segments/{segment_id}/count",
    dependencies=[Depends(require_permissions("marketing.segment.read"))],
)
async def count_segment_endpoint(
    segment_id: UUID,
    channel: str | None = Query(None),
    user: User = Depends(require_permissions("marketing.segment.read")),
    db: AsyncSession = Depends(get_db),
):
    segment = await get_segment_scoped(db, user, segment_id)
    preview = await preview_segment(db, segment.tenant_id, segment, channel=channel, limit=1)
    return {
        "segment_id": segment.id,
        "segment_version": preview["segment_version"],
        "entity": preview["entity"],
        "channel": preview["channel"],
        "total": preview["total"],
        "eligible": preview["eligible"],
        "excluded": preview["excluded"],
    }


@router.get(
    "/campaigns/{campaign_id}/preview",
    response_model=CampaignPreviewRead,
    dependencies=[Depends(require_permissions("marketing.campaign.read"))],
)
async def preview_campaign_endpoint(
    campaign_id: UUID,
    user: User = Depends(require_permissions("marketing.campaign.read")),
    db: AsyncSession = Depends(get_db),
):
    result = await preview_campaign(db, user, campaign_id)
    await db.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/approve",
    response_model=CampaignRead,
    dependencies=[Depends(require_permissions("marketing.campaign.approve"))],
)
async def approve_campaign_endpoint(
    campaign_id: UUID,
    user: User = Depends(require_permissions("marketing.campaign.approve")),
    db: AsyncSession = Depends(get_db),
):
    campaign = await campaign_approve(db, user, campaign_id)
    await db.commit()
    await db.refresh(campaign)
    return campaign


@router.post(
    "/campaigns/{campaign_id}/launch",
    response_model=CampaignLaunchResponse,
    dependencies=[Depends(require_permissions("marketing.campaign.launch"))],
)
async def launch_campaign_endpoint(
    campaign_id: UUID,
    at: str | None = Query(None),
    user: User = Depends(require_permissions("marketing.campaign.launch")),
    db: AsyncSession = Depends(get_db),
):
    now = None
    if at:
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError("at must be an ISO datetime") from exc
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    result = await campaign_launch(db, user, campaign_id, now=now)
    await db.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/pause",
    response_model=CampaignRead,
    dependencies=[Depends(require_permissions("marketing.campaign.pause"))],
)
async def pause_campaign_endpoint(
    campaign_id: UUID,
    user: User = Depends(require_permissions("marketing.campaign.pause")),
    db: AsyncSession = Depends(get_db),
):
    campaign = await campaign_pause(db, user, campaign_id)
    await db.commit()
    await db.refresh(campaign)
    return campaign


@router.post(
    "/campaigns/{campaign_id}/resume",
    response_model=CampaignRead,
    dependencies=[Depends(require_permissions("marketing.campaign.resume"))],
)
async def resume_campaign_endpoint(
    campaign_id: UUID,
    user: User = Depends(require_permissions("marketing.campaign.resume")),
    db: AsyncSession = Depends(get_db),
):
    campaign = await campaign_resume(db, user, campaign_id)
    await db.commit()
    await db.refresh(campaign)
    return campaign


@router.post(
    "/campaigns/{campaign_id}/process",
    response_model=CampaignProcessResponse,
    dependencies=[Depends(require_permissions("marketing.campaign.process"))],
)
async def process_campaign_endpoint(
    campaign_id: UUID,
    at: str | None = Query(None),
    limit: int | None = Query(None, ge=1, le=10000),
    user: User = Depends(require_permissions("marketing.campaign.process")),
    db: AsyncSession = Depends(get_db),
):
    now = None
    if at:
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError("at must be an ISO datetime") from exc
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    result = await process_campaign(db, user, campaign_id, now=now, limit=limit)
    await db.commit()
    return result


@router.get(
    "/campaigns/{campaign_id}/recipients",
    response_model=Page[CampaignRecipientRead],
    dependencies=[Depends(require_permissions("marketing.recipient.read"))],
)
async def list_campaign_recipients_endpoint(
    campaign_id: UUID,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    status: str | None = Query(None),
    recipient_type: str | None = Query(None),
    user: User = Depends(require_permissions("marketing.recipient.read")),
    db: AsyncSession = Depends(get_db),
):
    campaign = await get_campaign_scoped(db, user, campaign_id)
    stmt = select(CampaignRecipient).where(
        CampaignRecipient.tenant_id == campaign.tenant_id,
        CampaignRecipient.campaign_id == campaign.id,
    )
    count_stmt = select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.tenant_id == campaign.tenant_id,
        CampaignRecipient.campaign_id == campaign.id,
    )
    if status:
        stmt = stmt.where(CampaignRecipient.status == status)
        count_stmt = count_stmt.where(CampaignRecipient.status == status)
    if recipient_type:
        stmt = stmt.where(CampaignRecipient.recipient_type == recipient_type)
        count_stmt = count_stmt.where(CampaignRecipient.recipient_type == recipient_type)
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (
            await db.scalars(
                stmt.order_by(CampaignRecipient.created_at.asc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


@router.post(
    "/recipients/{recipient_id}/replay",
    response_model=CampaignRecipientRead,
    dependencies=[Depends(require_permissions("marketing.campaign.replay"))],
)
async def replay_recipient_endpoint(
    recipient_id: UUID,
    user: User = Depends(require_permissions("marketing.campaign.replay")),
    db: AsyncSession = Depends(get_db),
):
    recipient = await replay_recipient(db, user, recipient_id)
    await db.commit()
    await db.refresh(recipient)
    return recipient


@router.get(
    "/campaigns/{campaign_id}/report",
    response_model=CampaignReportRead,
    dependencies=[Depends(require_permissions("marketing.report.read"))],
)
async def campaign_report_endpoint(
    campaign_id: UUID,
    user: User = Depends(require_permissions("marketing.report.read")),
    db: AsyncSession = Depends(get_db),
):
    report = await campaign_report(db, user, campaign_id)
    report["sends"] = [
        CampaignSendRead.model_validate(send).model_dump() for send in report["sends"]
    ]
    return report


@router.get(
    "/templates",
    response_model=Page[MarketingTemplateRead],
    dependencies=[Depends(require_permissions("marketing.template.read"))],
)
async def list_templates_endpoint(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    channel: str | None = Query(None),
    q: str | None = Query(None),
    user: User = Depends(require_permissions("marketing.template.read")),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(MarketingTemplate).where(MarketingTemplate.is_active.is_(True))
    count_stmt = select(func.count(MarketingTemplate.id)).where(
        MarketingTemplate.is_active.is_(True)
    )
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(MarketingTemplate.tenant_id == user.tenant_id)
        count_stmt = count_stmt.where(MarketingTemplate.tenant_id == user.tenant_id)
    if channel:
        stmt = stmt.where(MarketingTemplate.channel == channel)
        count_stmt = count_stmt.where(MarketingTemplate.channel == channel)
    if q:
        stmt = stmt.where(MarketingTemplate.name.ilike(f"%{q}%"))
        count_stmt = count_stmt.where(MarketingTemplate.name.ilike(f"%{q}%"))
    total = int((await db.scalar(count_stmt)) or 0)
    templates = list(
        (
            await db.scalars(
                stmt.order_by(MarketingTemplate.created_at.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    items = [await _template_payload(db, template) for template in templates]
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


@router.post(
    "/templates",
    response_model=MarketingTemplateRead,
    status_code=201,
    dependencies=[Depends(require_permissions("marketing.template.create"))],
)
async def create_template_endpoint(
    payload: MarketingTemplateCreate,
    request: Request,
    user: User = Depends(require_permissions("marketing.template.create")),
    db: AsyncSession = Depends(get_db),
):
    try:
        template, version = await create_template(db, user, payload)
        await record_audit(
            db,
            user=user,
            action="create",
            module="marketing",
            entity="MarketingTemplate",
            entity_id=template.id,
            changes=payload.model_dump(mode="json"),
            request=request,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Template name conflicts with an existing template") from exc
    await db.refresh(template)
    await db.refresh(version)
    return await _template_payload(db, template, version)


@router.get(
    "/templates/{template_id}",
    response_model=MarketingTemplateRead,
    dependencies=[Depends(require_permissions("marketing.template.read"))],
)
async def get_template_endpoint(
    template_id: UUID,
    user: User = Depends(require_permissions("marketing.template.read")),
    db: AsyncSession = Depends(get_db),
):
    template = await get_template_scoped(db, user, template_id)
    return await _template_payload(db, template)


@router.patch(
    "/templates/{template_id}",
    response_model=MarketingTemplateRead,
    dependencies=[Depends(require_permissions("marketing.template.update"))],
)
async def update_template_endpoint(
    template_id: UUID,
    payload: MarketingTemplateUpdate,
    user: User = Depends(require_permissions("marketing.template.update")),
    db: AsyncSession = Depends(get_db),
):
    template = await get_template_scoped(db, user, template_id)
    latest = await db.scalar(
        select(MarketingTemplateVersion)
        .where(
            MarketingTemplateVersion.template_id == template.id,
            MarketingTemplateVersion.version == (template.current_version or 1),
        )
        .limit(1)
    )
    fields = payload.model_dump(exclude_unset=True)
    if "name" in fields and fields["name"]:
        template.name = fields["name"].strip()
    if "description" in fields:
        template.description = fields["description"]
    if "is_active" in fields:
        template.is_active = fields["is_active"]
    new_version: MarketingTemplateVersion | None = None
    content_changed = bool({"body", "subject", "language", "channel"}.intersection(fields))
    if content_changed:
        channel = (fields.get("channel") or template.channel).strip().lower()
        language = (fields.get("language") or template.language or "en").strip()
        body = fields.get("body") if fields.get("body") is not None else (latest.body if latest else "")
        subject = fields.get("subject") if "subject" in fields else (latest.subject if latest else None)
        errors = _validate_template_content(channel, language, subject, body)
        if errors:
            raise ValidationError("Invalid template content", extra=errors)
        variables = _extract_template_variables(subject, body)
        version_number = (template.current_version or 1) + 1
        new_version = MarketingTemplateVersion(
            tenant_id=template.tenant_id,
            created_by_id=user.id,
            template_id=template.id,
            version=version_number,
            language=language,
            subject=subject,
            body=body,
            variables=variables,
            status="draft",
            provider_status="pending",
            provider_template_name=fields.get("provider_template_name")
            or (latest.provider_template_name if latest else None),
            provider_category=fields.get("provider_category")
            or (latest.provider_category if latest else "marketing"),
            provider_components=fields.get("provider_components")
            or ([] if latest is None else latest.provider_components),
            parameter_mapping=fields.get("parameter_mapping")
            or ({} if latest is None else latest.parameter_mapping),
        )
        if channel == "whatsapp":
            from app.modules.integrations.whatsapp_service import compile_template_version

            new_version.provider_components, new_version.parameter_mapping = compile_template_version(
                template, new_version
            )
        db.add(new_version)
        template.channel = channel
        template.language = language
        template.current_version = version_number
        template.status = "draft"
    elif latest is not None and (
        fields.get("provider_template_name")
        or fields.get("provider_category")
        or fields.get("provider_components")
        or fields.get("parameter_mapping")
    ):
        if fields.get("provider_template_name"):
            latest.provider_template_name = fields["provider_template_name"]
        if fields.get("provider_category"):
            latest.provider_category = fields["provider_category"]
        if fields.get("provider_components") is not None:
            latest.provider_components = fields["provider_components"]
        if fields.get("parameter_mapping") is not None:
            mapping = fields["parameter_mapping"] or {}
            latest.parameter_mapping = mapping
            body_mapping = list(mapping.get("body") or [])
            if body_mapping and latest.body:
                latest.body = re.sub(
                    r"\{\{\s*param_(\d+)\s*\}\}",
                    lambda match: (
                        "{{" + body_mapping[int(match.group(1)) - 1] + "}}"
                        if 1 <= int(match.group(1)) <= len(body_mapping)
                        else match.group(0)
                    ),
                    latest.body,
                )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Template conflicts with an existing record") from exc
    await db.refresh(template)
    return await _template_payload(db, template, new_version)


@router.get(
    "/templates/{template_id}/versions",
    response_model=list[MarketingTemplateVersionRead],
    dependencies=[Depends(require_permissions("marketing.template.read"))],
)
async def list_template_versions_endpoint(
    template_id: UUID,
    user: User = Depends(require_permissions("marketing.template.read")),
    db: AsyncSession = Depends(get_db),
):
    template = await get_template_scoped(db, user, template_id)
    versions = list(
        (
            await db.scalars(
                select(MarketingTemplateVersion)
                .where(MarketingTemplateVersion.template_id == template.id)
                .order_by(MarketingTemplateVersion.version.asc())
            )
        ).all()
    )
    return versions


@router.post(
    "/templates/{template_id}/versions",
    response_model=MarketingTemplateVersionRead,
    status_code=201,
    dependencies=[Depends(require_permissions("marketing.template.update"))],
)
async def create_template_version_endpoint(
    template_id: UUID,
    payload: MarketingTemplateVersionCreate,
    user: User = Depends(require_permissions("marketing.template.update")),
    db: AsyncSession = Depends(get_db),
):
    version = await create_template_version(db, user, template_id, payload)
    await db.commit()
    await db.refresh(version)
    return version


@router.post(
    "/templates/{template_id}/versions/{version_id}/submit",
    response_model=MarketingTemplateVersionRead,
    dependencies=[Depends(require_permissions("marketing.template.update"))],
)
async def submit_template_version_endpoint(
    template_id: UUID,
    version_id: UUID,
    user: User = Depends(require_permissions("marketing.template.update")),
    db: AsyncSession = Depends(get_db),
):
    version = await submit_template_version(db, user, template_id, version_id)
    await db.commit()
    await db.refresh(version)
    return version


@router.post(
    "/templates/{template_id}/versions/{version_id}/approve",
    response_model=MarketingTemplateVersionRead,
    dependencies=[Depends(require_permissions("marketing.template.approve"))],
)
async def approve_template_version_endpoint(
    template_id: UUID,
    version_id: UUID,
    payload: MarketingTemplateApproveRequest | None = None,
    user: User = Depends(require_permissions("marketing.template.approve")),
    db: AsyncSession = Depends(get_db),
):
    version = await approve_template_version(
        db,
        user,
        template_id,
        version_id,
        payload or MarketingTemplateApproveRequest(),
    )
    await db.commit()
    await db.refresh(version)
    return version


@router.post(
    "/templates/{template_id}/versions/{version_id}/reject",
    response_model=MarketingTemplateVersionRead,
    dependencies=[Depends(require_permissions("marketing.template.approve"))],
)
async def reject_template_version_endpoint(
    template_id: UUID,
    version_id: UUID,
    payload: MarketingTemplateRejectRequest | None = None,
    user: User = Depends(require_permissions("marketing.template.approve")),
    db: AsyncSession = Depends(get_db),
):
    version = await reject_template_version(
        db,
        user,
        template_id,
        version_id,
        payload or MarketingTemplateRejectRequest(),
    )
    await db.commit()
    await db.refresh(version)
    return version


@router.post(
    "/templates/{template_id}/versions/{version_id}/sync",
    response_model=MarketingTemplateVersionRead,
    dependencies=[Depends(require_permissions("marketing.template.sync"))],
)
async def sync_template_version_endpoint(
    template_id: UUID,
    version_id: UUID,
    user: User = Depends(require_permissions("marketing.template.sync")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.whatsapp_service import sync_templates_from_meta

    version = await get_template_version_scoped(db, user, template_id, version_id)
    template = await get_template_scoped(db, user, template_id)
    version_id_value = version.id
    if template.channel == "whatsapp":
        account = await resolve_whatsapp_account(db, template.tenant_id)
        if account is None:
            raise ValidationError("Connect a WhatsApp Business account before syncing templates")
        await sync_templates_from_meta(db, user, account)
    await db.commit()
    refreshed = await get_template_version_scoped(db, user, template_id, version_id_value)
    return refreshed


@router.post(
    "/whatsapp/templates/sync",
    dependencies=[Depends(require_permissions("marketing.template.sync"))],
)
async def sync_whatsapp_templates_endpoint(
    account_id: UUID | None = Query(None),
    user: User = Depends(require_permissions("marketing.template.sync")),
    db: AsyncSession = Depends(get_db),
):
    account = await resolve_whatsapp_account(db, user.tenant_id, account_id)
    if account is None:
        raise ValidationError("Connect a WhatsApp Business account before syncing templates")
    result = await sync_templates_from_meta(db, user, account)
    await record_audit(
        db,
        user=user,
        action="sync",
        module="marketing",
        entity="WhatsAppTemplate",
        changes={"account_id": str(account.id), **result},
    )
    await db.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/test-send",
    dependencies=[Depends(require_permissions("marketing.campaign.test_send"))],
)
async def test_send_campaign_endpoint(
    campaign_id: UUID,
    payload: CampaignTestSendRequest,
    user: User = Depends(require_permissions("marketing.campaign.test_send")),
    db: AsyncSession = Depends(get_db),
):
    result = await campaign_test_send(
        db,
        user,
        campaign_id,
        recipient_type=payload.recipient_type,
        recipient_id=payload.recipient_id,
        variables=payload.variables,
    )
    await db.commit()
    return result


@router.get(
    "/unsubscribe/{token}",
    response_model=MarketingUnsubscribeResponse,
    tags=["Marketing · Public"],
)
async def unsubscribe_endpoint(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    result = await unsubscribe_by_token(db, token)
    await db.commit()
    return result


@router.post(
    "/conversions",
    response_model=MarketingConversionRead,
    dependencies=[Depends(require_permissions("marketing.campaign.update"))],
)
async def create_conversion_endpoint(
    payload: MarketingConversionCreate,
    user: User = Depends(require_permissions("marketing.campaign.update")),
    db: AsyncSession = Depends(get_db),
):
    result = await create_conversion(db, user, payload)
    await db.commit()
    return result


@router.post(
    "/webhooks/{provider}",
    response_model=MarketingWebhookResponse,
    tags=["Marketing · Webhooks"],
)
async def marketing_webhook_endpoint(
    provider: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    raw = await request.body()
    signature = request.headers.get("x-marketing-signature") or request.headers.get(
        "x-webhook-signature"
    )
    if not verify_marketing_signature(raw, signature):
        from app.core.exceptions import ForbiddenError

        raise ForbiddenError("Invalid marketing webhook signature")
    try:
        payload = MarketingWebhookRequest.model_validate_json(raw or b"{}")
    except Exception as exc:
        raise ValidationError("Invalid webhook payload") from exc
    result = await process_marketing_webhook(db, provider, payload)
    await db.commit()
    return result

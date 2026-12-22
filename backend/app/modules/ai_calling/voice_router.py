from urllib.parse import parse_qsl
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling.voice_runtime import (
    inbound_voice_webhook,
    outbound_voice_webhook,
    stream_status_webhook,
    voice_stream,
)

router = APIRouter(tags=["AI Calling · Voice Runtime"])
MAX_VOICE_WEBHOOK_BODY_BYTES = 64 * 1024


async def _form_items(request: Request) -> list[tuple[str, str]]:
    if not request.headers.get("content-type", "").startswith(
        "application/x-www-form-urlencoded"
    ):
        raise HTTPException(status_code=415, detail="Expected a URL-encoded Twilio webhook")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_VOICE_WEBHOOK_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Voice webhook form is too large")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid webhook content length") from exc
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_VOICE_WEBHOOK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Voice webhook form is too large")
        body.extend(chunk)
    try:
        items = parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=True,
            max_num_fields=100,
            errors="strict",
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid voice webhook form") from exc
    if len({key for key, _ in items}) != len(items):
        raise HTTPException(status_code=400, detail="Invalid voice webhook form")
    return items


@router.post("/voice/inbound", include_in_schema=False)
async def inbound_voice_endpoint(
    request: Request,
    connection_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        twiml = await inbound_voice_webhook(
            request, db, connection_id, await _form_items(request)
        )
    except HTTPException:
        raise
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail="Invalid voice webhook") from exc
    return Response(content=twiml, media_type="application/xml")


@router.post("/voice/outbound", include_in_schema=False)
async def outbound_voice_endpoint(
    request: Request,
    connection_id: UUID = Query(...),
    call_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        twiml = await outbound_voice_webhook(
            request, db, connection_id, call_id, await _form_items(request)
        )
    except HTTPException:
        raise
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail="Invalid voice webhook") from exc
    return Response(content=twiml, media_type="application/xml")


@router.post("/voice/stream-status", include_in_schema=False)
async def stream_status_endpoint(
    request: Request,
    connection_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await stream_status_webhook(
        request, db, connection_id, await _form_items(request)
    )
    return Response(status_code=204)


@router.websocket("/voice/stream")
async def voice_stream_endpoint(
    websocket: WebSocket,
    db: AsyncSession = Depends(get_db),
) -> None:
    await voice_stream(websocket, db)

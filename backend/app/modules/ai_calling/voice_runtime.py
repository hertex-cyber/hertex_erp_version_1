import asyncio
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ValidationError
from app.modules.ai_calling.models import (
    CallingAgent,
    CallingAgentVersion,
    CallingCall,
    CallingCallStateEvent,
    CallingProviderConnection,
    CallingTranscriptSegment,
)
from app.modules.ai_calling.provider_service import (
    _validate_twilio_urls,
    decrypt_credentials,
    voice_runtime_platform_ready,
)
from app.modules.ai_calling.providers_twilio import TwilioProvider
from app.modules.ai_calling.voice_credentials import resolve_gemini_api_key

MAX_START_MESSAGE_BYTES = 16_384
MAX_TRANSCRIPT_CHARS = 20_000
MAX_TRANSCRIPT_SEGMENTS = 500
SESSION_SEMAPHORE = asyncio.Semaphore(
    max(1, min(settings.AI_CALLING_VOICE_MAX_SESSIONS, 200))
)
_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635
_GEMINI_WEBSOCKET_LOGGER = logging.Logger("ai_calling.gemini.websocket")
_GEMINI_WEBSOCKET_LOGGER.disabled = True
_LOGGER = logging.getLogger(__name__)
_LOCAL_VOICE_LEASES: dict[str, str] = {}
_LOCAL_VOICE_LOCK = asyncio.Lock()


def _production_public_https(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." in host
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_unspecified
    )


def _trusted_request_url(request: Request, connection: CallingProviderConnection) -> str:
    base = str((connection.config or {}).get("webhook_base_url") or "").strip()
    parsed_base = urlparse(base)
    if settings.ENVIRONMENT == "production" and not _production_public_https(base):
        raise HTTPException(status_code=503, detail="Voice webhook URL is not production-ready")
    if (
        not parsed_base.scheme
        or not parsed_base.netloc
        or parsed_base.path not in {"", "/"}
        or parsed_base.query
        or parsed_base.fragment
    ):
        raise HTTPException(status_code=503, detail="Voice webhook URL is not configured")
    query = request.url.query
    return f"{parsed_base.scheme}://{parsed_base.netloc}{request.url.path}" + (
        f"?{query}" if query else ""
    )


def _form_params(form: list[tuple[str, str]]) -> dict[str, str]:
    if len(form) > 100 or len({key for key, _ in form}) != len(form):
        raise HTTPException(status_code=400, detail="Invalid voice webhook form")
    if any(len(str(k)) > 100 or len(str(v)) > 4000 for k, v in form):
        raise HTTPException(status_code=413, detail="Voice webhook form is too large")
    return {str(key): str(value) for key, value in form}


def _verify_twilio_form(
    request: Request,
    connection: CallingProviderConnection,
    form: list[tuple[str, str]],
) -> dict[str, str]:
    credentials = decrypt_credentials(connection)
    token = str(credentials.get("auth_token") or "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="Twilio connection is incomplete")
    params = _form_params(form)
    provided = request.headers.get("x-twilio-signature", "")
    expected = TwilioProvider._signature(
        token, _trusted_request_url(request, connection), params
    )
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    account_sid = str(credentials.get("account_sid") or "").strip()
    if params.get("AccountSid") != account_sid:
        raise HTTPException(status_code=403, detail="Twilio account mismatch")
    return params


def _stream_token(
    connection: CallingProviderConnection,
    *,
    call_id: UUID,
    provider_call_id: str,
    expires_at: int,
) -> str:
    token = str(decrypt_credentials(connection).get("auth_token") or "").strip()
    claims = f"{connection.id}|{call_id}|{provider_call_id}|{expires_at}"
    signature = hmac.new(token.encode(), claims.encode(), hashlib.sha256).hexdigest()
    return f"{expires_at}.{signature}"


def _valid_stream_token(
    connection: CallingProviderConnection,
    *,
    call_id: UUID,
    provider_call_id: str,
    token: str,
) -> bool:
    try:
        expiry_text, provided = token.split(".", 1)
        expires_at = int(expiry_text)
    except (ValueError, AttributeError):
        return False
    now = int(time.time())
    if expires_at < now or expires_at > now + 600:
        return False
    expected_token = _stream_token(
        connection,
        call_id=call_id,
        provider_call_id=provider_call_id,
        expires_at=expires_at,
    )
    return hmac.compare_digest(token, expected_token)


def _twiml_stream(
    *,
    connection_id: UUID,
    call_id: UUID,
    provider_call_id: str,
    token: str,
    base_url: str,
) -> str:
    from xml.sax.saxutils import escape

    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    stream_url = (
        f"{scheme}://{parsed.netloc}{settings.API_V1_STR.rstrip('/')}"
        "/ai-calling/voice/stream"
    )
    status_callback = (
        f"{parsed.scheme}://{parsed.netloc}{settings.API_V1_STR.rstrip('/')}"
        f"/ai-calling/voice/stream-status?connection_id={connection_id}"
    )
    values = {
        "call_id": str(call_id),
        "connection_id": str(connection_id),
        "provider_call_id": provider_call_id,
        "session_token": token,
    }
    parameters = "".join(
        f'<Parameter name="{escape(name)}" value="{escape(value)}"/>'
        for name, value in values.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Connect><Stream url="{escape(stream_url)}" '
        f'statusCallback="{escape(status_callback)}" statusCallbackMethod="POST">'
        f"{parameters}</Stream></Connect></Response>"
    )


def _decode_ulaw(value: int) -> int:
    value = (~value) & 0xFF
    magnitude = ((value & 0x0F) << 3) + _ULAW_BIAS
    magnitude <<= (value & 0x70) >> 4
    return _ULAW_BIAS - magnitude if value & 0x80 else magnitude - _ULAW_BIAS


def _encode_ulaw(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    magnitude = min(abs(sample), _ULAW_CLIP) + _ULAW_BIAS
    exponent = max(0, min(7, magnitude.bit_length() - 8))
    mantissa = (magnitude >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa)) & 0xFF


def twilio_mulaw_to_gemini_pcm(payload: bytes) -> bytes:
    """Convert 8 kHz G.711 μ-law bytes to 16 kHz little-endian PCM16."""
    pcm = [_decode_ulaw(value) for value in payload]
    output = bytearray()
    for index, sample in enumerate(pcm):
        following = pcm[index + 1] if index + 1 < len(pcm) else sample
        output.extend(int(sample).to_bytes(2, "little", signed=True))
        output.extend(int((sample + following) // 2).to_bytes(2, "little", signed=True))
    return bytes(output)


def gemini_pcm_to_twilio_mulaw(payload: bytes) -> bytes:
    """Convert 24 kHz little-endian PCM16 to Twilio's 8 kHz G.711 μ-law."""
    if len(payload) % 2:
        raise ValueError("Gemini PCM audio must contain complete 16-bit samples")
    samples = [
        int.from_bytes(payload[index : index + 2], "little", signed=True)
        for index in range(0, len(payload), 2)
    ]
    output = bytearray()
    for index in range(0, len(samples) - 2, 3):
        output.append(_encode_ulaw(sum(samples[index : index + 3]) // 3))
    return bytes(output)


async def connect_gemini_live(api_key: str):
    import websockets

    model = settings.GEMINI_LIVE_MODEL.strip()
    if not model or len(model) > 120 or any(char.isspace() for char in model):
        raise RuntimeError("Gemini Live model configuration is invalid")
    if not (api_key or "").strip():
        raise RuntimeError("Gemini API key is not configured")
    endpoint = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    )
    return await websockets.connect(
        endpoint,
        additional_headers={"x-goog-api-key": api_key},
        open_timeout=10,
        close_timeout=3,
        max_size=64 * 1024,
        ping_interval=20,
        ping_timeout=20,
        logger=_GEMINI_WEBSOCKET_LOGGER,
    )


async def _claim_local_voice_capacity(
    call_key: str, token: str
) -> tuple[None, str, list[str]] | None:
    limit = max(1, min(settings.AI_CALLING_VOICE_MAX_SESSIONS, 200))
    async with _LOCAL_VOICE_LOCK:
        if call_key in _LOCAL_VOICE_LEASES or len(_LOCAL_VOICE_LEASES) >= limit:
            return None
        _LOCAL_VOICE_LEASES[call_key] = token
        return None, token, [call_key]


async def claim_voice_capacity(
    call_id: UUID, ttl_seconds: int
) -> tuple[Redis | None, str, list[str]] | None:
    redis = Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    token = secrets.token_urlsafe(24)
    call_key = f"ai_calling:voice:call:{call_id}"
    try:
        claimed = await redis.set(call_key, token, ex=ttl_seconds, nx=True)
        if not claimed:
            await redis.aclose()
            return None
        slot_keys = [
            f"ai_calling:voice:slot:{index}"
            for index in range(max(1, min(settings.AI_CALLING_VOICE_MAX_SESSIONS, 200)))
        ]
        for slot_key in slot_keys:
            if await redis.set(slot_key, token, ex=ttl_seconds, nx=True):
                return redis, token, [call_key, slot_key]
        await redis.eval(
            "if redis.call('GET', KEYS[1]) == ARGV[1] then "
            "return redis.call('DEL', KEYS[1]) else return 0 end",
            1,
            call_key,
            token,
        )
        await redis.aclose()
        return None
    except Exception:
        try:
            await redis.aclose()
        except Exception:
            pass
        _LOGGER.warning(
            "AI Calling voice Redis unavailable; using in-process capacity lease"
        )
        return await _claim_local_voice_capacity(call_key, token)


async def release_voice_capacity(
    lease: tuple[Redis | None, str, list[str]]
) -> None:
    redis, token, keys = lease
    if redis is None:
        async with _LOCAL_VOICE_LOCK:
            for key in keys:
                if _LOCAL_VOICE_LEASES.get(key) == token:
                    del _LOCAL_VOICE_LEASES[key]
        return
    try:
        for key in keys:
            await redis.eval(
                "if redis.call('GET', KEYS[1]) == ARGV[1] then "
                "return redis.call('DEL', KEYS[1]) else return 0 end",
                1,
                key,
                token,
            )
    except Exception:
        _LOGGER.warning("AI Calling voice Redis lease release failed")
    finally:
        try:
            await redis.aclose()
        except Exception:
            pass


async def _connection_for(
    db: AsyncSession, connection_id: UUID
) -> CallingProviderConnection | None:
    connection = await db.scalar(
        select(CallingProviderConnection).where(
            CallingProviderConnection.id == connection_id,
            CallingProviderConnection.provider == "twilio",
            CallingProviderConnection.status == "active",
            CallingProviderConnection.is_active.is_(True),
        )
    )
    if connection is not None:
        try:
            _validate_twilio_urls(connection.config or {})
        except ValidationError as exc:
            raise HTTPException(
                status_code=503, detail="Twilio voice URL configuration is invalid"
            ) from exc
    return connection


def _twiml_for_call(
    connection: CallingProviderConnection,
    call: CallingCall,
    provider_call_id: str,
) -> str:
    expires_at = int(time.time()) + 600
    token = _stream_token(
        connection,
        call_id=call.id,
        provider_call_id=provider_call_id,
        expires_at=expires_at,
    )
    base = str((connection.config or {}).get("webhook_base_url") or "")
    return _twiml_stream(
        connection_id=connection.id,
        call_id=call.id,
        provider_call_id=provider_call_id,
        token=token,
        base_url=base,
    )


async def inbound_voice_webhook(
    request: Request,
    db: AsyncSession,
    connection_id: UUID,
    form_items: list[tuple[str, str]],
) -> str:
    if not voice_runtime_platform_ready():
        raise HTTPException(status_code=503, detail="Live voice runtime is disabled")
    connection = await _connection_for(db, connection_id)
    if connection is None or connection.tenant_id is None:
        raise HTTPException(status_code=404, detail="Twilio connection not found")
    params = _verify_twilio_form(request, connection, form_items)
    provider_call_id = params.get("CallSid", "")
    if (
        not re.fullmatch(r"CA[0-9a-fA-F]{32}", provider_call_id)
        or params.get("Direction", "inbound").lower() not in {"inbound", "inbound-api"}
    ):
        raise HTTPException(status_code=400, detail="Unsupported inbound call")
    config = connection.config or {}
    incoming_number = str(config.get("inbound_number") or "").strip()
    called_number = params.get("To", "").strip()
    if not incoming_number or called_number != incoming_number:
        raise HTTPException(status_code=404, detail="Inbound number is not configured")
    caller_number = params.get("From", "").strip()
    if not re.fullmatch(r"\+[1-9]\d{6,14}", caller_number):
        raise HTTPException(status_code=400, detail="Inbound caller number is invalid")
    try:
        agent_id = UUID(str(config.get("inbound_agent_id") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Inbound agent is not configured") from exc
    agent = await db.scalar(
        select(CallingAgent).where(
            CallingAgent.id == agent_id,
            CallingAgent.tenant_id == connection.tenant_id,
            CallingAgent.is_active.is_(True),
            CallingAgent.status == "active",
        )
    )
    if agent is None or agent.published_version_number is None:
        raise HTTPException(status_code=503, detail="Inbound agent is not published")
    version = await db.scalar(
        select(CallingAgentVersion).where(
            CallingAgentVersion.tenant_id == connection.tenant_id,
            CallingAgentVersion.agent_id == agent.id,
            CallingAgentVersion.version_number == agent.published_version_number,
            CallingAgentVersion.status == "published",
        )
    )
    if version is None:
        raise HTTPException(status_code=503, detail="Published agent version is unavailable")
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.tenant_id == connection.tenant_id,
            CallingCall.provider == "twilio",
            CallingCall.provider_connection_id == connection.id,
            CallingCall.provider_call_id == provider_call_id,
        )
    )
    if call is None:
        now = datetime.now(timezone.utc)
        call = CallingCall(
            tenant_id=connection.tenant_id,
            agent_id=agent.id,
            agent_version_number=version.version_number,
            provider_connection_id=connection.id,
            provider="twilio",
            provider_call_id=provider_call_id,
            direction="inbound",
            from_number=caller_number[:30],
            to_number=called_number[:30],
            status="in_progress",
            started_at=now,
            answered_at=now,
            context={"source": "twilio_inbound"},
            provider_payload={},
        )
        db.add(call)
        try:
            await db.flush()
            db.add(
                CallingCallStateEvent(
                    tenant_id=connection.tenant_id,
                    call_id=call.id,
                    from_state=None,
                    to_state="in_progress",
                    reason="twilio_inbound_webhook",
                    provider_event_key=f"twilio:{provider_call_id}:inbound",
                    applied=True,
                    payload={"direction": "inbound"},
                    occurred_at=now,
                )
            )
            await db.commit()
            await db.refresh(call)
        except IntegrityError:
            await db.rollback()
            call = await db.scalar(
                select(CallingCall).where(
                    CallingCall.tenant_id == connection.tenant_id,
                    CallingCall.provider == "twilio",
                    CallingCall.provider_connection_id == connection.id,
                    CallingCall.provider_call_id == provider_call_id,
                )
            )
            if call is None:
                raise
    if call.agent_id != agent.id or call.agent_version_number != version.version_number:
        raise HTTPException(status_code=409, detail="Call is associated with a different agent")
    return _twiml_for_call(connection, call, provider_call_id)


async def outbound_voice_webhook(
    request: Request,
    db: AsyncSession,
    connection_id: UUID,
    call_id: UUID,
    form_items: list[tuple[str, str]],
) -> str:
    if not voice_runtime_platform_ready():
        raise HTTPException(status_code=503, detail="Live voice runtime is disabled")
    connection = await _connection_for(db, connection_id)
    if connection is None or connection.tenant_id is None:
        raise HTTPException(status_code=404, detail="Twilio connection not found")
    params = _verify_twilio_form(request, connection, form_items)
    provider_call_id = params.get("CallSid", "")
    if not re.fullmatch(r"CA[0-9a-fA-F]{32}", provider_call_id):
        raise HTTPException(status_code=400, detail="Invalid Twilio call ID")
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.id == call_id,
            CallingCall.tenant_id == connection.tenant_id,
            CallingCall.provider_connection_id == connection.id,
            CallingCall.provider == "twilio",
            CallingCall.direction == "outbound",
            CallingCall.is_active.is_(True),
        )
    )
    if call is None:
        raise HTTPException(status_code=404, detail="Outbound call not found")
    if call.provider_call_id and call.provider_call_id != provider_call_id:
        raise HTTPException(status_code=409, detail="Twilio call ID mismatch")
    if call.provider_call_id is None:
        call.provider_call_id = provider_call_id
        await db.commit()
    return _twiml_for_call(connection, call, provider_call_id)


async def stream_status_webhook(
    request: Request,
    db: AsyncSession,
    connection_id: UUID,
    form_items: list[tuple[str, str]],
) -> None:
    if not voice_runtime_platform_ready():
        raise HTTPException(status_code=503, detail="Live voice runtime is disabled")
    connection = await _connection_for(db, connection_id)
    if connection is None or connection.tenant_id is None:
        raise HTTPException(status_code=404, detail="Twilio connection not found")
    params = _verify_twilio_form(request, connection, form_items)
    provider_call_id = params.get("CallSid", "")
    stream_sid = params.get("StreamSid", "")
    stream_event = params.get("StreamEvent", "")
    if (
        not re.fullmatch(r"CA[0-9a-fA-F]{32}", provider_call_id)
        or not stream_sid
        or len(stream_sid) > 100
        or stream_event not in {"stream-started", "stream-stopped", "stream-error"}
    ):
        raise HTTPException(status_code=400, detail="Invalid Twilio stream callback")
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.tenant_id == connection.tenant_id,
            CallingCall.provider_connection_id == connection.id,
            CallingCall.provider == "twilio",
            CallingCall.provider_call_id == provider_call_id,
            CallingCall.is_active.is_(True),
        )
    )
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found for stream callback")
    if stream_event == "stream-started":
        return
    event_key = f"twilio:{provider_call_id}:{stream_sid}:{stream_event}"
    existing = await db.scalar(
        select(CallingCallStateEvent).where(
            CallingCallStateEvent.tenant_id == connection.tenant_id,
            CallingCallStateEvent.provider_event_key == event_key,
        )
    )
    if existing is not None or call.status in {
        "completed",
        "failed",
        "busy",
        "no_answer",
        "cancelled",
        "expired",
        "opted_out",
    }:
        return
    from app.modules.ai_calling.call_service import transition_call

    target = "completed" if stream_event == "stream-stopped" else "failed"
    now = datetime.now(timezone.utc)
    duration = 0
    started = call.answered_at or call.started_at
    if started is not None:
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        duration = max(0, int((now - started).total_seconds()))
    await transition_call(
        db,
        call,
        target,
        reason=f"twilio_{stream_event}",
        payload={
            "error_code": "media_stream_failed" if target == "failed" else None,
            "duration_seconds": duration,
        },
        provider_event_key=event_key,
        occurred_at=now,
    )
    await db.commit()


async def _load_stream_context(
    db: AsyncSession, event: dict[str, Any]
) -> tuple[CallingProviderConnection, CallingCall, dict[str, Any]]:
    start = event.get("start")
    if not isinstance(start, dict):
        raise ValueError("Stream start message is invalid")
    custom = start.get("customParameters")
    if not isinstance(custom, dict):
        raise ValueError("Stream parameters are missing")
    try:
        connection_id = UUID(str(custom.get("connection_id")))
        call_id = UUID(str(custom.get("call_id")))
    except ValueError as exc:
        raise ValueError("Stream association is invalid") from exc
    provider_call_id = str(start.get("callSid") or "")
    if provider_call_id != str(custom.get("provider_call_id")):
        raise ValueError("Stream call association does not match")
    connection = await _connection_for(db, connection_id)
    if connection is None or connection.tenant_id is None:
        raise ValueError("Stream provider connection is unavailable")
    account_sid = str(decrypt_credentials(connection).get("account_sid") or "").strip()
    if str(start.get("accountSid") or "") != account_sid:
        raise ValueError("Stream account does not match the provider connection")
    if not _valid_stream_token(
        connection,
        call_id=call_id,
        provider_call_id=provider_call_id,
        token=str(custom.get("session_token") or ""),
    ):
        raise ValueError("Stream authorization failed")
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.id == call_id,
            CallingCall.tenant_id == connection.tenant_id,
            CallingCall.provider_connection_id == connection.id,
            CallingCall.provider == "twilio",
            CallingCall.provider_call_id == provider_call_id,
            CallingCall.is_active.is_(True),
            CallingCall.status.in_(("dispatching", "ringing", "in_progress")),
        )
    )
    if call is None:
        raise ValueError("Stream call is unavailable")
    agent = await db.scalar(
        select(CallingAgent).where(
            CallingAgent.id == call.agent_id,
            CallingAgent.tenant_id == call.tenant_id,
            CallingAgent.is_active.is_(True),
        )
    )
    version = await db.scalar(
        select(CallingAgentVersion).where(
            CallingAgentVersion.tenant_id == call.tenant_id,
            CallingAgentVersion.agent_id == call.agent_id,
            CallingAgentVersion.version_number == call.agent_version_number,
            CallingAgentVersion.status.in_(("published", "archived")),
            CallingAgentVersion.published_at.is_not(None),
        )
    )
    if agent is None or version is None:
        raise ValueError("Call agent version is unavailable")
    config = version.config or {}
    if not str(config.get("identity_disclosure") or "").strip():
        raise ValueError("Call agent identity disclosure is missing")
    return connection, call, config


def _agent_prompt(config: dict[str, Any]) -> str:
    disclosure = str(config.get("identity_disclosure") or "")[:2000]
    pieces = [
        "You are a voice agent. Follow the configured instructions and do not claim to be human.",
        str(config.get("system_instructions") or "")[:20_000],
        f"Primary language: {str(config.get('primary_language') or config.get('language') or 'en')[:100]}.",
        f"Objective: {str(config.get('calling_objective') or '')[:4000]}",
        (
            "Non-negotiable disclosure: at the start of every call, clearly say this "
            f"identity disclosure verbatim: {disclosure}"
            if disclosure
            else ""
        ),
    ]
    prompt = "\n\n".join(piece.strip() for piece in pieces if piece.strip())
    return prompt[:30_000]


def _speech_config(config: dict[str, Any]) -> dict[str, Any] | None:
    voice = str(config.get("voice") or "").strip()
    if not voice or voice.lower() == "default":
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", voice):
        return None
    return {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}


def _setup_message(config: dict[str, Any]) -> str:
    setup: dict[str, Any] = {
        "model": f"models/{settings.GEMINI_LIVE_MODEL.strip()}",
        "generationConfig": {"responseModalities": ["AUDIO"]},
        "systemInstruction": {"parts": [{"text": _agent_prompt(config)}]},
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
    }
    speech_config = _speech_config(config)
    if speech_config:
        setup["generationConfig"]["speechConfig"] = speech_config
    return json.dumps({"setup": setup}, separators=(",", ":"))


async def _persist_transcript(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID,
    segments: list[dict[str, Any]],
) -> None:
    from sqlalchemy import func

    current_sequence = await db.scalar(
        select(func.max(CallingTranscriptSegment.sequence)).where(
            CallingTranscriptSegment.tenant_id == tenant_id,
            CallingTranscriptSegment.call_id == call_id,
        )
    )
    next_sequence = (current_sequence if current_sequence is not None else -1) + 1
    for sequence, item in enumerate(segments, start=next_sequence):
        db.add(
            CallingTranscriptSegment(
                tenant_id=tenant_id,
                call_id=call_id,
                sequence=sequence,
                speaker=item["speaker"],
                start_ms=item["start_ms"],
                end_ms=item["end_ms"],
                text=item["text"],
                is_final=True,
                source="gemini_live",
            )
        )


async def _pump_stream(
    websocket: WebSocket,
    gemini: Any,
    db: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID,
    stream_sid: str,
    frame_bytes: int,
    max_duration: int,
) -> None:
    start_time = time.monotonic()
    transcript_chars = 0
    transcript_segment_count = 0

    async def send_audio() -> None:
        nonlocal stream_sid
        while True:
            remaining = max_duration - (time.monotonic() - start_time)
            if remaining <= 0:
                return
            raw_text = await asyncio.wait_for(
                websocket.receive_text(), timeout=min(remaining, 30)
            )
            if len(raw_text.encode("utf-8")) > MAX_START_MESSAGE_BYTES:
                raise ValueError("Twilio frame is too large")
            data = json.loads(raw_text)
            event = data.get("event")
            if event == "stop":
                return
            if event == "connected":
                continue
            if event != "media":
                continue
            if str(data.get("streamSid") or "") != stream_sid:
                raise ValueError("Twilio media stream ID mismatch")
            media = data.get("media")
            if not isinstance(media, dict):
                raise ValueError("Twilio media frame is invalid")
            if media.get("track") not in {None, "inbound"}:
                raise ValueError("Unsupported Twilio media track")
            try:
                encoded = str(media.get("payload") or "")
                if len(encoded) > math.ceil(frame_bytes * 4 / 3) + 8:
                    raise ValueError("Twilio audio frame is too large")
                ulaw = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError("Twilio audio frame is invalid") from exc
            if not ulaw or len(ulaw) > frame_bytes:
                raise ValueError("Twilio audio frame is too large")
            pcm = twilio_mulaw_to_gemini_pcm(ulaw)
            await gemini.send(
                json.dumps(
                    {
                        "realtimeInput": {
                            "mediaChunks": [
                                {
                                    "mimeType": "audio/pcm;rate=16000",
                                    "data": base64.b64encode(pcm).decode("ascii"),
                                }
                            ]
                        }
                    },
                    separators=(",", ":"),
                )
            )

    async def receive_audio() -> None:
        nonlocal transcript_chars, transcript_segment_count
        while True:
            remaining = max_duration - (time.monotonic() - start_time)
            if remaining <= 0:
                return
            response_text = await asyncio.wait_for(gemini.recv(), timeout=remaining)
            if len(response_text) > 64 * 1024:
                raise ValueError("Gemini response is too large")
            response = json.loads(response_text)
            server = response.get("serverContent") or {}
            new_segments: list[dict[str, Any]] = []
            if server.get("interrupted"):
                await websocket.send_json({"event": "clear", "streamSid": stream_sid})
            model_turn = server.get("modelTurn") or {}
            for part in model_turn.get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data") or {}
                audio_data = inline.get("data")
                if audio_data:
                    mime_type = str(inline.get("mimeType") or inline.get("mime_type") or "")
                    if "audio/pcm" not in mime_type or "24000" not in mime_type:
                        raise ValueError("Gemini returned audio in an unsupported format")
                    pcm = base64.b64decode(audio_data, validate=True)
                    if len(pcm) > 48_000:
                        raise ValueError("Gemini audio frame is too large")
                    ulaw = gemini_pcm_to_twilio_mulaw(pcm)
                    for offset in range(0, len(ulaw), 160):
                        chunk = ulaw[offset : offset + 160]
                        await websocket.send_json(
                            {
                                "event": "media",
                                "streamSid": stream_sid,
                                "media": {"payload": base64.b64encode(chunk).decode("ascii")},
                            }
                        )
            for key, speaker in (("inputTranscription", "customer"), ("outputTranscription", "agent")):
                item = server.get(key) or server.get(
                    "input_transcription" if speaker == "customer" else "output_transcription"
                )
                text = str((item or {}).get("text") or "").strip()
                if (
                    text
                    and transcript_chars < MAX_TRANSCRIPT_CHARS
                    and transcript_segment_count < MAX_TRANSCRIPT_SEGMENTS
                ):
                    text = text[: MAX_TRANSCRIPT_CHARS - transcript_chars]
                    elapsed = int((time.monotonic() - start_time) * 1000)
                    new_segments.append(
                        {
                            "speaker": speaker,
                            "start_ms": max(0, elapsed - 1000),
                            "end_ms": elapsed,
                            "text": text,
                        }
                    )
                    transcript_chars += len(text)
                    transcript_segment_count += 1
            if new_segments:
                await _persist_transcript(
                    db,
                    tenant_id=tenant_id,
                    call_id=call_id,
                    segments=new_segments,
                )
                await db.commit()

    tasks = [asyncio.create_task(send_audio()), asyncio.create_task(receive_audio())]
    try:
        done, _ = await asyncio.wait(
            tasks,
            timeout=max_duration,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if not done:
            raise TimeoutError("Voice session reached its maximum duration")
        for task in done:
            exception = task.exception()
            if exception:
                raise exception
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def voice_stream(websocket: WebSocket, db: AsyncSession) -> None:
    await websocket.accept()
    if not voice_runtime_platform_ready():
        await websocket.close(code=1008, reason="Voice runtime disabled")
        return
    if SESSION_SEMAPHORE.locked():
        await websocket.close(code=1013, reason="Voice session capacity reached")
        return
    await SESSION_SEMAPHORE.acquire()
    gemini = None
    lease = None
    call_id: UUID | None = None
    try:
        try:
            start_event = None
            for _ in range(2):
                start_text = await asyncio.wait_for(websocket.receive_text(), timeout=10)
                if len(start_text.encode("utf-8")) > MAX_START_MESSAGE_BYTES:
                    raise ValueError("Twilio start frame is too large")
                candidate = json.loads(start_text)
                if candidate.get("event") == "connected":
                    continue
                start_event = candidate
                break
            if start_event is None or start_event.get("event") != "start":
                raise ValueError("Twilio stream start event is missing")
            connection, call, config = await _load_stream_context(db, start_event)
            call_id = call.id
            tenant_id = call.tenant_id
            if not connection.tenant_id or tenant_id != connection.tenant_id:
                raise ValueError("Call tenant does not match provider connection")
            stream_sid = str(start_event.get("start", {}).get("streamSid") or "")
            if not stream_sid or len(stream_sid) > 100:
                raise ValueError("Twilio stream ID is invalid")
            max_duration = int(config.get("max_call_duration_seconds") or 180)
            max_duration = max(30, min(max_duration, 3600))
            if db.in_transaction():
                await db.rollback()
            api_key, _source = await resolve_gemini_api_key(db, tenant_id)
            if not api_key:
                await websocket.close(code=1011, reason="Voice provider unavailable")
                return
            lease = await claim_voice_capacity(call_id, max_duration + 60)
            if lease is None:
                await websocket.close(code=1013, reason="Voice session capacity reached")
                return
            gemini = await connect_gemini_live(api_key)
            await gemini.send(_setup_message(config))
            setup = json.loads(await asyncio.wait_for(gemini.recv(), timeout=10))
            if "setupComplete" not in setup and "setup_complete" not in setup:
                raise RuntimeError("Gemini Live setup was not accepted")
            await gemini.send(
                json.dumps(
                    {
                        "clientContent": {
                            "turns": [
                                {
                                    "role": "user",
                                    "parts": [
                                        {
                                            "text": "Begin the call now. Greet the customer and follow the configured identity disclosure."
                                        }
                                    ],
                                }
                            ],
                            "turnComplete": True,
                        }
                    },
                    separators=(",", ":"),
                )
            )
            await _pump_stream(
                websocket,
                gemini,
                db,
                tenant_id=tenant_id,
                call_id=call_id,
                stream_sid=stream_sid,
                frame_bytes=max(160, min(settings.AI_CALLING_VOICE_MAX_FRAME_BYTES, 8192)),
                max_duration=max_duration,
            )
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            _LOGGER.warning("Rejected AI Calling voice stream: %s", exc)
            await websocket.close(code=1008, reason="Invalid voice stream")
        except (asyncio.TimeoutError, TimeoutError):
            await websocket.close(code=1001, reason="Voice session ended")
        except WebSocketDisconnect:
            pass
        except Exception:
            _LOGGER.exception(
                "AI Calling voice stream failed for call %s", call_id
            )
            await websocket.close(code=1011, reason="Voice session failed")
    finally:
        try:
            if gemini is not None:
                await gemini.close()
        finally:
            try:
                if lease is not None:
                    await release_voice_capacity(lease)
            finally:
                SESSION_SEMAPHORE.release()
                if db.in_transaction():
                    await db.rollback()

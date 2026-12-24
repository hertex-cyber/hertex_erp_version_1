import asyncio
import base64
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, WebSocketDisconnect

from app.core.config import settings
from app.modules.ai_calling import provider_service, voice_runtime
from app.modules.ai_calling.models import CallingCall
from app.modules.ai_calling.providers_twilio import TwilioProvider


def test_audio_codecs_convert_twilio_and_gemini_frame_rates():
    ulaw = bytes([0xFF, 0x7F]) * 160
    pcm16 = voice_runtime.twilio_mulaw_to_gemini_pcm(ulaw)
    assert len(pcm16) == len(ulaw) * 4
    output = voice_runtime.gemini_pcm_to_twilio_mulaw(pcm16)
    assert len(output) == len(pcm16) // 6
    with pytest.raises(ValueError):
        voice_runtime.gemini_pcm_to_twilio_mulaw(b"\x00")


@pytest.mark.asyncio
async def test_voice_runtime_requires_both_operator_gates_and_gemini_key(monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_LIVE_CALLS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", True)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    assert await provider_service.voice_runtime_ready(None, None) is False
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "server-only-key")
    assert await provider_service.voice_runtime_ready(None, None) is True
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", False)
    assert await provider_service.voice_runtime_ready(None, None) is False
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "GEMINI_LIVE_MODEL", "gemini-live-preview")
    assert await provider_service.voice_runtime_ready(None, None) is False
    monkeypatch.setattr(settings, "GEMINI_LIVE_MODEL", "gemini-live-ga")
    assert await provider_service.voice_runtime_ready(None, None) is True


def test_setup_message_includes_system_prompt_and_valid_voice(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_LIVE_MODEL", "gemini-live-1")
    setup = json.loads(
        voice_runtime._setup_message(
            {
                "identity_disclosure": "This is an automated AI assistant.",
                "system_instructions": "Qualify the lead and never invent prices.",
                "calling_objective": "Book a demo.",
                "voice": "Kore",
            }
        )
    )["setup"]
    assert setup["model"] == "models/gemini-live-1"
    prompt = setup["systemInstruction"]["parts"][0]["text"]
    assert "Qualify the lead and never invent prices." in prompt
    assert "This is an automated AI assistant." in prompt
    assert (
        setup["generationConfig"]["speechConfig"]["voiceConfig"]
        ["prebuiltVoiceConfig"]["voiceName"] == "Kore"
    )

    unsafe = json.loads(
        voice_runtime._setup_message({"identity_disclosure": "AI", "voice": "bad voice!"})
    )["setup"]
    assert "speechConfig" not in unsafe["generationConfig"]


class _FakeWebSocket:
    def __init__(self, messages):
        self.messages = iter(messages)
        self.sent = []
        self.closed = None

    async def accept(self):
        pass

    async def receive_text(self):
        try:
            return next(self.messages)
        except StopIteration as exc:
            raise WebSocketDisconnect() from exc

    async def send_json(self, value):
        self.sent.append(value)

    async def close(self, code, reason):
        self.closed = (code, reason)


class _FakeGemini:
    def __init__(self):
        self.sent = []
        self.replies = [
            json.dumps({"setupComplete": {}}),
            json.dumps(
                {
                    "serverContent": {
                        "modelTurn": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/pcm;rate=24000",
                                        "data": base64.b64encode(b"\x00\x00" * 24).decode(),
                                    }
                                }
                            ]
                        },
                        "inputTranscription": {"text": "Hi there."},
                    }
                }
            ),
        ]

    async def send(self, value):
        self.sent.append(json.loads(value))

    async def recv(self):
        if self.replies:
            return self.replies.pop(0)
        await asyncio.Future()

    async def close(self):
        pass


class _FakeDb:
    def __init__(self, max_sequence=None):
        self.max_sequence = max_sequence
        self.items = []

    async def scalar(self, _statement):
        return self.max_sequence

    def add(self, item):
        self.items.append(item)

    async def commit(self):
        pass

    async def rollback(self):
        pass

    def in_transaction(self):
        return False


@pytest.mark.asyncio
async def test_transcript_append_continues_after_sequence_zero():
    call = CallingCall(
        tenant_id=uuid4(),
        agent_id=uuid4(),
        agent_version_number=1,
        provider="twilio",
        to_number="+919999999999",
        status="in_progress",
    )
    call.id = uuid4()
    db = _FakeDb(max_sequence=0)
    await voice_runtime._persist_transcript(
        db,
        tenant_id=call.tenant_id,
        call_id=call.id,
        segments=[
            {"speaker": "customer", "start_ms": 0, "end_ms": 10, "text": "Again"}
        ],
    )
    assert db.items[0].sequence == 1


class _InboundDb:
    def __init__(self, connection, agent, version):
        self.results = [connection, agent, version, None]
        self.call = None

    async def scalar(self, _statement):
        return self.results.pop(0)

    def add(self, item):
        if isinstance(item, CallingCall):
            self.call = item
            item.id = uuid4()

    async def flush(self):
        pass

    async def commit(self):
        pass

    async def refresh(self, _item):
        pass


class _OutboundDb:
    def __init__(self, connection, call):
        self.results = [connection, call]

    async def scalar(self, _statement):
        return self.results.pop(0)

    async def commit(self):
        pass


class _StreamStatusDb:
    def __init__(self, connection, call):
        self.results = [connection, call, None]
        self.committed = False

    async def scalar(self, _statement):
        return self.results.pop(0)

    async def commit(self):
        self.committed = True


class _SequenceDb:
    def __init__(self, results):
        self.results = list(results)

    async def scalar(self, _statement):
        return self.results.pop(0)


def _voice_request(path, query, signature):
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "headers": [
                (b"host", b"voice.example"),
                (b"x-twilio-signature", signature.encode()),
            ],
            "server": ("voice.example", 443),
            "client": ("127.0.0.1", 12345),
        }
    )


@pytest.mark.asyncio
async def test_inbound_twilio_webhook_verifies_signature_and_binds_tenant_agent(monkeypatch):
    monkeypatch.setattr(voice_runtime, "voice_runtime_platform_ready", lambda: True)
    monkeypatch.setattr(
        voice_runtime,
        "decrypt_credentials",
        lambda _connection: {
            "account_sid": "AC" + "b" * 32,
            "auth_token": "twilio-test-token",
        },
    )
    tenant_id = uuid4()
    connection_id = uuid4()
    agent_id = uuid4()
    connection = SimpleNamespace(
        id=connection_id,
        tenant_id=tenant_id,
        provider="twilio",
        status="active",
        is_active=True,
        config={
            "webhook_base_url": "https://voice.example",
            "inbound_number": "+919876543210",
            "inbound_agent_id": str(agent_id),
        },
    )
    agent = SimpleNamespace(
        id=agent_id,
        tenant_id=tenant_id,
        is_active=True,
        status="active",
        published_version_number=1,
    )
    version = SimpleNamespace(version_number=1, config={"identity_disclosure": "AI assistant"})
    form_items = [
        ("CallSid", "CA" + "a" * 32),
        ("AccountSid", "AC" + "b" * 32),
        ("Direction", "inbound"),
        ("From", "+919999999999"),
        ("To", "+919876543210"),
    ]
    path = "/api/v1/ai-calling/voice/inbound"
    query = f"connection_id={connection_id}"
    full_url = f"https://voice.example{path}?{query}"
    signature = TwilioProvider._signature(
        "twilio-test-token", full_url, dict(form_items)
    )
    request = _voice_request(path, query, signature)
    db = _InboundDb(connection, agent, version)

    twiml = await voice_runtime.inbound_voice_webhook(
        request, db, connection_id, form_items
    )

    assert db.call.tenant_id == tenant_id
    assert db.call.agent_id == agent_id
    assert db.call.direction == "inbound"
    assert "wss://voice.example/api/v1/ai-calling/voice/stream" in twiml
    assert "session_token" in twiml

    invalid_request = _voice_request(path, query, "invalid")
    with pytest.raises(HTTPException) as error:
        await voice_runtime.inbound_voice_webhook(
            invalid_request, _InboundDb(connection, agent, version), connection_id, form_items
        )
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_outbound_twilio_webhook_verifies_call_and_connection_association(monkeypatch):
    monkeypatch.setattr(voice_runtime, "voice_runtime_platform_ready", lambda: True)
    monkeypatch.setattr(
        voice_runtime,
        "decrypt_credentials",
        lambda _connection: {
            "account_sid": "AC" + "b" * 32,
            "auth_token": "twilio-test-token",
        },
    )
    tenant_id = uuid4()
    connection_id = uuid4()
    call_id = uuid4()
    provider_call_id = "CA" + "a" * 32
    connection = SimpleNamespace(
        id=connection_id,
        tenant_id=tenant_id,
        provider="twilio",
        status="active",
        is_active=True,
        config={"webhook_base_url": "https://voice.example"},
    )
    call = SimpleNamespace(
        id=call_id,
        tenant_id=tenant_id,
        provider_connection_id=connection_id,
        provider="twilio",
        direction="outbound",
        provider_call_id=provider_call_id,
        is_active=True,
    )
    path = "/api/v1/ai-calling/voice/outbound"
    query = f"connection_id={connection_id}&call_id={call_id}"
    url = f"https://voice.example{path}?{query}"
    form_items = [
        ("CallSid", provider_call_id),
        ("AccountSid", "AC" + "b" * 32),
    ]
    signature = TwilioProvider._signature(
        "twilio-test-token", url, dict(form_items)
    )

    twiml = await voice_runtime.outbound_voice_webhook(
        _voice_request(path, query, signature),
        _OutboundDb(connection, call),
        connection_id,
        call_id,
        form_items,
    )
    assert "wss://voice.example/api/v1/ai-calling/voice/stream" in twiml
    assert f'<Parameter name="call_id" value="{call_id}"/>' in twiml

    mismatched_call = SimpleNamespace(**{**call.__dict__, "provider_call_id": "CA" + "c" * 32})
    with pytest.raises(HTTPException) as error:
        await voice_runtime.outbound_voice_webhook(
            _voice_request(path, query, signature),
            _OutboundDb(connection, mismatched_call),
            connection_id,
            call_id,
            form_items,
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_stream_stop_callback_completes_associated_call(monkeypatch):
    monkeypatch.setattr(voice_runtime, "voice_runtime_platform_ready", lambda: True)
    monkeypatch.setattr(
        voice_runtime,
        "decrypt_credentials",
        lambda _connection: {
            "account_sid": "AC" + "b" * 32,
            "auth_token": "twilio-test-token",
        },
    )
    tenant_id = uuid4()
    connection_id = uuid4()
    provider_call_id = "CA" + "a" * 32
    connection = SimpleNamespace(
        id=connection_id,
        tenant_id=tenant_id,
        provider="twilio",
        status="active",
        is_active=True,
        config={"webhook_base_url": "https://voice.example"},
    )
    call = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        provider_connection_id=connection_id,
        provider="twilio",
        provider_call_id=provider_call_id,
        is_active=True,
        status="in_progress",
        answered_at=datetime.now(timezone.utc),
        started_at=None,
    )
    path = "/api/v1/ai-calling/voice/stream-status"
    query = f"connection_id={connection_id}"
    url = f"https://voice.example{path}?{query}"
    form_items = [
        ("CallSid", provider_call_id),
        ("AccountSid", "AC" + "b" * 32),
        ("StreamSid", "MZtest"),
        ("StreamEvent", "stream-stopped"),
    ]
    signature = TwilioProvider._signature(
        "twilio-test-token", url, dict(form_items)
    )
    transitions = []

    async def fake_transition(_db, target, status, **kwargs):
        target.status = status
        transitions.append((status, kwargs))

    from app.modules.ai_calling import call_service

    monkeypatch.setattr(call_service, "transition_call", fake_transition)
    db = _StreamStatusDb(connection, call)

    await voice_runtime.stream_status_webhook(
        _voice_request(path, query, signature), db, connection_id, form_items
    )

    assert call.status == "completed"
    assert transitions[0][0] == "completed"
    assert transitions[0][1]["provider_event_key"].startswith("twilio:")
    assert db.committed is True


@pytest.mark.asyncio
async def test_media_stream_authorization_binds_call_account_and_connection(monkeypatch):
    monkeypatch.setattr(
        voice_runtime,
        "decrypt_credentials",
        lambda _connection: {
            "account_sid": "AC" + "b" * 32,
            "auth_token": "twilio-test-token",
        },
    )
    tenant_id = uuid4()
    connection_id = uuid4()
    call_id = uuid4()
    agent_id = uuid4()
    provider_call_id = "CA" + "a" * 32
    connection = SimpleNamespace(
        id=connection_id,
        tenant_id=tenant_id,
        provider="twilio",
        status="active",
        is_active=True,
        config={"webhook_base_url": "https://voice.example"},
    )
    call = SimpleNamespace(
        id=call_id,
        tenant_id=tenant_id,
        provider_connection_id=connection_id,
        provider="twilio",
        provider_call_id=provider_call_id,
        is_active=True,
        status="in_progress",
        agent_id=agent_id,
        agent_version_number=1,
    )
    agent = SimpleNamespace(
        id=agent_id,
        tenant_id=tenant_id,
        is_active=True,
    )
    version = SimpleNamespace(
        config={"identity_disclosure": "I am an AI assistant."},
    )
    expires_at = int(time.time()) + 120
    event = {
        "start": {
            "accountSid": "AC" + "b" * 32,
            "callSid": provider_call_id,
            "customParameters": {
                "connection_id": str(connection_id),
                "call_id": str(call_id),
                "provider_call_id": provider_call_id,
                "session_token": voice_runtime._stream_token(
                    connection,
                    call_id=call_id,
                    provider_call_id=provider_call_id,
                    expires_at=expires_at,
                ),
            },
        }
    }

    result = await voice_runtime._load_stream_context(
        _SequenceDb([connection, call, agent, version]), event
    )
    assert result == (connection, call, version.config)

    invalid_event = json.loads(json.dumps(event))
    invalid_event["start"]["customParameters"]["call_id"] = str(uuid4())
    with pytest.raises(ValueError, match="authorization"):
        await voice_runtime._load_stream_context(_SequenceDb([connection]), invalid_event)


@pytest.mark.asyncio
async def test_websocket_bridge_uses_mocked_gemini_and_persists_transcript(monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_LIVE_CALLS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_CALLING_VOICE_RUNTIME_APPROVED", True)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "server-only-key")
    monkeypatch.setattr(voice_runtime, "SESSION_SEMAPHORE", asyncio.Semaphore(1))

    connection = SimpleNamespace(tenant_id=uuid4())
    call = CallingCall(
        tenant_id=connection.tenant_id,
        agent_id=uuid4(),
        agent_version_number=1,
        provider_connection_id=uuid4(),
        provider="twilio",
        provider_call_id="CA" + "a" * 32,
        direction="inbound",
        from_number="+919999999999",
        to_number="+918888888888",
        status="in_progress",
        context={},
        provider_payload={},
    )
    call.id = uuid4()

    async def fake_context(_db, _event):
        return connection, call, {
            "identity_disclosure": "I am an AI assistant.",
            "system_instructions": "Be concise.",
            "max_call_duration_seconds": 30,
        }

    gemini = _FakeGemini()

    async def fake_connect(_api_key):
        return gemini

    async def fake_claim(_call_id, _ttl):
        return "mock-lease"

    async def fake_release(_lease):
        pass

    monkeypatch.setattr(voice_runtime, "_load_stream_context", fake_context)
    monkeypatch.setattr(voice_runtime, "connect_gemini_live", fake_connect)
    monkeypatch.setattr(voice_runtime, "claim_voice_capacity", fake_claim)
    monkeypatch.setattr(voice_runtime, "release_voice_capacity", fake_release)

    start = {
        "event": "start",
        "start": {
            "streamSid": "MZtest",
            "callSid": call.provider_call_id,
            "customParameters": {},
        },
    }
    media = {
        "event": "media",
        "streamSid": "MZtest",
        "media": {"payload": base64.b64encode(bytes([0xFF]) * 160).decode()},
    }
    websocket = _FakeWebSocket(
        [json.dumps({"event": "connected"}), json.dumps(start), json.dumps(media), json.dumps({"event": "stop"})]
    )
    db = _FakeDb()
    await voice_runtime.voice_stream(websocket, db)

    assert websocket.closed is None
    assert any("realtimeInput" in message for message in gemini.sent)
    assert any(item.speaker == "customer" and item.text == "Hi there." for item in db.items)
    outbound_frames = [item for item in websocket.sent if item["event"] == "media"]
    assert outbound_frames
    assert all(
        len(base64.b64decode(item["media"]["payload"])) <= 160
        for item in outbound_frames
    )


@pytest.mark.asyncio
async def test_voice_capacity_falls_back_to_local_lease_when_redis_unavailable(monkeypatch):
    class BrokenRedis:
        async def set(self, *args, **kwargs):
            raise ConnectionError("redis unavailable")

        async def aclose(self):
            pass

    monkeypatch.setattr(
        voice_runtime.Redis,
        "from_url",
        classmethod(lambda cls, *args, **kwargs: BrokenRedis()),
    )
    call_id = uuid4()
    lease = await voice_runtime.claim_voice_capacity(call_id, 120)
    assert lease is not None
    assert lease[0] is None
    assert await voice_runtime.claim_voice_capacity(call_id, 120) is None
    await voice_runtime.release_voice_capacity(lease)
    again = await voice_runtime.claim_voice_capacity(call_id, 120)
    assert again is not None
    await voice_runtime.release_voice_capacity(again)

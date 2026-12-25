from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import pytest

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.modules.ai_calling.voice_credentials import resolve_gemini_api_key
from app.modules.integrations.meta_credentials import (
    resolve_meta_oauth_config,
    resolve_meta_webhook_app_secret,
    resolve_meta_webhook_verify_token,
)


async def _register_tenant(client, label: str) -> tuple[dict[str, str], UUID]:
    marker = uuid4().hex
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{label}-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": f"{label.title()} Owner",
            "tenant_name": f"{label.title()} Tenant {marker}",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, UUID(body["user"]["tenant_id"])


async def _enable_ai_calling(client, headers: dict[str, str]) -> None:
    response = await client.put(
        "/api/v1/settings/values/features.module.ai_calling.enabled",
        headers=headers,
        json={"value": True, "scope": "tenant"},
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_tenant_gemini_key_overrides_environment_and_is_masked(client, monkeypatch):
    headers, tenant_id = await _register_tenant(client, "gemini-tenant")
    await _enable_ai_calling(client, headers)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "platform-env-key-0000")

    initial = await client.get("/api/v1/ai-calling/voice-credentials", headers=headers)
    assert initial.status_code == 200, initial.text
    assert initial.json()["source"] == "environment"
    assert initial.json()["tenant_credential_configured"] is False

    secret = "tenant-gemini-key-1234567890"
    saved = await client.put(
        "/api/v1/ai-calling/voice-credentials",
        headers=headers,
        json={"api_key": secret, "reason": "workspace onboarding"},
    )
    assert saved.status_code == 200, saved.text
    payload = saved.json()
    assert payload["source"] == "tenant"
    assert payload["configured"] is True
    assert payload["tenant_credential_configured"] is True
    assert secret not in saved.text
    assert payload["mask"].endswith("7890")

    other_headers, _other_tenant = await _register_tenant(client, "gemini-other")
    await _enable_ai_calling(client, other_headers)
    other = await client.get("/api/v1/ai-calling/voice-credentials", headers=other_headers)
    assert other.status_code == 200, other.text
    assert other.json()["source"] == "environment"
    assert other.json()["tenant_credential_configured"] is False

    async with AsyncSessionLocal() as db:
        resolved, source = await resolve_gemini_api_key(db, tenant_id)
        assert resolved == secret
        assert source == "tenant"

    removed = await client.delete("/api/v1/ai-calling/voice-credentials", headers=headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["source"] == "environment"
    assert removed.json()["tenant_credential_configured"] is False


@pytest.mark.asyncio
async def test_meta_config_is_tenant_scoped_and_scopes_oauth_and_webhooks(client, monkeypatch):
    monkeypatch.setattr(
        settings,
        "SETTINGS_ENCRYPTION_KEY",
        "test-encryption-key-material-0123456789abcdef",
    )
    monkeypatch.setattr(settings, "META_APP_ID", "999999999999999")
    monkeypatch.setattr(settings, "META_APP_SECRET", "platform-env-secret")
    monkeypatch.setattr(
        settings, "META_OAUTH_REDIRECT_URI", "https://platform.example/meta/callback"
    )
    monkeypatch.setattr(settings, "META_OAUTH_CONFIG_ID", "888888888")
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "platform-verify-token")
    headers, tenant_id = await _register_tenant(client, "meta-tenant")

    initial = await client.get("/api/v1/integrations/social/meta/config", headers=headers)
    assert initial.status_code == 200, initial.text
    initial_body = initial.json()
    assert initial_body["configured"] is False
    assert initial_body["source"] == "none"
    assert initial_body["app_id"] == ""
    assert initial_body["redirect_uri"] == ""
    assert initial_body["config_id"] == ""
    assert initial_body["app_secret_configured"] is False
    assert initial_body["webhook_verify_token_configured"] is False
    assert "999999999999999" not in initial.text
    assert "platform-env-secret" not in initial.text
    assert "platform-verify-token" not in initial.text
    assert initial_body["webhook_url"].endswith(f"/api/v1/integrations/meta/webhook/{tenant_id}")

    app_secret = "tenant-meta-app-secret"
    verify_token = "tenant-verify-token"
    saved = await client.put(
        "/api/v1/integrations/social/meta/config",
        headers=headers,
        json={
            "app_id": "123456789012345",
            "app_secret": app_secret,
            "redirect_uri": "https://erp.example.com/api/v1/integrations/social/meta/callback",
            "config_id": "987654321",
            "webhook_verify_token": verify_token,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["source"] == "tenant"
    assert body["configured"] is True
    assert body["webhook_ready"] is True
    assert app_secret not in saved.text
    assert verify_token not in saved.text

    async with AsyncSessionLocal() as db:
        oauth = await resolve_meta_oauth_config(db, tenant_id)
        assert oauth.source == "tenant"
        assert oauth.app_id == "123456789012345"
        assert oauth.app_secret == app_secret
        assert oauth.config_id == "987654321"
        assert await resolve_meta_webhook_app_secret(db, tenant_id) == app_secret
        assert await resolve_meta_webhook_verify_token(db, tenant_id) == verify_token

    verified = await client.get(
        f"/api/v1/integrations/meta/webhook/{tenant_id}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": verify_token,
            "hub.challenge": "challenge-ok",
        },
    )
    assert verified.status_code == 200
    assert verified.text == "challenge-ok"

    bad_verify = await client.get(
        f"/api/v1/integrations/meta/webhook/{tenant_id}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "challenge-ok",
        },
    )
    assert bad_verify.status_code == 403

    import hashlib
    import hmac
    import json

    raw = json.dumps({"object": "page", "entry": []}).encode()
    signature = "sha256=" + hmac.new(app_secret.encode(), raw, hashlib.sha256).hexdigest()
    webhook = await client.post(
        f"/api/v1/integrations/meta/webhook/{tenant_id}",
        content=raw,
        headers={"x-hub-signature-256": signature},
    )
    assert webhook.status_code == 200, webhook.text

    connect = await client.get("/api/v1/integrations/social/meta/connect", headers=headers)
    assert connect.status_code == 200, connect.text
    query = parse_qs(urlparse(connect.json()["authorization_url"]).query)
    assert query["client_id"] == ["123456789012345"]
    assert query["config_id"] == ["987654321"]
    assert query["redirect_uri"] == [
        "https://erp.example.com/api/v1/integrations/social/meta/callback"
    ]

    other_headers, _other_tenant = await _register_tenant(client, "meta-other")
    other = await client.get(
        "/api/v1/integrations/social/meta/config", headers=other_headers
    )
    assert other.status_code == 200, other.text
    assert other.json()["source"] == "none"
    assert other.json()["app_id"] == ""
    assert "123456789012345" not in other.text

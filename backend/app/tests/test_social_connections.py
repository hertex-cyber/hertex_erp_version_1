import hashlib
import hmac
import json
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import decrypt, encrypt
from app.db.session import AsyncSessionLocal
from app.modules.crm.models import Lead, SocialAccount
from app.modules.integrations import social_oauth_router


@pytest.mark.asyncio
async def test_meta_oauth_requires_server_configuration(client, auth, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_ID", None)
    monkeypatch.setattr(settings, "META_APP_SECRET", None)
    monkeypatch.setattr(settings, "META_OAUTH_REDIRECT_URI", None)

    response = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=auth
    )

    assert response.status_code == 503
    assert "META_APP_ID" in response.json()["detail"]


@pytest.mark.asyncio
async def test_meta_oauth_requires_encryption_key(client, auth, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_ID", "test-app-id")
    monkeypatch.setattr(settings, "META_APP_SECRET", "test-app-secret")
    monkeypatch.setattr(settings, "META_OAUTH_CONFIG_ID", "test-config-id")
    monkeypatch.setattr(
        settings,
        "META_OAUTH_REDIRECT_URI",
        "http://hertex.test/api/v1/integrations/social/meta/callback",
    )
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", "weak-dev-key")

    response = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=auth
    )

    assert response.status_code == 503
    assert "SETTINGS_ENCRYPTION_KEY" in response.json()["detail"]


@pytest.mark.asyncio
async def test_meta_oauth_requires_business_login_configuration(client, auth, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_ID", "test-app-id")
    monkeypatch.setattr(settings, "META_APP_SECRET", "test-app-secret")
    monkeypatch.setattr(
        settings,
        "META_OAUTH_REDIRECT_URI",
        "http://hertex.test/api/v1/integrations/social/meta/callback",
    )
    monkeypatch.setattr(settings, "META_OAUTH_CONFIG_ID", None)
    monkeypatch.setattr(
        settings,
        "SETTINGS_ENCRYPTION_KEY",
        "test-encryption-key-material-0123456789abcdef",
    )

    response = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=auth
    )

    assert response.status_code == 503
    assert "META_OAUTH_CONFIG_ID" in response.json()["detail"]


@pytest.mark.asyncio
async def test_meta_oauth_connects_assets_and_syncs_signed_inbox_messages(
    client, auth, monkeypatch
):
    monkeypatch.setattr(settings, "META_APP_ID", "test-app-id")
    monkeypatch.setattr(settings, "META_APP_SECRET", "test-app-secret")
    monkeypatch.setattr(settings, "META_OAUTH_CONFIG_ID", "test-config-id")
    monkeypatch.setattr(
        settings,
        "SETTINGS_ENCRYPTION_KEY",
        "test-encryption-key-material-0123456789abcdef",
    )
    monkeypatch.setattr(
        settings,
        "META_OAUTH_REDIRECT_URI",
        "http://hertex.test/api/v1/integrations/social/meta/callback",
    )
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "test-verify-token")

    start = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=auth
    )
    assert start.status_code == 200, start.text
    authorization_url = start.json()["authorization_url"]
    query = parse_qs(urlparse(authorization_url).query)
    state = query["state"][0]
    assert query["client_id"] == ["test-app-id"]
    assert query["config_id"] == ["test-config-id"]
    assert query["response_type"] == ["code"]
    assert query["override_default_response_type"] == ["true"]
    assert "scope" not in query

    async def fake_graph_request(path, *, token=None, params=None, form=None):
        if path == "/oauth/access_token" and params and params.get("grant_type"):
            return {"access_token": "long-lived-token", "expires_in": 5184000}
        if path == "/oauth/access_token":
            return {"access_token": "short-lived-token"}
        if path == "/me/accounts":
            return {
                "data": [
                    {
                        "id": "page-100",
                        "name": "Hertex Page",
                        "access_token": "page-token",
                        "instagram_business_account": {
                            "id": "instagram-200",
                            "username": "hertex",
                        },
                    }
                ]
            }
        if path == "/me/businesses":
            return {"data": [{"id": "business-300", "name": "Hertex Business"}]}
        if path.endswith("/owned_whatsapp_business_accounts"):
            return {"data": [{"id": "waba-400", "name": "Hertex WhatsApp"}]}
        if path.endswith("/phone_numbers"):
            return {
                "data": [
                    {
                        "id": "phone-500",
                        "display_phone_number": "+15550000000",
                        "verified_name": "Hertex",
                    }
                ]
            }
        if path.endswith("/subscribed_apps"):
            return {"success": True}
        raise AssertionError(f"Unexpected Graph API request: {path}")

    monkeypatch.setattr(social_oauth_router, "_graph_request", fake_graph_request)
    callback = await client.get(
        "/api/v1/integrations/social/meta/callback",
        params={"code": "one-time-code", "state": state},
    )
    assert callback.status_code == 307
    assert "connection=success" in callback.headers["location"]

    accounts_response = await client.get(
        "/api/v1/crm/social/accounts", headers=auth, params={"size": 100}
    )
    assert accounts_response.status_code == 200, accounts_response.text
    accounts = accounts_response.json()["items"]
    connected = {row["channel"]: row for row in accounts if row["connected"]}
    assert set(connected) >= {"facebook", "instagram", "whatsapp"}
    assert "page-token" not in accounts_response.text
    assert "access_token_ciphertext" not in accounts_response.text

    async with AsyncSessionLocal() as db:
        page = await db.scalar(
            select(SocialAccount).where(SocialAccount.external_account_id == "page-100")
        )
        assert page is not None
        assert decrypt(
            page.access_token_ciphertext,
            page.access_token_nonce,
            page.access_token_key_version,
        ) == "page-token"

    monkeypatch.setattr(settings, "META_APP_SECRET", "webhook-signing-secret")
    payload = {
        "object": "page",
        "entry": [
            {
                "id": "page-100",
                "messaging": [
                    {
                        "sender": {"id": "lead-900"},
                        "timestamp": 1797850000000,
                        "message": {"mid": "message-001", "text": "Interested in the new range"},
                    }
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(
        b"webhook-signing-secret", raw, hashlib.sha256
    ).hexdigest()
    webhook = await client.post(
        "/api/v1/integrations/meta/webhook",
        content=raw,
        headers={"x-hub-signature-256": signature},
    )
    assert webhook.status_code == 200, webhook.text
    assert webhook.json()["received"] == 1

    duplicate = await client.post(
        "/api/v1/integrations/meta/webhook",
        content=raw,
        headers={"x-hub-signature-256": signature},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicates"] == 1

    inbox = await client.get(
        "/api/v1/crm/inbox/conversations", headers=auth
    )
    assert inbox.status_code == 200, inbox.text
    assert any(
        item["conversation_key"] == "facebook:page-100:lead-900"
        for item in inbox.json()["items"]
    )

    async def fake_fetch_lead(adapter, leadgen_id):
        assert leadgen_id == "leadgen-001"
        assert adapter.token == "page-token"
        return {
            "field_data": [
                {"name": "full_name", "values": ["Meta Test Lead"]},
                {"name": "email", "values": ["meta-lead@example.test"]},
                {"name": "phone_number", "values": ["+15550000001"]},
            ]
        }

    monkeypatch.setattr(
        "app.modules.integrations.router.MetaLeadAdapter.fetch", fake_fetch_lead
    )
    lead_payload = {
        "object": "page",
        "entry": [
            {
                "id": "page-100",
                "changes": [
                    {
                        "field": "leadgen",
                        "value": {
                            "leadgen_id": "leadgen-001",
                            "form_id": "form-123",
                            "page_id": "page-100",
                        },
                    }
                ],
            }
        ],
    }
    lead_raw = json.dumps(lead_payload).encode()
    lead_signature = "sha256=" + hmac.new(
        b"webhook-signing-secret", lead_raw, hashlib.sha256
    ).hexdigest()
    lead_webhook = await client.post(
        "/api/v1/integrations/meta/webhook",
        content=lead_raw,
        headers={"x-hub-signature-256": lead_signature},
    )
    assert lead_webhook.status_code == 200, lead_webhook.text
    assert lead_webhook.json()["received"] == 1
    async with AsyncSessionLocal() as db:
        lead = await db.scalar(
            select(Lead).where(Lead.external_ref == "leadgen-001")
        )
        assert lead is not None
        assert lead.name == "Meta Test Lead"
        assert lead.email == "meta-lead@example.test"


@pytest.mark.asyncio
async def test_approved_facebook_post_uses_connected_page_token(
    client, auth, monkeypatch
):
    account_response = await client.post(
        "/api/v1/crm/social/accounts",
        headers=auth,
        json={
            "channel": "facebook",
            "external_account_id": "page-publish-100",
            "display_name": "Hertex Page",
        },
    )
    assert account_response.status_code == 201, account_response.text
    account_id = account_response.json()["id"]
    ciphertext, nonce, key_version = encrypt("page-publish-token")
    async with AsyncSessionLocal() as db:
        account = await db.get(SocialAccount, UUID(account_id))
        account.access_token_ciphertext = ciphertext
        account.access_token_nonce = nonce
        account.access_token_key_version = key_version
        await db.commit()

    calls = []

    async def fake_meta_publish(path, token, payload):
        calls.append((path, token, payload))
        return {"id": "published-page-post-123"}

    monkeypatch.setattr("app.modules.crm.service._meta_publish", fake_meta_publish)
    post_response = await client.post(
        "/api/v1/crm/social/posts",
        headers=auth,
        json={"account_id": account_id, "body": "Approved page update"},
    )
    assert post_response.status_code == 201, post_response.text
    post_id = post_response.json()["id"]
    approved = await client.post(
        f"/api/v1/crm/social/posts/{post_id}/approve", headers=auth
    )
    assert approved.status_code == 200, approved.text

    published = await client.post(
        f"/api/v1/crm/social/posts/{post_id}/publish", headers=auth
    )

    assert published.status_code == 200, published.text
    assert published.json()["external_post_id"] == "published-page-post-123"
    assert calls == [
        (
            "/page-publish-100/feed",
            "page-publish-token",
            {"message": "Approved page update"},
        )
    ]

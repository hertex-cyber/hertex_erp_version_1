import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import decrypt, encrypt
from app.core.exceptions import ValidationError
from app.db.session import AsyncSessionLocal
from app.modules.crm import service as crm_service
from app.modules.crm.models import Lead, SocialAccount, SocialMessage
from app.modules.integrations import social_oauth_router


async def _create_connected_social_account(client, auth, *, channel, external_id, token):
    response = await client.post(
        "/api/v1/crm/social/accounts",
        headers=auth,
        json={
            "channel": channel,
            "external_account_id": external_id,
            "display_name": f"Test {channel}",
        },
    )
    assert response.status_code == 201, response.text
    account_id = response.json()["id"]
    if token:
        ciphertext, nonce, key_version = encrypt(token)
        async with AsyncSessionLocal() as db:
            account = await db.get(SocialAccount, UUID(account_id))
            account.access_token_ciphertext = ciphertext
            account.access_token_nonce = nonce
            account.access_token_key_version = key_version
            await db.commit()
    return account_id


META_TEST_APP_ID = "123456789012345"
META_TEST_CONFIG_ID = "987654321"
META_TEST_SECRET = "test-app-secret"
META_TEST_VERIFY_TOKEN = "test-verify-token"
META_TEST_REDIRECT_URI = (
    "http://hertex.test/api/v1/integrations/social/meta/callback"
)


async def _register_tenant(client, label="meta"):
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


async def _save_meta_config(
    client,
    headers,
    *,
    app_id=META_TEST_APP_ID,
    app_secret=META_TEST_SECRET,
    redirect_uri=META_TEST_REDIRECT_URI,
    config_id=META_TEST_CONFIG_ID,
    verify_token=META_TEST_VERIFY_TOKEN,
):
    response = await client.put(
        "/api/v1/integrations/social/meta/config",
        headers=headers,
        json={
            "app_id": app_id,
            "app_secret": app_secret,
            "redirect_uri": redirect_uri,
            "config_id": config_id,
            "webhook_verify_token": verify_token,
        },
    )
    assert response.status_code == 200, response.text
    return response


@pytest.mark.asyncio
async def test_meta_oauth_requires_server_configuration(client, monkeypatch):
    monkeypatch.setattr(settings, "META_APP_ID", "999999999999999")
    monkeypatch.setattr(settings, "META_APP_SECRET", "platform-env-secret")
    monkeypatch.setattr(settings, "META_OAUTH_CONFIG_ID", "888888888")
    monkeypatch.setattr(
        settings, "META_OAUTH_REDIRECT_URI", "https://platform.example/meta/callback"
    )
    headers, _tenant_id = await _register_tenant(client)

    response = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=headers
    )

    assert response.status_code == 503
    assert "Save Meta app credentials in CRM Social accounts" in response.json()["detail"]


@pytest.mark.asyncio
async def test_meta_config_does_not_expose_platform_environment_credentials(
    client, monkeypatch
):
    monkeypatch.setattr(settings, "META_APP_ID", "999999999999999")
    monkeypatch.setattr(settings, "META_APP_SECRET", "platform-env-secret")
    monkeypatch.setattr(settings, "META_OAUTH_CONFIG_ID", "888888888")
    monkeypatch.setattr(
        settings, "META_OAUTH_REDIRECT_URI", "https://platform.example/meta/callback"
    )
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "platform-verify-token")
    headers, tenant_id = await _register_tenant(client)

    response = await client.get(
        "/api/v1/integrations/social/meta/config", headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "none"
    assert body["configured"] is False
    assert body["app_id"] == ""
    assert body["redirect_uri"] == ""
    assert body["config_id"] == ""
    assert body["app_secret_configured"] is False
    assert body["webhook_verify_token_configured"] is False
    assert "999999999999999" not in response.text
    assert "platform-env-secret" not in response.text
    assert "platform-verify-token" not in response.text

    verify = await client.get(
        f"/api/v1/integrations/meta/webhook/{tenant_id}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "platform-verify-token",
            "hub.challenge": "should-not-verify",
        },
    )
    assert verify.status_code == 403

    raw = json.dumps({"object": "page", "entry": []}).encode()
    signature = "sha256=" + hmac.new(
        b"platform-env-secret", raw, hashlib.sha256
    ).hexdigest()
    webhook = await client.post(
        f"/api/v1/integrations/meta/webhook/{tenant_id}",
        content=raw,
        headers={"x-hub-signature-256": signature},
    )
    assert webhook.status_code == 403


@pytest.mark.asyncio
async def test_meta_oauth_requires_encryption_key(client, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", "weak-dev-key")
    headers, _tenant_id = await _register_tenant(client)
    await _save_meta_config(client, headers)

    response = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=headers
    )

    assert response.status_code == 503
    assert "SETTINGS_ENCRYPTION_KEY" in response.json()["detail"]


@pytest.mark.asyncio
async def test_meta_workspace_config_requires_business_login_config_id(
    client, monkeypatch
):
    monkeypatch.setattr(
        settings,
        "SETTINGS_ENCRYPTION_KEY",
        "test-encryption-key-material-0123456789abcdef",
    )
    headers, _tenant_id = await _register_tenant(client)

    response = await client.put(
        "/api/v1/integrations/social/meta/config",
        headers=headers,
        json={
            "app_id": META_TEST_APP_ID,
            "app_secret": META_TEST_SECRET,
            "redirect_uri": META_TEST_REDIRECT_URI,
            "webhook_verify_token": META_TEST_VERIFY_TOKEN,
        },
    )

    assert response.status_code == 422
    assert "Meta config_id is required" in response.json()["detail"]


@pytest.mark.asyncio
async def test_meta_oauth_connects_assets_and_syncs_signed_inbox_messages(
    client, monkeypatch
):
    monkeypatch.setattr(
        settings,
        "SETTINGS_ENCRYPTION_KEY",
        "test-encryption-key-material-0123456789abcdef",
    )
    auth, _tenant_id = await _register_tenant(client)
    await _save_meta_config(client, auth)

    start = await client.get(
        "/api/v1/integrations/social/meta/connect", headers=auth
    )
    assert start.status_code == 200, start.text
    authorization_url = start.json()["authorization_url"]
    query = parse_qs(urlparse(authorization_url).query)
    state = query["state"][0]
    assert query["client_id"] == [META_TEST_APP_ID]
    assert query["config_id"] == [META_TEST_CONFIG_ID]
    assert query["redirect_uri"] == [META_TEST_REDIRECT_URI]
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

    instagram_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "instagram-200",
                "messaging": [
                    {
                        "sender": {"id": "ig-person-900"},
                        "timestamp": 1797850001000,
                        "message": {"mid": "ig-message-001", "text": "Hi from Instagram"},
                    }
                ],
            }
        ],
    }
    instagram_raw = json.dumps(instagram_payload).encode()
    instagram_signature = "sha256=" + hmac.new(
        b"webhook-signing-secret", instagram_raw, hashlib.sha256
    ).hexdigest()
    instagram_webhook = await client.post(
        "/api/v1/integrations/meta/webhook",
        content=instagram_raw,
        headers={"x-hub-signature-256": instagram_signature},
    )
    assert instagram_webhook.status_code == 200, instagram_webhook.text
    assert instagram_webhook.json()["received"] == 1
    inbox_threads = await client.get("/api/v1/crm/inbox/threads", headers=auth)
    instagram_thread = next(
        item
        for item in inbox_threads.json()["items"]
        if item["conversation_key"] == "instagram:instagram-200:ig-person-900"
    )
    assert instagram_thread["latest_message"] == "Hi from Instagram"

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


@pytest.mark.asyncio
async def test_social_feed_reads_facebook_posts_and_page_can_like_them(client, auth, monkeypatch):
    account_id = await _create_connected_social_account(
        client,
        auth,
        channel="facebook",
        external_id="123456",
        token="page-feed-token",
    )
    calls = []

    async def fake_meta_request(path, token, *, method, params=None):
        calls.append((path, token, method, params))
        if method == "GET":
            return {
                "data": [
                    {
                        "id": "123456_7890",
                        "message": "A Page update",
                        "full_picture": "https://cdn.example.test/post.jpg",
                        "permalink_url": "https://facebook.example.test/post/7890",
                        "created_time": "2026-01-02T03:04:05+0000",
                        "likes": {"summary": {"total_count": 8}},
                        "comments": {"summary": {"total_count": 2}},
                    }
                ],
                "paging": {"cursors": {"after": "next-cursor"}},
            }
        return {"success": True}

    monkeypatch.setattr("app.modules.crm.service._meta_request", fake_meta_request)

    feed_response = await client.get(
        f"/api/v1/crm/social/accounts/{account_id}/posts",
        headers=auth,
        params={"limit": 25},
    )

    assert feed_response.status_code == 200, feed_response.text
    assert feed_response.json() == {
        "items": [
            {
                "id": "123456_7890",
                "text": "A Page update",
                "media_url": "https://cdn.example.test/post.jpg",
                "permalink": "https://facebook.example.test/post/7890",
                "created_at": "2026-01-02T03:04:05+0000",
                "media_type": "image",
                "like_count": 8,
                "comment_count": 2,
            }
        ],
        "next_cursor": "next-cursor",
    }
    assert calls[0][3]["limit"] == "25"
    assert "likes.summary(true)" in calls[0][3]["fields"]

    like_response = await client.post(
        f"/api/v1/crm/social/accounts/{account_id}/posts/123456_7890/like",
        headers=auth,
    )

    assert like_response.status_code == 200, like_response.text
    assert like_response.json() == {"success": True}
    assert calls[0][0:3] == ("/123456/feed", "page-feed-token", "GET")
    assert calls[1][0:3] == ("/123456_7890/likes", "page-feed-token", "POST")


@pytest.mark.asyncio
async def test_instagram_feed_exposes_counts_but_rejects_like_action(client, auth, monkeypatch):
    account_id = await _create_connected_social_account(
        client,
        auth,
        channel="instagram",
        external_id="ig-456",
        token="page-ig-token",
    )
    calls = []

    async def fake_meta_request(path, token, *, method, params=None):
        calls.append((path, token, method, params))
        return {
            "data": [
                {
                    "id": "ig-media-789",
                    "caption": "Instagram caption",
                    "media_type": "IMAGE",
                    "media_url": "https://cdn.example.test/ig.jpg",
                    "permalink": "https://instagram.example.test/p/789",
                    "timestamp": "2026-02-03T04:05:06+0000",
                    "like_count": 12,
                    "comments_count": 3,
                },
                {
                    "id": "ig-video-789",
                    "caption": "Instagram video",
                    "media_type": "VIDEO",
                    "media_url": "https://cdn.example.test/video.mp4",
                    "thumbnail_url": "https://cdn.example.test/video-thumbnail.jpg",
                    "permalink": "https://instagram.example.test/reel/789",
                    "timestamp": "2026-02-04T04:05:06+0000",
                    "like_count": 13,
                    "comments_count": 4,
                },
            ]
        }

    monkeypatch.setattr("app.modules.crm.service._meta_request", fake_meta_request)

    feed_response = await client.get(
        f"/api/v1/crm/social/accounts/{account_id}/posts",
        headers=auth,
    )
    assert feed_response.status_code == 200, feed_response.text
    assert feed_response.json()["items"][0]["like_count"] == 12
    assert feed_response.json()["items"][1]["media_url"] == "https://cdn.example.test/video-thumbnail.jpg"
    assert calls[0][0:3] == ("/ig-456/media", "page-ig-token", "GET")

    like_response = await client.post(
        f"/api/v1/crm/social/accounts/{account_id}/posts/123456_7890/like",
        headers=auth,
    )
    assert like_response.status_code == 422
    assert "does not support liking Instagram" in like_response.json()["detail"]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_meta_request_surfaces_provider_permission_error(monkeypatch):
    class FakeResponse:
        is_success = False

        @staticmethod
        def json():
            return {
                "error": {
                    "code": 10,
                    "message": "Application does not have permission for this action.",
                }
            }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def request(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        "app.modules.crm.service.httpx.AsyncClient",
        lambda **_kwargs: FakeClient(),
    )

    with pytest.raises(
        ValidationError,
        match=r"Meta rejected the request \(code 10\): Application does not have permission",
    ):
        await crm_service._meta_request(
            "/page-id/feed",
            "test-token",
            method="GET",
        )


@pytest.mark.asyncio
async def test_approved_facebook_image_post_uses_page_photos_endpoint(client, auth, monkeypatch):
    account_id = await _create_connected_social_account(
        client,
        auth,
        channel="facebook",
        external_id="page-image-100",
        token="page-image-token",
    )
    calls = []

    async def fake_meta_publish(path, token, payload):
        calls.append((path, token, payload))
        return {"id": "published-page-photo-123"}

    monkeypatch.setattr("app.modules.crm.service._meta_publish", fake_meta_publish)
    post_response = await client.post(
        "/api/v1/crm/social/posts",
        headers=auth,
        json={
            "account_id": account_id,
            "body": "Photo announcement",
            "media_refs": ["https://cdn.example.test/announcement.jpg"],
        },
    )
    assert post_response.status_code == 201, post_response.text
    post_id = post_response.json()["id"]
    approved = await client.post(
        f"/api/v1/crm/social/posts/{post_id}/approve",
        headers=auth,
    )
    assert approved.status_code == 200, approved.text

    published = await client.post(
        f"/api/v1/crm/social/posts/{post_id}/publish",
        headers=auth,
    )

    assert published.status_code == 200, published.text
    assert calls == [
        (
            "/page-image-100/photos",
            "page-image-token",
            {
                "url": "https://cdn.example.test/announcement.jpg",
                "caption": "Photo announcement",
            },
        )
    ]


@pytest.mark.asyncio
async def test_meta_inbox_sync_imports_conversations_and_paginates(client, auth, monkeypatch):
    account_id = await _create_connected_social_account(
        client,
        auth,
        channel="facebook",
        external_id="page-inbox-100",
        token="page-inbox-token",
    )
    calls = []
    now = datetime.now(timezone.utc)

    async def fake_meta_request(path, token, *, method, params=None, json_body=None):
        calls.append((path, token, method, params, json_body))
        if method == "POST":
            return {"message_id": "reply-message-1", "recipient_id": "person-1"}
        if params and params.get("after") == "next-page":
            return {"data": []}
        return {
            "data": [
                {
                    "id": "conversation-1",
                    "participants": {
                        "data": [
                            {"id": "page-inbox-100", "name": "Hertex Page"},
                            {"id": "person-1", "name": "A Customer"},
                        ]
                    },
                    "messages": {
                        "data": [
                            {
                                "id": "message-in",
                                "from": {"id": "person-1"},
                                "message": "Do you have this in stock?",
                                "created_time": (now - timedelta(minutes=2)).isoformat(),
                            },
                            {
                                "id": "message-out",
                                "from": {"id": "page-inbox-100"},
                                "message": "Yes, we do.",
                                "created_time": (now - timedelta(minutes=1)).isoformat(),
                            },
                        ]
                    },
                }
            ],
            "paging": {"cursors": {"after": "next-page"}},
        }

    monkeypatch.setattr(crm_service, "_meta_request", fake_meta_request)

    synced = await client.post(
        "/api/v1/crm/inbox/sync",
        headers=auth,
        json={"cursors": {}},
    )

    assert synced.status_code == 200, synced.text
    assert synced.json()["has_more"] is True
    assert synced.json()["next_cursors"][account_id] == "next-page"
    account_result = next(
        item for item in synced.json()["accounts"] if item["account_id"] == account_id
    )
    assert account_result["messages_added"] == 2
    account_call = next(call for call in calls if call[0] == "/page-inbox-100/conversations")
    assert account_call[0:3] == ("/page-inbox-100/conversations", "page-inbox-token", "GET")
    assert account_call[3]["platform"] == "MESSENGER"
    assert "messages.limit(20)" in account_call[3]["fields"]

    inbox = await client.get("/api/v1/crm/inbox/threads", headers=auth)

    assert inbox.status_code == 200, inbox.text
    thread = next(item for item in inbox.json()["items"] if item["account_id"] == account_id)
    assert thread["participant_name"] == "A Customer"
    assert thread["channel"] == "facebook"
    assert [message["direction"] for message in thread["messages"]] == ["inbound", "outbound"]
    assert thread["latest_message"] == "Yes, we do."

    reply = await client.post(
        "/api/v1/crm/inbox/conversations/reply",
        headers=auth,
        json={
            "account_id": account_id,
            "channel": "facebook",
            "conversation_key": thread["conversation_key"],
            "to": thread["participant_id"],
            "body": "Thanks for asking!",
        },
    )
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"message_id": "reply-message-1", "status": "sent"}
    send_call = next(call for call in calls if call[2] == "POST")
    assert send_call[0:3] == ("/page-inbox-100/messages", "page-inbox-token", "POST")
    assert send_call[4] == {
        "recipient": {"id": "person-1"},
        "messaging_type": "RESPONSE",
        "message": {"text": "Thanks for asking!"},
    }

    updated_inbox = await client.get("/api/v1/crm/inbox/threads", headers=auth)
    updated_thread = next(
        item for item in updated_inbox.json()["items"] if item["account_id"] == account_id
    )
    assert updated_thread["latest_message"] == "Thanks for asking!"
    assert updated_thread["messages"][-1]["direction"] == "outbound"

    async with AsyncSessionLocal() as db:
        inbound = await db.scalar(
            select(SocialMessage).where(
                SocialMessage.account_id == UUID(account_id),
                SocialMessage.external_message_id == "message-in",
            )
        )
        inbound.posted_at = now - timedelta(hours=25)
        await db.commit()
    expired_reply = await client.post(
        "/api/v1/crm/inbox/conversations/reply",
        headers=auth,
        json={
            "account_id": account_id,
            "channel": "facebook",
            "conversation_key": thread["conversation_key"],
            "to": thread["participant_id"],
            "body": "This reply is outside the messaging window.",
        },
    )
    assert expired_reply.status_code == 403
    assert "within 24 hours" in expired_reply.json()["detail"]

    next_page = await client.post(
        "/api/v1/crm/inbox/sync",
        headers=auth,
        json={"cursors": synced.json()["next_cursors"]},
    )

    assert next_page.status_code == 200, next_page.text
    assert next_page.json()["has_more"] is False
    assert any(
        call[0] == "/page-inbox-100/conversations"
        and call[3].get("after") == "next-page"
        for call in calls
    )


@pytest.mark.asyncio
async def test_instagram_inbox_sync_uses_linked_facebook_page(client, auth, monkeypatch):
    account_id = await _create_connected_social_account(
        client,
        auth,
        channel="instagram",
        external_id="ig-inbox-100",
        token="page-ig-inbox-token",
    )
    async with AsyncSessionLocal() as db:
        account = await db.get(SocialAccount, UUID(account_id))
        account.provider_metadata = {"facebook_page_id": "page-linked-100"}
        await db.commit()
    calls = []
    now = datetime.now(timezone.utc)

    async def fake_meta_request(path, token, *, method, params=None, json_body=None):
        calls.append((path, token, method, params, json_body))
        if method == "POST":
            return {"message_id": "ig-reply-1", "recipient_id": "ig-person-1"}
        return {
            "data": [
                {
                    "id": "ig-conversation-1",
                    "participants": {
                        "data": [
                            {"id": "ig-inbox-100", "username": "Hertex"},
                            {"id": "ig-person-1", "username": "customer"},
                        ]
                    },
                    "messages": {
                        "data": [
                            {
                                "id": "ig-message-1",
                                "from": {"id": "ig-person-1"},
                                "message": "Is this available?",
                                "created_time": (now - timedelta(minutes=2)).isoformat(),
                            }
                        ]
                    },
                }
            ]
        }

    monkeypatch.setattr(crm_service, "_meta_request", fake_meta_request)

    response = await client.post(
        "/api/v1/crm/inbox/sync",
        headers=auth,
        json={"cursors": {}},
    )

    assert response.status_code == 200, response.text
    account_call = next(
        call for call in calls if call[0] == "/page-linked-100/conversations"
    )
    assert account_call[0:3] == (
        "/page-linked-100/conversations",
        "page-ig-inbox-token",
        "GET",
    )
    assert account_call[3]["platform"] == "INSTAGRAM"
    inbox = await client.get("/api/v1/crm/inbox/threads", headers=auth)
    thread = next(item for item in inbox.json()["items"] if item["account_id"] == account_id)
    assert thread["channel"] == "instagram"
    assert thread["participant_name"] == "customer"
    assert thread["latest_message"] == "Is this available?"
    reply = await client.post(
        "/api/v1/crm/inbox/conversations/reply",
        headers=auth,
        json={
            "account_id": account_id,
            "channel": "instagram",
            "conversation_key": thread["conversation_key"],
            "to": thread["participant_id"],
            "body": "Yes, it is available.",
        },
    )
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"message_id": "ig-reply-1", "status": "sent"}
    send_call = next(call for call in calls if call[2] == "POST")
    assert send_call[0:3] == (
        "/page-linked-100/messages",
        "page-ig-inbox-token",
        "POST",
    )
    assert send_call[4]["recipient"] == {"id": "ig-person-1"}

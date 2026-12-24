# CRM social account setup

The CRM connects Facebook Pages, linked Instagram professional accounts, and WhatsApp Business phone numbers through Meta OAuth. OAuth credentials and provider tokens must remain server-side; never add them to frontend settings or commit populated environment files.

## Backend configuration

Set these variables in the backend's secret environment:

| Variable | Purpose |
| --- | --- |
| `META_GRAPH_API_VERSION` | Supported Graph API version, for example `v23.0` |
| `META_APP_SECRET` | Legacy global webhook signing secret only; workspace Meta OAuth never falls back to it |
| `META_WEBHOOK_VERIFY_TOKEN` | Legacy global webhook verification token only; workspace webhook verification never falls back to it |
| `SETTINGS_ENCRYPTION_KEY` | Unique random key of at least 32 characters used to encrypt connected provider tokens and workspace Meta credentials |
| `FRONTEND_BASE_URL` | CRM web app origin; OAuth returns to `/crm/social/accounts` |

Meta app credentials are **workspace-scoped**. Save the app ID, app secret, OAuth redirect URI, Facebook Login configuration ID and webhook verify token under **CRM → Social accounts → Meta app configuration**. Do not place a shared or demo Meta app in the backend environment: tenants without their own saved configuration must configure one before OAuth or tenant webhooks work.

Use the same exact callback URL in the Meta app's Facebook Login / OAuth redirect allowlist. Production callback and webhook URLs must be publicly reachable over HTTPS. Do not expose the app secret or encryption key in the browser.
Generate the encryption key with a cryptographically secure random generator (for example, `openssl rand -hex 32`) and store it in the backend secret manager. The OAuth endpoint refuses to start when this key is missing or shorter than 32 characters.

## Meta app configuration

1. Enable the Meta products required by your organization: Facebook Login for Business, Webhooks, Instagram, and WhatsApp as applicable.
2. Under **Facebook Login for Business → Configurations**, create a **User access token** configuration. Select the assets and permissions the CRM needs. For the social-post feed and publishing features, include Page read/publish/engagement access (`pages_read_engagement`, `pages_read_user_content`, `pages_manage_posts`, and `pages_manage_engagement`) and Instagram basic access/content publishing (`instagram_basic` and `instagram_content_publish`). For the unified inbox, include Page messaging permissions (`pages_messaging` and `pages_manage_metadata`) and Instagram messaging access (`instagram_manage_messages`). Add lead and WhatsApp permissions only for the other CRM features being used. Copy its Configuration ID into the workspace Meta app configuration.
3. Use the same workspace OAuth redirect URI in the configuration. Meta allows localhost callbacks in Development mode; production must use a public HTTPS callback.
4. Configure the Webhooks callback using the tenant-specific URL shown in **Meta app configuration**, for example `https://<backend-host>/api/v1/integrations/meta/webhook/<tenant-id>`, and enter the workspace webhook verify token.
5. Subscribe the app to the Page `leadgen` and `messages` fields; enable Instagram messaging fields and WhatsApp `messages` for the assets being connected.
6. Confirm the Facebook Page, linked Instagram professional account, and WhatsApp Business assets are available to the Meta user completing consent.

Meta may require app review, business verification, and advanced access before production users can grant all requested permissions. An OAuth connection can report partial success if an asset or webhook subscription is unavailable; the CRM surfaces these warnings.

## Connect and verify

1. Apply the Alembic migrations through `c3d4e5f6a7b8`; do not use automatic table creation for production.
2. Restart the backend after configuring the environment.
3. In the CRM, open **Social Accounts** and choose **Connect Meta account**. Complete consent in Meta.
4. Verify the expected assets appear as connected. Access tokens are encrypted at rest and are not returned by the account API.
5. Open **Unified Inbox** and choose **Sync Meta chats** to import available Facebook Messenger and Instagram history. Use **Load more Meta chats** until no more pages are available. New Facebook, Instagram, and WhatsApp messages are stored from Meta webhooks and appear in an open inbox within about five seconds.
6. To reply from the inbox, grant the signed-in user `crm.inbox.reply`. Facebook and Instagram replies use the connected account's Page access token. Send a new message from the other account first; Meta permits standard replies only within 24 hours of the customer's latest message. WhatsApp replies require the customer's opt-in.
7. For publishing, create a draft and follow the existing approval workflow. Facebook supports text or one publicly accessible HTTPS image; Instagram supports one publicly accessible HTTPS image with a caption.
8. Open **Social Posts** to load recent posts from a connected Facebook Page or Instagram professional account. Facebook Page likes can be performed from the CRM when `pages_manage_engagement` is granted. Instagram like counts are displayed, but Meta's Instagram API does not provide an endpoint to like media.

WhatsApp messages appear in the Unified Inbox when captured by the WhatsApp webhook; the WhatsApp Cloud API does not provide this implementation with a historical conversation import. WhatsApp sending uses a connected WhatsApp Business phone asset and the existing messaging workflow. Social post publishing is not supported for WhatsApp.

## Operational limits

- Local development URLs such as `localhost` and `127.0.0.1` are not reachable by Meta webhooks. Use a secured HTTPS tunnel only for controlled development tests.
- The webhook must target the same backend used by the inbox. A local frontend using its local API database will not see events delivered only to the production backend.
- Tokens may be revoked or lose permissions at Meta. Reconnect the affected account after access is restored.
- Meta inbox replies are limited to the 24-hour standard messaging window. If Meta rejects a send, the inbox displays the provider error; the customer must message again before a new standard reply can be sent after the window expires.
- Meta app approval, production domain/DNS/TLS, provider credentials, and real account consent are external setup steps; automated tests mock Graph API responses and cannot certify them.
- Ensure reverse-proxy/access logs redact OAuth callback query parameters such as `code` and `state`.

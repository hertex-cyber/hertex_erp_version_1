# CRM social account setup

The CRM connects Facebook Pages, linked Instagram professional accounts, and WhatsApp Business phone numbers through Meta OAuth. OAuth credentials and provider tokens must remain server-side; never add them to frontend settings or commit populated environment files.

## Backend configuration

Set these variables in the backend's secret environment:

| Variable | Purpose |
| --- | --- |
| `META_APP_ID` | Meta developer app ID |
| `META_APP_SECRET` | Meta developer app secret |
| `META_OAUTH_REDIRECT_URI` | Exact public backend callback URL, ending in `/api/v1/integrations/social/meta/callback` |
| `META_OAUTH_CONFIG_ID` | Configuration ID created under Facebook Login for Business; the configuration contains the permissions/assets requested by the CRM |
| `META_GRAPH_API_VERSION` | Supported Graph API version, for example `v23.0` |
| `META_WEBHOOK_VERIFY_TOKEN` | Random verification string used when Meta validates the webhook |
| `SETTINGS_ENCRYPTION_KEY` | Unique random key of at least 32 characters used to encrypt connected provider tokens |
| `FRONTEND_BASE_URL` | CRM web app origin; OAuth returns to `/crm/social/accounts` |

Use the same exact callback URL in the Meta app's Facebook Login / OAuth redirect allowlist. Production callback and webhook URLs must be publicly reachable over HTTPS. Do not expose the app secret or encryption key in the browser.
Generate the encryption key with a cryptographically secure random generator (for example, `openssl rand -hex 32`) and store it in the backend secret manager. The OAuth endpoint refuses to start when this key is missing or shorter than 32 characters.

## Meta app configuration

1. Enable the Meta products required by your organization: Facebook Login for Business, Webhooks, Instagram, and WhatsApp as applicable.
2. Under **Facebook Login for Business → Configurations**, create a **User access token** configuration. Select the assets and permissions the CRM needs, including Page listing/management and lead retrieval, Instagram basic access/messaging/content publishing, and WhatsApp Business management/messaging. Copy its Configuration ID into `META_OAUTH_CONFIG_ID`.
3. Use the same callback URL from `META_OAUTH_REDIRECT_URI` in the configuration. Meta allows localhost callbacks in Development mode; production must use a public HTTPS callback.
4. Configure the Webhooks callback as `https://<backend-host>/api/v1/integrations/meta/webhook` and enter the same value as `META_WEBHOOK_VERIFY_TOKEN`.
5. Subscribe the app to the Page `leadgen` and `messages` fields; enable Instagram messaging fields and WhatsApp `messages` for the assets being connected.
6. Confirm the Facebook Page, linked Instagram professional account, and WhatsApp Business assets are available to the Meta user completing consent.

Meta may require app review, business verification, and advanced access before production users can grant all requested permissions. An OAuth connection can report partial success if an asset or webhook subscription is unavailable; the CRM surfaces these warnings.

## Connect and verify

1. Apply the Alembic migrations through `c3d4e5f6a7b8`; do not use automatic table creation for production.
2. Restart the backend after configuring the environment.
3. In the CRM, open **Social Accounts** and choose **Connect Meta account**. Complete consent in Meta.
4. Verify the expected assets appear as connected. Access tokens are encrypted at rest and are not returned by the account API.
5. Send test Page/Instagram messages and a test lead form submission; confirm messages appear in the CRM inbox and the lead appears in CRM Leads.
6. For publishing, create a draft and follow the existing approval workflow. Facebook supports text posts; Instagram publishing requires a publicly accessible HTTPS image URL.

WhatsApp messaging uses a connected WhatsApp Business phone asset and the existing WhatsApp conversation workflow. Social post publishing is not supported for WhatsApp.

## Operational limits

- Local development URLs such as `localhost` and `127.0.0.1` are not reachable by Meta webhooks. Use a secured HTTPS tunnel only for controlled development tests.
- Tokens may be revoked or lose permissions at Meta. Reconnect the affected account after access is restored.
- Meta app approval, production domain/DNS/TLS, provider credentials, and real account consent are external setup steps; automated tests mock Graph API responses and cannot certify them.
- Ensure reverse-proxy/access logs redact OAuth callback query parameters such as `code` and `state`.

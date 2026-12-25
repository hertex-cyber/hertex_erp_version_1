# 11B — WhatsApp Automation Runbook

Operational, security, rollout, and troubleshooting guide for tenant-scoped Meta WhatsApp accounts, template approval, opted-in campaign sends, and webhook processing.

## 1. Architecture Boundaries

- **Integrations** owns `WhatsAppAccount`, encrypted tokens, Graph API adapters, webhook verification, template sync, account health, and outbound message delivery.
- **Marketing** owns segments, templates/template versions, campaign approval/launch/execution, recipient ledgers, suppression, and reports.
- **CRM** owns leads/contacts/consent/inbox messages. WhatsApp opt-out (`STOP`, `UNSUBSCRIBE`, etc.) updates consent and creates a marketing suppression.
- Account tokens are tenant-scoped and encrypted at rest. Do not use global `WHATSAPP_TOKEN`/`WHATSAPP_PHONE_NUMBER_ID` in multi-tenant production paths.

## 2. Required Configuration

Global deployment settings (`backend/.env` or secret manager):

- `SETTINGS_ENCRYPTION_KEY` — required non-empty secret encryption key; use the configured key ring when rotating.
- `META_APP_SECRET` — global Meta app secret for global webhook verification.
- `WHATSAPP_VERIFY_TOKEN` — verification token for the legacy global webhook.
- `WHATSAPP_API_BASE=https://graph.facebook.com`, `WHATSAPP_API_VERSION=v23.0` (or approved version).
- `WHATSAPP_DEFAULT_COUNTRY_CODE=91` for normalizing local phone numbers.
- `INTEGRATION_LIVE_CALLS_ENABLED=true` in live environments; leave false in tests/dev.
- `WHATSAPP_SIMULATED=false` in live environments. Simulation is for local testing only.
- `WHATSAPP_TEMPLATE_APPROVAL_REQUIRED=true`.
- `READINESS_REQUIRE_REDIS=true` in live environments so `/health/ready` fails when either the database or Redis is unavailable. Tests set this false only when Redis is not available.

Tenant settings (Settings UI/API):

- `features.module.marketing.whatsapp.enabled` — kill switch for account management and campaign actions. Default: `true`.
- `marketing.whatsapp.consent_expiry_days` — maximum age of WhatsApp marketing opt-in consent. Default: `365`.
- `marketing.whatsapp.default_language` — default template language. Default: `en`.
- `integrations.meta.app_id`, `integrations.meta.app_secret`, `integrations.meta.webhook_verify_token` — tenant Meta app/OAuth/webhook credentials.
- Use tenant `integrations.meta.app_secret` with tenant webhook URL; otherwise use global `META_APP_SECRET` with global URL.

Never commit real tokens, app secrets, or encryption keys. Tenant access tokens are write-only in the API and activity logs/settings history must never contain secret values.

## 3. Meta App Setup

1. Create/configure a Meta app with WhatsApp product and permissions:
   - `whatsapp_business_messaging`
   - `whatsapp_business_management`
   - `business_management` where `me/whatsapp_business_accounts` discovery is needed.
2. Configure webhook callback:
   - Global: `https://<api-host>/api/v1/integrations/whatsapp/webhook`
   - Tenant-scoped: `https://<api-host>/api/v1/integrations/whatsapp/webhook/<tenant_id>`
3. Verification token:
   - Global webhook uses `WHATSAPP_VERIFY_TOKEN`.
   - Tenant webhook uses tenant `integrations.meta.webhook_verify_token`.
4. Subscribe webhook fields: `messages`, `message_template_status_update`, and account/quality fields supported by the Meta app.
5. Configure OAuth redirect URI matching tenant `integrations.meta.redirect_uri`. OAuth discovery may create/update accounts and bindings; manual connection remains available.

## 4. Database Migration

Migration revision: `d1e2f3a4b5c6_whatsapp_automation.py`.

Before deployment:

1. Back up PostgreSQL and verify restore path.
2. Run migration in a staging clone first:
   ```bash
   cd backend
   .venv/bin/alembic upgrade head
   ```
3. Verify current revision:
   ```bash
   .venv/bin/alembic current
   ```
4. Confirm existing WhatsApp tables and `integration_whatsapp_accounts` indexes/constraints exist. This migration adds account table and marketing/template/send/recipient columns; do not apply to SQLite production.
5. Test rollback in staging only; production rollback should be application rollback plus forward-fix because dropping columns can lose provider state:
   ```bash
   .venv/bin/alembic downgrade a9b8c7d6e5f4
   ```
6. Restore drill and upgrade again before declaring the migration safe:
   ```bash
   pg_dump "$DATABASE_URL_PLAIN" -Fc -f whatsapp-before.dump
   pg_dump "$DATABASE_URL_PLAIN" --format=plain -f whatsapp-before.sql
   # downgrade, verify integration_whatsapp_accounts is gone and alembic_version is a9b8c7d6e5f4
   .venv/bin/alembic upgrade head
   # restore the dump into a fresh staging database/schema, then verify tables and alembic_version
   .venv/bin/alembic current
   ```

**Verified drill (2026-12-25, PostgreSQL 16.14):** the complete 57-migration chain upgraded to `d1e2f3a4b5c6`; downgrade to `a9b8c7d6e5f4` removed `integration_whatsapp_accounts`; backup restore recreated the schema and returned `alembic_version` to `d1e2f3a4b5c6`. When restoring a dump produced by a newer `pg_dump` into an older PostgreSQL server, filter client-version-only settings such as `transaction_timeout` from the plain SQL restore; prefer matching client/server major versions for production restores.

## 5. Rollout Procedure

1. Deploy code and apply migration.
2. Start API and worker processes; ensure marketing sweep worker (`app.tasks.marketing_sweeps`) is running because it calls `launch_due_campaigns` and then `process_due_campaigns` every 60 seconds. Example:
   ```bash
   cd backend
   .venv/bin/celery -A app.workers.celery_app:celery_app worker --beat --loglevel=INFO
   ```
   For multi-replica production, run one dedicated beat process and separate workers. Confirm task `hertex.marketing.dispatch` and beat entry `marketing-campaign-dispatch` are present.
3. Probe `/health` (liveness) and `/health/ready` (database required; Redis required when `READINESS_REQUIRE_REDIS=true`). `503` means dependency unavailable, not API liveness failure.
4. Keep `features.module.marketing.whatsapp.enabled` disabled for pilot tenants until configuration is verified.
5. Pilot tenant setup:
   - Confirm tenant app secret/verify token/redirect URI.
   - Connect WABA/phone account manually or via OAuth.
   - Call account Validate and fix token, WABA, or permissions errors before proceeding.
   - Confirm webhook subscription via Subscribe webhooks; validate returns `webhook_subscribed=true`.
   - Refresh status and verify quality rating, messaging limit tier, and provider metadata health.
6. Create a simple template, submit to Meta, wait for approved status. For imported/synced templates, remap `param_N` placeholders to allowed variables (`name`, `phone`, `company_name`, `campaign_name`, `code`, `title`, `unsubscribe_url`, etc.).
7. Create a small opted-in lead segment and WhatsApp campaign:
   - Approve campaign.
   - Send test message to one opted-in lead.
   - Launch campaign; process batch; verify provider message ID and delivery ledger.
   - Simulate/confirm sent, delivered, read status updates in webhook logs and ledger.
   - Send `STOP` from test phone and confirm suppression/opt-out is recorded and future send is skipped.
8. Enable feature flag and expand to additional tenants in batches.
9. Monitor delivery failures, dead letters, webhook signature failures, account restrictions/quality changes, campaign rate limits, and `/health/ready`.

## 6. Operating Notes

- Approved campaigns with `scheduled_at <= now` are auto-launched by the marketing sweep before processing. Invalid scheduled campaigns are marked `failed` with `last_error`; fix and reschedule/recreate.
- Campaign sending uses the tenant default active WhatsApp account when a campaign omits `whatsapp_account_id`; explicit account is preferred.
- Campaign rate limiting is per tenant WhatsApp account (`rate_limit_per_minute`), not only per campaign.
- Automatic retries use campaign backoff plus provider `Retry-After` when present. Exponential backoff applies; dead letters after `max_attempts`.
- Stale `sending` locks older than 15 minutes are recovered and retried.
- `execute_campaign` locks the campaign row and selects due recipients with `FOR UPDATE SKIP LOCKED` on PostgreSQL, so concurrent workers do not send the same recipient twice. Verified with the opt-in PostgreSQL concurrency test below.
- Meta webhook statuses are monotonic: late `sent`/`delivered` events do not downgrade `read`; late failures do not overwrite delivered/read/terminal states.
- Approved template sends require recorded opt-in for marketing; free-form messages retain session-window rules. `STOP` revokes consent and suppresses.
- Health webhook restrictions can auto-pause running campaigns. Review `campaign.last_error` and account provider metadata before resuming.
- Pausing/resuming controls dispatch; replay re-queues only failed/dead-letter recipients.
- If feature flag is disabled while a campaign is running, the worker pauses it with `last_error`.

## 7. Troubleshooting

| Symptom | Checks / action |
| --- | --- |
| Account connect returns 403 feature disabled | Enable `features.module.marketing.whatsapp.enabled` for tenant scope. |
| Webhook verification fails (403) | Match Meta verify token to global `WHATSAPP_VERIFY_TOKEN` or tenant `integrations.meta.webhook_verify_token`; confirm callback URL includes correct tenant path. |
| Webhook events rejected as invalid signature | Use tenant `integrations.meta.app_secret` (not just global) for tenant URL; confirm Meta app secret corresponds to the app sending events. Check reverse proxy does not alter raw request body. |
| Account validate says missing webhook subscription | Call `POST /api/v1/integrations/whatsapp/accounts/{id}/subscribe` after confirming app permissions; then revalidate. |
| Token invalid/expired | Reconnect account via OAuth or manual connect; manually connected tokens must be permanent System User tokens. |
| Template launch blocked | Template version must be locally approved and `provider_status=approved`; provider name required. Check mapping errors from campaign preview and remap synced `param_N` values. |
| `unsupported variables` error | PATCH template `parameter_mapping` with allowed variables in `{{1}}`, `{{2}}` placeholder order. |
| Recipients skipped `missing_template_parameters` | Ensure segment/lead variables include every name in template body mapping (`name`, `phone`, `email`, `company_name`, `code`, `title`, `campaign_name`, `unsubscribe_url`); test send with required JSON variables. |
| No delivery status updates | Verify `messages` webhook field subscription, tenant/global URL, Meta signature, worker logs, and inbound `WhatsApp` status webhook logs. |
| Campaign paused unexpectedly | Check `campaign.last_error`; likely account restriction/quality health webhook or feature kill switch. Fix account/settings then resume. |
| Account restriction/quality red | Refresh account, review Meta business/phone status in WhatsApp Manager; paused campaigns should not be resumed until restriction is cleared. |
| Campaign sends throttled | Compare recent send count with `rate_limit_per_minute` per account; worker naturally retries later. |
| Recipient failed permanently | Inspect ledger provider error code/detail. Fix issue then replay recipient; dead letters can be replayed. |
| Double messages after retry | Check provider message ID/idempotency logs. Sends are recorded by recipient idempotency key; investigate timeout-after-accept cases before replaying. |

Useful requests:

```bash
# Account list / refresh / subscribe / validate
curl -H "Authorization: Bearer <token>" "$API/api/v1/integrations/whatsapp/accounts"
curl -X POST -H "Authorization: Bearer <token>" "$API/api/v1/integrations/whatsapp/accounts/<id>/refresh"
curl -X POST -H "Authorization: Bearer <token>" "$API/api/v1/integrations/whatsapp/accounts/<id>/subscribe"
curl -X POST -H "Authorization: Bearer <token>" "$API/api/v1/integrations/whatsapp/accounts/<id>/validate"

# Campaign preview / launch / process / report / ledger
curl -H "Authorization: Bearer <token>" "$API/api/v1/marketing/campaigns/<id>/preview"
curl -X POST -H "Authorization: Bearer <token>" "$API/api/v1/marketing/campaigns/<id>/launch"
curl -X POST -H "Authorization: Bearer <token>" "$API/api/v1/marketing/campaigns/<id>/process"
curl -H "Authorization: Bearer <token>" "$API/api/v1/marketing/campaigns/<id>/report"
```

## 8. Live Meta Smoke Procedure

Never place a production token in frontend state, logs, or committed files. Use an opt-in environment injection for the smoke run:

```bash
cd backend
WHATSAPP_SMOKE_ACCESS_TOKEN="<system-user-token>" \
WHATSAPP_SMOKE_PHONE_NUMBER_ID="<phone-number-id>" \
WHATSAPP_SMOKE_WABA_ID="<waba-id>" \
.venv/bin/python scripts/whatsapp_live_smoke.py
```

The default run is read-only: it verifies the phone number metadata and lists up to 20 templates with approved counts. No message is sent unless all of the following are supplied:

```bash
WHATSAPP_SMOKE_ACCESS_TOKEN="<token>" \
WHATSAPP_SMOKE_PHONE_NUMBER_ID="<phone-number-id>" \
WHATSAPP_SMOKE_WABA_ID="<waba-id>" \
WHATSAPP_SMOKE_TO="<consented-e164-test-number>" \
.venv/bin/python scripts/whatsapp_live_smoke.py \
  --send-template "<approved-template-name>" --language en_US \
  --variable "Smoke Test" --confirm-send
```

The script prints only metadata/result fields and exits non-zero on failed checks or send failure. Record the smoke run in the rollout ticket; clean up the test recipient's suppression/consent state afterward if the test uses `STOP`.

## 9. Security Checklist

- Encryption key present and stable across API/worker replicas; rotate with key ring and rewrap tokens before retiring old key.
- Tenant isolation tests pass for account access, campaigns/templates/segments, webhook tenant resolution, and recipient replay.
- Only admin/marketing manager roles can manage accounts, approve campaigns, or change mappings; marketing agents have read/process permissions only. Verify actual `permissions_catalog.py` role templates after upgrades.
- Never expose access tokens in responses, logs, audit payloads, or frontend state.
- Enforce webhook signature verification for both global and tenant routes; reject missing/invalid secrets.
- Feature kill switch tested per tenant.
- Audit log enabled for template submit/approve, campaign approve/launch/test/replay, opt-outs, and suppression creation.
- Tenant isolation regression test (`test_whatsapp_accounts_are_tenant_isolated_and_token_is_write_only`) must pass after any account/router change.

## 10. Verification Commands

```bash
cd backend
.venv/bin/python -m compileall -q app
.venv/bin/python -m pytest app/tests/test_whatsapp_automation.py app/tests/test_whatsapp_production.py app/tests/test_phase5_marketing.py app/tests/test_integrations.py app/tests/test_social_connections.py app/tests/test_crm_end_to_end.py -q

# Optional PostgreSQL concurrency test; run against a migrated schema/database.
WHATSAPP_POSTGRES_TEST_URL='postgresql+asyncpg://user@/database?host=/var/run/postgresql' \
  .venv/bin/python -m pytest app/tests/test_whatsapp_postgres_concurrency.py -q

cd frontend
npm run build
npm test -- --run
```

Production test coverage includes: HTTP adapter success/Graph error/`Retry-After`/network failure via `httpx.MockTransport`; `/health/ready` database and required-Redis behavior; Celery registration and launch-then-process dispatch; tenant-isolated account access and write-only tokens; scheduled launch; monotonic webhook status mapping; and PostgreSQL concurrent-worker deduplication.

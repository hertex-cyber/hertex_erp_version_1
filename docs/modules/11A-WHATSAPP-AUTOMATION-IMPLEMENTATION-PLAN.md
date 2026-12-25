# 11A — WhatsApp Automation Implementation Plan

**Module owner:** Marketing / Integrations
**Status:** Implementation plan (not yet implemented)
**Date:** 2026-12-25

---

## 1. Goal and scope

Enable tenant-scoped WhatsApp automation in Hertex ERP:

- Connect each tenant's own Meta WhatsApp Business Account (WABA) and phone number.
- Create/sync Meta-verified message templates (utility, marketing, authentication) and only send approved versions.
- Run bulk WhatsApp campaigns against existing marketing segments using verified templates, with recipient-level tracking and retries.
- Receive Meta delivery/read/failure callbacks and handle inbound opt-outs.
- Enforce tenant isolation, consent, suppression, rate limits, and auditability.

**In scope (v1):**
- Tenant-scoped WABA/phone-number connection and credential resolution.
- Meta template submission/sync/approval lifecycle.
- WhatsApp template parameter mapping and payload builder.
- Bulk campaign execution using the existing marketing campaign/recipient/send ledger.
- Delivery status webhook processing and opt-out/STOP handling.
- Marketing UI for WhatsApp templates, campaigns, and recipient reporting.

**Out of scope (v1):**
- WhatsApp free-form chatbot/flow builder.
- Voice/media upload beyond Meta header media URLs.
- Billing/usage invoicing for Meta conversation charges.
- Non-Meta WhatsApp providers.

---

## 2. Current codebase state (verified)

| Area | Existing implementation | Gap for WhatsApp automation |
|---|---|---|
| Marketing models | `backend/app/modules/marketing/models.py`: `Campaign`, `CampaignSend`, `CampaignRecipient`, `MarketingTemplate`, `MarketingTemplateVersion`, `MarketingSuppression`, `Segment`. Templates already have `provider_template_name`, `provider_status`, approval status. Campaigns already have `template_version_id`, snapshots, batch/rate settings, retry settings. | Template version lacks Meta template ID, language/component payload, category, ordered parameter mapping, and rejection/sync details. Campaign/send does not select a specific WhatsApp phone-number account. |
| Campaign execution | `backend/app/modules/marketing/service.py`: `campaign_approve`, `campaign_launch`, `execute_campaign`, `process_due_campaigns`, `evaluate_recipient`. Recipients are unique per `(tenant_id, campaign_id, idempotency_key)` and track attempts/locks/statuses. | No WhatsApp-account-scoped rate limiting, no Celery per-recipient dispatch, no Meta template payload construction, and no delivery webhook updates. `execute_campaign` currently calls `send_message` inline from the beat task. |
| WhatsApp adapter | `backend/app/modules/integrations/adapters.py` `WhatsAppCloudAdapter`: uses global `WHATSAPP_TOKEN`/`WHATSAPP_PHONE_NUMBER_ID` fallback, hardcodes language `en`, sends one body parameter containing the whole rendered body, and falls back to free-text payload when no template name is present. Degrades to `simulated` without credentials. | Must accept per-tenant credentials/account, language code, ordered positional template parameters, and header/body/button components. Marketing sends must require a verified template; no silent free-text fallback. |
| Tenant WhatsApp connection | `SocialAccount` rows for channel `whatsapp` are created by Meta OAuth sync (`social_oauth_router.py`) with `external_account_id = phone_number_id`, encrypted OAuth token, and `metadata = {waba_id, display_phone_number}`. `integrations/service.py:send_message` picks the first active WhatsApp `SocialAccount` for the tenant and resolves token via `core.crypto.decrypt`. | Selection is implicit ("first active account"), WABA metadata is not modeled explicitly, no token refresh/sync/quality/limit tracking, and no connection health validation. |
| Templates UI/API | Marketing Template CRUD and version approval exist in marketing router/schemas and `frontend/src/pages/resources/marketing.jsx`; approval is local only. | No Meta create/list/status sync, no provider approval gate, no component/parameter mapping UI, no test send. |
| Webhooks | `backend/app/modules/integrations/router.py`: `/api/v1/integrations/whatsapp/webhook` verifies global `META_APP_SECRET`, resolves tenant via `ChannelBinding`, ingests inbound messages into CRM, records deduped `WebhookEvent`. Meta social webhooks support tenant path `/meta/webhook/{tenant_id}` with tenant app secret/webhook verify token. | WhatsApp webhook does not handle `statuses` callbacks, template status update events, tenant-specific verify token/app secret, or opt-out keyword processing. It resolves tenant but does not map provider message IDs back to `CampaignRecipient`/`CampaignSend`. |
| Consent/suppression | `evaluate_recipient` and `send_message` enforce `ConsentRecord`, 24h WhatsApp window rules, and `MarketingSuppression`. `_whatsapp_consent` currently applies a 24h freshness rule to `opted_in` consent even for template sends. | Meta templates can be sent outside the 24h customer-service window when valid opt-in exists. Consent policy must distinguish template sends from free-form/session messages. STOP/unsubscribe keywords must update consent + suppression. |
| Workers/tasks | `backend/app/tasks/marketing_sweeps.py` runs `hertex.marketing.dispatch` every 60s calling `process_due_campaigns`. `workers/tasks.py` has placeholder `hertex.process_campaign_send`. Celery app configured with Redis. | Need durable fan-out/recipient execution, per-account throttling, stale-lock recovery, and idempotent retries. |
| Permissions/settings | `permissions_catalog.py` has `marketing.*` permissions; settings registry has tenant `integrations.meta.*` secrets (`app_id`, `app_secret`, `redirect_uri`, `config_id`, `webhook_verify_token`). Env has global `WHATSAPP_*` and `META_*`. | Add WhatsApp-specific permissions and tenant settings/account validation. Avoid global credentials in multi-tenant production paths. |

---

## 3. Target architecture

```
Meta OAuth / manual connect
        │
        ▼
WhatsAppAccount (tenant-scoped, backed by SocialAccount or dedicated model)
        │  encrypted token, waba_id, phone_number_id, limits/quality
        ▼
WhatsAppService (integrations module)
  ├── get_tenant_account / validate credentials
  ├── sync_templates / submit_template / fetch_template_status
  ├── build_template_payload(components, ordered params)
  ├── send_template_message(...)
  └── map_webhook_status(...)
        │
        ├──────────────► MarketingTemplateVersion (Meta template metadata + mapping)
        │
        ▼
Campaign (segment + approved template version + account + schedule)
        │ approve
        ▼
CampaignSend (batch/run) ──► CampaignRecipient ledger
        │                         │
        │ Celery/beat dispatch    │ status updates from webhook
        ▼                         ▼
Meta Cloud API             WebhookEvent + ChannelMessage + CampaignSend counters
```

**Ownership boundaries:**
- Marketing owns campaigns, segments, template versions, recipient/send ledger, suppression/reporting.
- Integrations owns tenant Meta/WhatsApp accounts, token resolution, Graph API calls, webhook verification/ingestion, and provider adapters.
- CRM owns Lead/Contact identity, consent records, and inbox conversations.
- Workers own async fan-out, retries, and scheduled processing.

---

## 4. Data model changes

Add one Alembic migration under `backend/alembic/versions/`. Prefer extending existing models; add new model only if needed.

### 4.1 Tenant WhatsApp account

**Recommended:** reuse `SocialAccount` for OAuth-connected accounts and add explicit provider metadata columns (or a dedicated `WhatsAppAccount` table one-to-one with `SocialAccount` if manual credentials must be supported independently).

Minimum fields:
- `tenant_id` (existing)
- `channel = 'whatsapp'` (existing)
- `external_account_id` = Meta `phone_number_id` (existing)
- `access_token_ciphertext`, `access_token_nonce`, `access_token_key_version`, `token_expires_at` (existing encrypted storage)
- `waba_id` (new explicit column or `metadata["waba_id"]`)
- `display_phone_number`, `verified_name` (new explicit columns or metadata)
- `quality_rating`, `messaging_limit_tier`, `last_synced_at`, `webhook_subscribed_at`
- `is_active` (existing), `is_default` (optional)

Constraints/indexes:
- Unique active `(tenant_id, channel, external_account_id)`.
- Index `(tenant_id, channel, is_active)`.
- Always decrypt tokens via `core.crypto`; never return tokens from APIs.

### 4.2 Template metadata

Extend `MarketingTemplateVersion`:
- `provider_template_id` (Meta template ID)
- `provider_template_name` (existing; sync with Meta name)
- `provider_category`: `marketing | utility | authentication`
- `provider_components` JSON: full Meta components definition (header/body/footer/buttons, media type, examples)
- `parameter_mapping` JSON: ordered mapping from local template variables to Meta positional `{{1}}`, `{{2}}` and component locations
- `provider_payload` JSON: last synced Meta representation / rejection reason details
- `provider_status` (existing): `pending | submitted | approved | rejected | paused | disabled | deleted`
- `provider_rejected_reason`, `provider_synced_at`, `quality_score` (optional)

Keep existing local approval fields; for WhatsApp, local approval is required but **cannot replace Meta approval** when enforcement is enabled.

### 4.3 Campaign/send/recipient

Extend `Campaign`:
- `social_account_id` / `whatsapp_account_id` FK → tenant WhatsApp account (nullable until selected; required for WhatsApp approval/launch)
- `scheduled_at` (optional definite schedule; existing `start_date` remains business metadata)
- `timezone` (optional)

Extend `CampaignSend`:
- `social_account_id` (snapshot of account used for the run)
- `provider_phone_number_id` (immutable snapshot)
- `template_language` (snapshot)
- `batch_number` (if multiple batches per campaign run)

Extend `CampaignRecipient`:
- `provider_status` (`sent | delivered | read | failed`, raw Meta status)
- `provider_error_code`, `provider_error_title`, `provider_error_detail`
- `delivered_at`, `read_at`
- `template_parameters` JSON snapshot used for this recipient
- `provider_message_id` (existing; store Meta `wamid`)

Reuse existing `ChannelMessage`/`WebhookEvent`:
- `ChannelMessage.external_id` = Meta `wamid`
- `WebhookEvent` dedupes status events using Meta event IDs or deterministic hash of `(wamid, status, timestamp)`.

### 4.4 Optional webhook/template events

No new event table required: store meta template status updates and delivery statuses in `WebhookEvent.payload`. Add `WebhookEvent` indexes if needed for lookup by provider/external event ID.

---

## 5. Backend design

### 5.1 Tenant-scoped WhatsApp service (`backend/app/modules/integrations/whatsapp_service.py`)

Centralize Meta WhatsApp logic in one service; adapters should be thin wrappers.

Public operations:
- `list_accounts(db, tenant_id)` / `get_account(db, tenant_id, account_id)` (strict tenant checks)
- `resolve_account_for_campaign(db, tenant_id, account_id)` (must be active, token readable/not expired, correct phone_number_id)
- `validate_account(db, account)` → lightweight Graph API call (phone number/WABA health) and subscription check
- `sync_templates(db, tenant_id, account_id)` → list Meta templates for WABA, upsert matching `MarketingTemplateVersion` by name/language; store status/components/category; flag unknown remote templates as sync suggestions
- `submit_template_version(db, tenant_id, version_id)` → POST to Meta message_templates using mapped components/category/language; store provider ID/status
- `refresh_template_status(...)` → GET template by name or rely on template-status webhook
- `build_template_payload(...)` → exact Meta Cloud payload:
  ```json
  {
    "messaging_product": "whatsapp",
    "to": "91XXXXXXXXXX",
    "type": "template",
    "template": {
      "name": "order_update",
      "language": { "code": "en_US" },
      "components": [
        { "type": "body", "parameters": [{ "type": "text", "text": "..." }] }
      ]
    }
  }
  ```
  Support named/positional parameters, header media/text, body, buttons, and per-component mapping.
- `send_template_message(db, *, tenant_id, account_id, to, template_name, language, components, campaign/recipient metadata)` → calls Graph API `/v{version}/{phone_number_id}/messages`; returns `wamid`, raw status/error, retryability classification.
- `normalize_phone(to)` → E.164 conversion (India-first default country handling), tenant-configurable default region.

Refactor `WhatsAppCloudAdapter`:
- Accept explicit `token`, `phone_number_id`, `api_base`, `api_version`.
- Accept `language` and `components`/`parameters`; do not hardcode `"en"`.
- Add `send_template(...)`; restrict `send_text(...)` to session/free-form flows.
- In marketing path, require `template` name + language; never fall back to free-text.
- Preserve `simulated` mode only when explicitly allowed for dev/test (`WHATSAPP_SIMULATED` or non-production when unconfigured), and never mark simulated as a successful real delivery in production reporting.

### 5.2 Account credential resolution

Update `send_message` / campaign sender to use an explicit account:

1. Campaign/send specifies `social_account_id` (or account selection is made at approval and snapshotted).
2. Service loads account scoped by `tenant_id` and `channel='whatsapp'`, verifies `is_active`, decrypts token, checks expiry, and uses `external_account_id` as `phone_number_id`.
3. Resolve `waba_id` for template APIs and webhook subscription. If metadata missing, backfill via Graph API and persist.
4. Avoid first-active-account fallback for campaign sends. For generic integrations `send_message`, allow explicit account ID; if absent use tenant default only when unambiguous.
5. Tenant-specific app secret/verify token resolution follows existing `resolve_meta_webhook_app_secret` / `resolve_meta_webhook_verify_token` pattern; add tenant WhatsApp webhook config keys if separate app credentials are used.

### 5.3 Template lifecycle and approval gate

States:
```
local draft -> local approved
Meta: draft -> submitted/pending -> approved | rejected | paused | disabled
```

Rules:
- Only WhatsApp template versions with `provider_status == approved` and an approved local version can be used by a campaign.
- Campaign approval validates: segment, template channel/language, Meta template name/ID, `parameter_mapping` completeness, account selected and healthy.
- `campaign_launch` snapshots template name/language/components mapping into `template_snapshot` and recipient variable payload; template content must not drift after launch.
- If Meta rejects a template, block launch and surface rejection reason in UI. Existing locally approved templates from before this change must be re-submitted or marked not sendable.
- Sync command imports status changes from Meta; webhook `message_template_status_update` also updates matching versions (match by tenant + WABA + provider template name/language).

### 5.4 Campaign creation and bulk sending

Reuse existing campaign/segment/recipient ledger; change execution internals:

1. **Approve**: validate account, segment version, approved Meta template version, mapping, consent/suppression policy. Snapshot template/account/segment.
2. **Launch**: create `CampaignSend` run; evaluate segment and create/dedupe `CampaignRecipient` rows as today (existing idempotency key `entity:recipient_id`). Set queued/skipped/suppressed/opted_out/deferred counts. Select recipients in batches; do not execute HTTP inline in the request.
3. **Dispatch**:
   - Enqueue `hertex.marketing.dispatch_campaign` (or existing beat task) for due running campaigns.
   - Worker claims due recipients with stale-lock recovery: `status in (queued, deferred, failed)`, `next_attempt_at <= now`, lock timeout > `campaign.lock_timeout_seconds` (add config or derive from batch window).
   - Build ordered template parameter values from recipient variables + `parameter_mapping`; validate all required params before send; missing params → skip with clear reason (no retry storm).
   - Send through `WhatsAppService.send_template_message` using the campaign's snapshotted account/phone number/template.
   - Persist `ChannelMessage` and recipient `provider_message_id`/status; update counts.
4. **Rate limits and throttling**:
   - Enforce per-tenant and per-phone-number limits based on Meta messaging limits, campaign `rate_limit_per_minute`, and configurable min interval.
   - Existing `recent_sent` count is campaign-scoped; replace/augment with account-scoped query across campaigns/recipients (sent/delivered/read in the last minute) and respect Meta 429 `Retry-After` / backoff.
   - Use batch size from campaign; allow manual `process` endpoint for small batches and ops.
5. **Retries**:
   - Retry only transient errors (network/timeouts, 429, 5xx, temporary token/rate errors) with exponential backoff honoring `next_attempt_at`; cap by `max_attempts` and dead-letter.
   - Do not retry permanent errors (invalid template name/language, missing params, rejected/unapproved template, invalid recipient number, policy rejection); mark failed/dead-letter or skipped with reason.
   - Use idempotency: recipient row uniqueness prevents duplicate recipients; store `provider_message_id` and never re-send a recipient already `sent/delivered/read` except explicit replay permission/action.
6. **Pause/resume**: existing status transitions must stop claiming new recipients; resume requeues eligible failures/deferred safely.
7. **Scheduled sends**: optional `scheduled_at`; scheduler only launches when due and within quiet hours/channel window (existing `evaluate_recipient` window checks).
8. **Concurrency**: use Celery tasks with bounded concurrency per account (Redis lock or DB advisory lock / rate counter) to avoid duplicate dispatches across beat/worker instances. For SQLite dev, keep single-worker/serial behavior; design SQL for Postgres `FOR UPDATE SKIP LOCKED`.

### 5.5 Consent, opt-in, and suppression

Refine policy:
- Template messages: require a recorded WhatsApp marketing/utility opt-in consistent with purpose and tenant policy; do **not** apply the free-form 24h session window to approved templates. Allow tenant-configurable expiry for marketing consent.
- Free-form/session messages: require active inbound customer-service window (24h) or explicit opted-in session rule as existing.
- Keep `MarketingSuppression` as hard block across campaigns.
- Inbound STOP/UNSUBSCRIBE/OPT-OUT keywords: create/update `ConsentRecord` (`revoked/opted_out`) and `MarketingSuppression` for that tenant/channel/address; never auto-opt-in.
- Resolve recipients by tenant-scoped contact/lead; normalize phone before matching consent/suppression and sending.
- Update `sender`/`send_message` consent handling to accept a purpose/template-mode so template sends and free-form sends use the right rule. Existing CRM tests expecting 24h behavior for free-form should remain valid; add template-specific tests.

### 5.6 Webhooks

Add tenant-scoped WhatsApp webhook support alongside existing global route:
- `GET/POST /api/v1/integrations/whatsapp/webhook/{tenant_id}` (verify token and app secret resolved from tenant settings/account; mirrors Meta webhook route) and keep global route for backwards compatibility with configurable global secret.
- Verify `X-Hub-Signature-256` before parsing. Reject unsigned/unmapped events in production.
- Resolve tenant by path when present, else `ChannelBinding(provider='whatsapp', external_ref=phone_number_id)`; fallback to `meta` binding only when applicable.
- Handle `changes[].value` fields:
  - `messages` (inbound): existing CRM ingestion; also open/update session window.
  - `statuses` (outbound): map Meta statuses `sent | delivered | read | failed`; find `ChannelMessage.tenant_id + external_id = wamid` and `CampaignRecipient.provider_message_id`; update recipient status/timestamps/error; refresh `CampaignSend` counters; no duplicates via `WebhookEvent`.
  - `message_template_status_update` / template components events: update `MarketingTemplateVersion.provider_status`/rejection reason.
  - `errors` / account quality updates: store account health metadata; optionally pause campaigns on policy/account restriction.
- Return quickly; heavy processing can be inline for current scale or enqueued via Celery with idempotent handler.
- Status transitions must be monotonic (do not downgrade `read` to `sent` on out-of-order webhooks).

### 5.7 API surface (proposed)

Under existing routers:

**Integrations**
- `GET /api/v1/integrations/whatsapp/accounts` — list tenant accounts (no tokens)
- `POST /api/v1/integrations/whatsapp/accounts/{account_id}/validate` — health/subscription check
- `POST /api/v1/integrations/whatsapp/accounts/{account_id}/sync-templates` — sync Meta template list
- `POST /api/v1/integrations/whatsapp/accounts/{account_id}/refresh` — refresh long-lived token/metadata
- `POST /api/v1/integrations/whatsapp/accounts/{account_id}/disconnect` — deactivate token/binding (existing disconnect flow can be reused)
- `GET/POST /api/v1/integrations/whatsapp/webhook/{tenant_id}` — tenant-scoped webhook

**Marketing**
- Existing template endpoints extended with `provider_status`, `provider_category`, `provider_components`, `parameter_mapping`, `provider_rejected_reason`
- `POST /api/v1/marketing/templates/{template_id}/versions/{version_id}/submit` — submit to Meta
- `POST /api/v1/marketing/templates/{template_id}/versions/{version_id}/sync` — refresh status
- `POST /api/v1/marketing/campaigns/{campaign_id}/preview` — eligibility + rendered variable preview (no sends)
- `POST /api/v1/marketing/campaigns/{campaign_id}/test-send` — one-recipient test with approved template
- Existing approve/launch/pause/resume/process/replay endpoints; add account/template fields to schemas
- `GET /api/v1/marketing/campaigns/{campaign_id}/recipients` — paginated ledger with provider status/errors
- `GET /api/v1/marketing/campaigns/{campaign_id}/report` — existing report extended with provider status/error breakdown

Use existing response envelope, permission dependencies, tenant scoping helpers, and audit logging conventions. Validate all IDs belong to the authenticated tenant.

### 5.8 Permissions

Extend `backend/app/core/permissions_catalog.py` (and role templates/UI menu gating) with granular permissions, e.g.:
- `marketing.whatsapp.account.read`, `marketing.whatsapp.account.connect/manage`
- `marketing.template.submit`, `marketing.template.sync`
- `marketing.campaign.test_send`, `marketing.campaign.process` (existing), `marketing.recipient.read` (existing), `marketing.report.read` (existing)
- `marketing.suppression.read/manage`

Default tenant roles: marketing managers get full WhatsApp campaign/template management; agents read reports/recipients; only admins/owners manage account credentials. Add audit entries for connect/disconnect, template submit/sync, account changes, opt-out updates, and campaign launch/pause/replay.

### 5.9 Settings and configuration

- Env/global defaults: `WHATSAPP_API_BASE`, `WHATSAPP_API_VERSION` (existing), `WHATSAPP_DEFAULT_COUNTRY_CODE` (new), `WHATSAPP_SIMULATED` (new, dev/test only), template-approval strictness flag.
- Tenant settings (`integrations.meta.*` existing; add `integrations.whatsapp.*` where needed): default sender account/phone, default language/region, webhook verify token/app secret if using a separate WhatsApp app; all secrets write-only/encrypted.
- OAuth flow already discovers WABA and phone numbers; update it to set `ChannelBinding(provider='whatsapp', external_ref=phone_number_id, tenant_id=...)`, `is_default` first account, and store explicit WABA metadata. Ensure the connected Meta app has WhatsApp permissions (`whatsapp_business_messaging`, `whatsapp_business_management`) and webhook fields subscribed.
- Manual connection (optional v1.1): allow tenant admin to enter phone_number_id + permanent system-user token; store encrypted via `core.crypto`, never plain JSON.

---

## 6. Frontend work

Add a WhatsApp automation area under Marketing (and account connection entry under Integrations settings):

1. **WhatsApp accounts**
   - Connect via existing Meta OAuth flow; show account name, display phone number, WABA ID, status/health, token expiry, quality/limit metadata, default toggle.
   - Validate, refresh metadata, disconnect. Show clear warnings when no account or unhealthy account.

2. **Templates**
   - Extend existing marketing templates page: channel WhatsApp, category (marketing/utility/authentication), language, header/body/footer/button fields, variable mapping to `{{1}}`, `{{2}}` etc., preview with sample values.
   - Status badges: local draft/approved, Meta pending/approved/rejected/paused/disabled; show rejection reason; "Submit to Meta" / "Sync from Meta" actions.

3. **Campaign wizard**
   - Steps: details → select WhatsApp account → select approved Meta template → map variables → segment/audience preview → schedule/rate limits → review.
   - Preview shows eligible/skipped/suppressed counts and sample rendered template parameters before approval.
   - Actions: approve, launch, pause, resume, process batch, test-send, replay failed/dead-letter (with permission).
   - Disable launch unless account healthy and template Meta-approved.

4. **Recipient ledger/report**
   - Paginated recipients with phone (masked), name, status (queued/sending/sent/delivered/read/failed/dead_letter/skipped), error code/detail, attempts, last attempt, `wamid`.
   - Report summary: total, sent, delivered, read, failed, dead-letter, skipped, suppressed, opted-out, delivery/read rates; filter by status/error.
   - Campaign launch/approve actions should be on Campaigns page or dedicated detail view; keep `ResourcePage` patterns where possible.

5. **Suppression/opt-out**
   - List/add/remove WhatsApp suppressions with tenant scope; show opt-out source and timestamp.

Use existing UI conventions (`ResourcePage`, cells, api client, permission gating, toast/error handling). Verify `npm run build` after changes.

---

## 7. Migration, compatibility, and rollout

### Phase 0 — Foundations
- Add Alembic migration for account/template/campaign/recipient fields and indexes.
- Add `WhatsAppService`/client with Graph API request wrapper, tenant account resolver, payload builder, error classification, tests.
- Refactor `WhatsAppCloudAdapter` for explicit credentials/language/components; remove marketing free-text fallback.
- Update OAuth sync to persist WABA metadata and `ChannelBinding`; add manual connect if approved.
- Add settings/permission catalog entries.

### Phase 1 — Template lifecycle + safe campaign wiring
- Implement Meta template create/list/status sync and local-to-Meta parameter mapping/validation.
- Enforce Meta approval gate in campaign approval/launch; snapshot account/template/language/mapping.
- Add template submit/sync endpoints and UI; add preview/test-send.
- Update consent policy for template vs free-form messaging with tests.
- Backfill/re-submit existing locally approved WhatsApp templates; mark non-compliant versions blocked.

### Phase 2 — Bulk sending engine
- Move campaign execution to durable worker dispatch with per-account rate limits, locks, transient/permanent retry classification, and counts refresh.
- Add per-account throttling, stale lock recovery, idempotent recipient execution, pause/resume/replay handling.
- Add recipient ledger/report endpoints/UI.
- Provide ops controls and observability (structured logs with correlation ID, metrics for queued/sent/failed/429/account health).

### Phase 3 — Webhooks and opt-out
- Add tenant WhatsApp webhook verify/event handling for statuses and template status updates; add `ChannelBinding` resolution and signature verification.
- Map delivery/read/failed callbacks to recipients/sends/messages with dedupe and monotonic transitions.
- Process inbound STOP/UNSUBSCRIBE into consent revocation + suppression; test cross-tenant isolation.
- Add account quality/limit handling and alerts; optional auto-pause on policy blocks.

### Phase 4 — Hardening/rollout
- Load-test bulk dispatch against Meta sandbox/test numbers and simulated mode; verify rate limit and idempotency under concurrent workers.
- Security review: token encryption, secret masking, tenant IDOR checks, webhook signature/tenant binding, PII redaction in logs.
- Document runbook: account setup, Meta app permissions, template approval, failed-send triage, token rotation, webhook verification.
- Roll out behind tenant feature flag (`features.module.marketing.enabled` + WhatsApp automation flag) to pilot tenants before general availability.

---

## 8. Test plan

**Backend unit/service tests**
- Payload builder: template name/language/header/body/buttons/ordered parameters; no free-text fallback for marketing; E.164 normalization.
- Credential resolver: tenant isolation, inactive/expired/unreadable token handling, explicit account selection, no cross-tenant token use.
- Template lifecycle: local/Meta status transitions, approval gate blocks pending/rejected templates, mapping completeness validation, sync/rejection handling.
- Campaign: approve/launch snapshot correctness, idempotent recipient creation, per-account rate limit, retries/backoff, permanent error non-retry, dead-letter, pause/resume, test-send permission, replay.
- Consent/suppression: template opt-in vs 24h session rules, STOP keyword revokes consent + suppression, suppression blocks send, consent required error maps to skipped.
- Webhooks: signature valid/invalid, tenant path vs binding resolution, status mapping sent/delivered/read/failed, ordering monotonicity, dedupe, template status updates, inbound message ingestion.
- Permissions: each new permission enforced; cross-tenant account/template/campaign IDs return 404/403 appropriately.
- Migration upgrade/downgrade and SQLite/Postgres compatibility.

**Integration tests (mocked Meta Graph API)**
- Use `respx`/pytest mock for `/messages` and `/message_templates`; verify request JSON exactly; verify 429/5xx retry handling and Retry-After; simulate Meta template approval/rejection webhooks.
- Keep existing CRM consent tests green (notably `test_consent_revoke_blocks_whatsapp_send`), adjusting only where template-vs-session semantics intentionally change.

**Frontend**
- Component/page tests if present in repo; at minimum run `npm run build` and manually verify template submit/sync, campaign wizard/preview/test-send, ledger/report, and permission-gated actions.

**Ops/verification commands**
- Backend targeted tests via `cd backend && .venv/bin/python -m pytest ...`; full CRM/marketing/integrations suites.
- Frontend `cd frontend && npm run build`.
- Run local backend on 8010 and frontend on 5173 for end-to-end smoke with simulated mode; use Meta test business account for production-like verification.

---

## 9. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Sending unapproved or free-text messages violates Meta policy | Hard approval gate; require template name/language; no free-text fallback in marketing path; tests enforce. |
| Duplicate sends/retries after worker restarts | Existing recipient uniqueness + provider message IDs; claim locks with stale recovery; only retry non-terminal rows; explicit replay permission. |
| Cross-tenant data leak via phone number or webhook mapping | Tenant-scoped account/template/recipient queries; webhook tenant resolution + signature per tenant; test IDOR cases. |
| Token leakage in logs/responses | Encrypted storage only; mask secrets in settings/API; never log decrypted tokens; redact phone numbers where appropriate. |
| Meta rate limits/quality restrictions | Account-scoped rate limiting; honor 429/Retry-After; surface quality/limit metadata; pause on policy restriction. |
| Large segments cause slow requests/timeouts | Enqueue/batch dispatch; paginated preview; background execution; bounded batch size and Celery time limits. |
| Consent semantics regression for CRM/other channels | Separate template vs session policy in `send_message`/`evaluate_recipient`; keep generic channel behavior unchanged; regression tests. |
| Existing locally approved templates become blocked | Migration/backfill step marks them `pending_sync`; admin UI prompts submit/sync; explicit rollout checklist. |

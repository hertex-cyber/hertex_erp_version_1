# 12A — Zoho + SAP Integration Implementation Plan

**Module owner:** Integrations  
**Rank:** extension of `12-INTEGRATIONS.md`; keeps the single-gateway rule (`file:docs/modules/12-INTEGRATIONS.md:12`)  
**Current state:** Zoho Books, Zoho Inventory and SAP S/4HANA are not registered providers and have no adapters, sync runs, reconciliation store or signed webhook endpoints  
**Date:** 2026-11-21

---

## 1. Purpose & scope

Implement Zoho Books, Zoho Inventory and SAP S/4HANA Cloud integrations through the existing integrations gateway only. Other modules must never import vendor SDKs or call vendor APIs directly.

**In scope for this implementation slice:**

- Encrypted credential storage, masking, rotation, commit and rollback using the existing external provider framework.
- Zoho OAuth token lifecycle, data-centre routing, rate-limit handling and retry/backoff.
- SAP OAuth token acquisition, CSRF token handling and OData read calls.
- Read-only synchronisation of customers/contacts, invoices, items, sales orders, business partners and accounting/billing documents into a tenant-scoped reconciliation store.
- Sync run history with idempotency, counters and error capture.
- Signed webhook ingestion with provider-specific verification and duplicate suppression.
- Optional live calls behind an explicit environment flag; safe simulated mode by default.
- Frontend setup and monitoring in the existing external integrations screen.

**Out of scope for this slice:**

- Posting Hertex journals or invoices into SAP.
- Mutating Zoho records from Hertex.
- Full SAP payment posting-and-clearing workflows; SAP note `3808561` requires separate post and clear steps.
- Zoho Inventory HMAC signature verification; no official equivalent of Zoho Books HMAC is published.
- Voice, Meta CAPI, catalog sync and payment gateway work already described in `12-INTEGRATIONS.md`.

---

## 2. Current state (verified 2026-11-21)

| Asset | State |
|---|---|
| `ChannelMessage`, `ChannelBinding`, `WebhookEvent` | Implemented in `backend/app/modules/integrations/models.py:12-61` |
| WhatsApp signature verification | Implemented in `backend/app/modules/integrations/service.py:24-31` |
| Consent-gated outbound send | Implemented in `backend/app/modules/integrations/service.py:88-190` |
| External credential framework | `backend/app/modules/integrations/external_credentials.py:18-423` |
| Encrypted secret vault with rotation | `backend/app/modules/settings/secrets.py:35-303` |
| Provider endpoints | `backend/app/modules/integrations/external_router.py:22-131` |
| Zoho/SAP providers | Missing from `PROVIDER_KEYS` and `PROVIDERS` |
| Zoho/SAP adapters | Missing from `backend/app/modules/integrations/external_adapters.py` |
| Sync run/reconciliation tables | Missing |
| Zoho/SAP webhooks | Missing |
| Frontend provider screen | `frontend/src/pages/finance/ExternalIntegrationsPage.jsx:28-482` |

`docs/modules/12-INTEGRATIONS.md:5` and `docs/modules/12-INTEGRATIONS.md:19-35` are stale because signature verification, real outbound send, adapters and consent enforcement now exist. This plan supersedes those claims for current implementation status.

---

## 3. Research basis

### Zoho

- OAuth token endpoint and domain-specific accounts URLs: `https://www.zoho.com/crm/developer/docs/api/v8/access-refresh.html`.
- Zoho API data centres: `accounts.zoho.com`, `accounts.zoho.com.au`, `accounts.zoho.eu`, `accounts.zoho.in`, `accounts.zoho.com.cn`, `accounts.zoho.jp`, `accounts.zoho.sa`, `accounts.zohocloud.ca`.
- Zoho Inventory API root and `organization_id` requirement: `https://www.zoho.com/inventory/api/v1/introduction/`.
- Zoho Inventory rate limits: 100 requests/minute/organisation; 429 on overload; concurrency 5 free / 10 paid.
- Zoho CRM credit/concurrency model: `https://www.zoho.com/crm/developer/docs/api/v8/api-limits.html`.
- Zoho Books/Inventory extension testing: `https://www.zoho.com/books/developer/extensions/test-extensions.html` and `https://www.zoho.com/inventory/developer/extensions/test-extensions.html`.
- Zoho Books webhooks are workflow-driven and can include custom headers/parameters: `https://www.zoho.com/books/developer/extensions/extension-components.html`, `https://www.zoho.com/us/inventory/help/settings/automation.html`.
- No documented Zoho Inventory webhook signature equivalent to `X-Hub-Signature-256` was found. Use a high-entropy shared token in a custom header with constant-time comparison.

### SAP

- S/4HANA token and CSRF handling: `https://help.sap.com/doc/77f2293985d7420aabecc0c8d0647e46/Cloud/en-US/modules/sapS4HANACloudAPIAccessToken.html`.
- CSRF token is required for `POST`, `PUT` and `DELETE`; read calls still use OAuth.
- OData API catalogue: `https://api.sap.com/products/SAPS4HANACloud/apis/ODATA`.
- Business Partner API path: `/sap/opu/odata/SAP/API_BUSINESS_PARTNER/A_BusinessPartner`; communication scenario `SAP_COM_0008`.
- Integration Suite monitoring: `https://help.sap.com/doc/978cdb2059244c10b55a8bd916484a63/CLOUD/en-US/b98bb3c06c871014bc6ce3c22a1e81b1.html`.
- Payment clearing note: `https://userapps.support.sap.com/sap/support/knowledge/en/3808561`.
- Large journal-entry limitation: `https://userapps.support.sap.com/sap/support/knowledge/en/2804870`.

---

## 4. Domain model

### Added tables

```text
integration_sync_runs
  provider, operation, status, idempotency_key, external_ref,
  records_processed, records_created, records_updated, records_failed,
  last_error, payload, started_at, finished_at, is_active, tenant_id

integration_external_records
  provider, external_type, external_id, local_type, local_id,
  status, payload, payload_hash, last_synced_at, is_active, tenant_id
```

`integration_webhook_events` is reused from module 12. New tables must be imported by `backend/app/db/registry.py` and migrated from Alembic head `849004a6aca2`.

---

## 5. Adapter interface

```text
EnterpriseAdapter
  test_connection() -> ConnectionResult
  fetch_records(operation, max_records) -> list[ExternalRecord]

ZohoAdapter(EnterpriseAdapter)
  handles zoho_books and zoho_inventory
  refreshes OAuth access tokens
  routes by data centre
  sends Zoho-oauthtoken Authorization header
  retries 429/5xx with exponential backoff

SapAdapter(EnterpriseAdapter)
  handles sap_s4hana
  obtains OAuth access token
  fetches CSRF token for mutating calls
  calls OData V2 reads with JSON format
```

All provider calls are through `httpx`. No Zoho or SAP SDK dependency is added.

---

## 6. State machines

### Sync run

```text
running --success--> completed
running --error----> failed
failed  --retry----> running   (new idempotency key)
completed --replay--> completed (cached by idempotency key)
```

### External record

```text
seen --created--> active
active --updated--> active
active --deleted upstream--> stale
```

---

## 7. API surface

Existing credential endpoints are reused at `/integrations/external/providers/...`.

Added endpoints:

| Endpoint | Verb | Permission | Purpose |
|---|---|---|---|
| `/integrations/enterprise/sync` | POST | `integrations.enterprise.sync`, `integrations.channel.manage`, or `system.settings.manage` | run a provider read sync |
| `/integrations/enterprise/sync-runs` | GET | `integrations.channel.manage` or `settings.setting.read` | list sync history |
| `/integrations/enterprise/records` | GET | `integrations.channel.manage` or `settings.setting.read` | list reconciled external records |
| `/integrations/enterprise/reconciliation` | GET | `integrations.channel.manage` or `settings.setting.read` | provider/type/status summary |
| `/integrations/zoho/webhook` | POST | public + token | receive Zoho Books workflow webhooks |
| `/integrations/zoho/inventory/webhook` | POST | public + token | receive Zoho Inventory workflow webhooks |
| `/integrations/sap/webhook` | POST | public + HMAC | receive SAP Integration Suite webhooks |

Supported operations:

| Provider | Operations |
|---|---|
| `zoho_books` | `contacts`, `invoices` |
| `zoho_inventory` | `items`, `sales_orders` |
| `sap_s4hana` | `business_partners`, `accounting_documents`, `billing_documents` |

---

## 8. Business rules

- **ZE-01** — Credentials are written only through the encrypted secret vault; responses contain masks and metadata only.
- **ZE-02** — Live provider calls are disabled unless `INTEGRATION_LIVE_CALLS_ENABLED=true`.
- **ZE-03** — Zoho tokens are refreshed and reused until expiry; 401 triggers one refresh and replay.
- **ZE-04** — 429 and 5xx responses retry with exponential backoff and a bounded retry count.
- **ZE-05** — Every sync has a tenant-scoped idempotency key; replay returns the existing completed run.
- **ZE-06** — External records are unique by tenant, provider, external type and external ID.
- **ZE-07** — Zoho webhooks require `X-Hertex-Webhook-Token` compared with `compare_digest`.
- **ZE-08** — SAP webhooks require `X-Hertex-Timestamp` and `X-Hertex-Signature` HMAC-SHA256 over the raw body.
- **ZE-09** — Webhook events are deduplicated by provider, event type and external event ID.
- **ZE-10** — Tenant resolution comes from `ChannelBinding(provider, external_ref)`.
- **ZE-11** — Failures persist `last_error`; secrets are never written to errors, payloads or audit logs.
- **ZE-12** — SAP posting and payment clearing are not performed in this slice.

---

## 9. Workflows

### 9.1 Zoho sync

1. Operator stores Zoho credentials in the external provider screen.
2. Operator starts `POST /integrations/enterprise/sync`.
3. Service resolves encrypted credentials and builds `ZohoAdapter`.
4. Adapter refreshes the access token and calls the operation endpoint with `organization_id`.
5. Records are normalised, hashed and upserted into `integration_external_records`.
6. Run counts and audit log are committed.

### 9.2 SAP sync

1. Operator stores SAP base URL, token URL, client ID, client secret and webhook secret.
2. Adapter obtains a bearer token and fetches CSRF token.
3. Adapter calls the selected OData V2 read endpoint.
4. Results are normalised and stored in the same reconciliation tables.

### 9.3 Webhook ingestion

1. Provider posts to the signed webhook endpoint.
2. Service resolves tenant from `ChannelBinding`.
3. Shared token or HMAC is verified against the encrypted webhook secret.
4. A deduplicated `WebhookEvent` is stored.
5. `integration.webhook.received` is published for downstream modules.

---

## 10. Accounting impact

No accounting documents are created in this slice. SAP accounting and billing documents are read into the reconciliation store for later matching. Hertex journals remain append-only and unaffected. Future posting must go through the finance journal service and respect `01-FINANCE.md` and `01A-ACCOUNTING-IMPLEMENTATION-PLAN.md`.

---

## 11. Benchmarks

| Benchmark | Table stakes | Hertex decision |
|---|---|---|
| Zoho Books | OAuth, org-scoped APIs, workflow webhooks | Use same gateway; store snapshots; no SDK |
| Zoho Inventory | Organisation-scoped REST, 100 req/min, workflow webhooks | Separate provider key; shared adapter family |
| SAP S/4HANA Cloud | OAuth, CSRF, OData V2, communication arrangements | Read-only launch; posting deferred |
| SAP Integration Suite | Message monitoring, retry, dead-letter | Mirror status/counters in `IntegrationSyncRun` |

---

## 12. AI capabilities

| Tier | Capability | Guardrail |
|---|---|---|
| 1 | Summarise sync failures and webhook errors | Read-only from run records |
| 2 | Suggest mapping between external customers and Hertex parties | Human approval required |
| 3 | Post SAP journals or clear payments | Deferred to a later plan with explicit approval chain |

---

## 13. Non-functional & security

- Secrets: AES-256-GCM through `settings/secrets.py`; no plaintext in logs, responses or audit changes.
- Webhooks: constant-time comparisons; HMAC over raw bytes; replay suppression by provider event ID.
- Transport: HTTPS enforced by provider URLs; SAP base URL must be configured by tenant.
- Rate limits: bounded retry/backoff; no unbounded parallel fan-out.
- RBAC: `integrations.channel.manage`, `system.settings.manage`, `integrations.enterprise.sync`.
- Audit: credential test, sync run and webhook ingestion actions.
- Tenant isolation: all new tables are tenant-scoped; provider bindings resolve tenant explicitly.
- Safe default: simulated adapter responses until live calls are enabled.

---

## 14. Reporting & analytics

The reconciliation endpoint reports counts by provider, external type and status. Sync runs provide duration, processed/created/updated/failed counters and last error. These records are suitable for dashboards without scanning provider APIs.

---

## 15. Integrations

| Event | Direction | Target |
|---|---|---|
| `integration.webhook.received` | out | CRM, Finance, Inventory, Analytics |
| `integration.sync.completed` | out | Analytics |
| `integration.sync.failed` | out | Notifications, Analytics |

External systems: Zoho Books API v3, Zoho Inventory API v1, SAP S/4HANA Cloud OData V2, SAP Integration Suite webhooks.

---

## 16. Implementation plan

| Milestone | Scope | Acceptance |
|---|---|---|
| M1 | Register providers, secrets and adapters | New providers visible; credentials masked; simulated test connection succeeds |
| M2 | Sync runs and external record store | Idempotent sync creates run and records; failures captured |
| M3 | Zoho/SAP webhooks | Valid signatures accepted; invalid rejected; duplicates suppressed |
| M4 | Frontend monitoring | Provider screen runs sync and shows runs, records and webhook setup |
| M5 | Docs and verification | Backend/frontend tests, lint, typecheck, build, migration smoke pass |

Order: **M1 → M2 → M3 → M4 → M5**.

---

## 17. Test plan

- Provider registry contains Zoho Books, Zoho Inventory and SAP S/4HANA with expected fields.
- Secret values never appear in provider list, sync result, webhook result, logs or audit rows.
- Simulated connection check never makes an HTTP call.
- Repeat sync with the same idempotency key returns the original run and does not duplicate records.
- Zoho webhook with wrong token returns 403; valid token creates one `WebhookEvent`; replay is a duplicate.
- SAP webhook with wrong HMAC returns 403; valid HMAC creates one `WebhookEvent`.
- Frontend source contract asserts new endpoints, permission and webhook guidance.

---

## 18. Migration & rollout

1. Apply Alembic migration creating the two new tables.
2. Register provider credentials in a non-production tenant.
3. Keep `INTEGRATION_LIVE_CALLS_ENABLED=false` until credentials and webhook secrets are verified.
4. Configure `ChannelBinding` rows for Zoho organisation IDs and SAP company codes.
5. Enable live calls for one tenant, run one sync per operation, and inspect reconciliation output.
6. Turn on webhooks in Zoho workflow rules and SAP Integration Suite.
7. Enable role permission `integrations.enterprise.sync` for administrators only.

---

## 19. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Zoho Inventory signature assumption | Insecure webhook | Token header only; documented as unsupported HMAC |
| SAP endpoint names vary by landscape | Sync failures | Configurable base URL; errors captured per run |
| Token refresh storm | Rate limiting | In-memory token cache and bounded retry/backoff |
| Secret leakage | Compliance breach | Vault-only writes, redaction and audit tests |
| Accidental posting | Accounting corruption | Read-only slice; no mutating SAP or Zoho calls |

---

## 20. Definition of Done

- [ ] Zoho Books, Zoho Inventory and SAP S/4HANA providers registered.
- [ ] Zoho and SAP adapters implement token lifecycle, safe default, retry and read operations.
- [ ] Sync runs and external records persisted with tenant isolation and idempotency.
- [ ] Zoho token webhook and SAP HMAC webhook implemented with deduplication.
- [ ] Frontend can run syncs and inspect runs, records and webhook setup.
- [ ] Backend tests, frontend tests, lint, typecheck, build and migration smoke pass.
- [ ] `docs/modules/README.md` links this plan.

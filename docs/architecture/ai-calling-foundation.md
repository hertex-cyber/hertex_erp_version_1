# ADR: AI Calling Module Foundation

- Status: Accepted
- Date: 2026-12-21
- Baseline commit: `c5cb6337a413f5f5bd95d70e8907ad7179007528`

## Context

Hertex needs an AI Calling module that can be sold independently or together with CRM.
Phase 0 re-baselined the repository before implementation:

- CRM owns `crm_calls`, `crm_call_transcripts` and `crm_call_assessments`. These remain CRM
  engagement records; AI Calling will own `calling_*` execution records and link to CRM by
  reference through the optional connector.
- Module visibility currently uses tenant/user `features.module.*.enabled` settings. Those
  switches hide navigation but do not gate APIs. AI Calling needs a real subscription
  entitlement enforced by the backend.
- CRM has a transactional outbox (`crm_outbox_events`) and the platform has an in-process
  event bus. A durable cross-module queue and worker are not yet available, so event-driven
  call execution must be added in a later phase rather than relying on in-process callbacks.
- No telephony/voice provider adapter exists. Existing social integrations (Meta/WhatsApp)
  are not call providers.
- Tenant isolation relies on `tenant_id` columns, `TenantBaseModel`, explicit tenant filters
  and tenant-scoped settings. All new AI Calling tables and queries follow that pattern.
- Baseline test run at the recorded commit: 233 passed, 1 failed. The failure was a catalog
  drift check for the malformed `crm.inbox` route permission; Phase 0 fixes it by using the
  catalogued `crm.inbox.read` permission.

## Decision

Implement AI Calling as a separate backend domain module at
`backend/app/modules/ai_calling`, exposed under `/api/v1/ai-calling`.

- Use setting `features.module.ai_calling.enabled` (default `false`, tenant scope) as the
  module entitlement. Unlike standard UI feature switches, this entitlement is enforced on
  every AI Calling API route.
- Use setting `ai_calling.integration.crm.enabled` (default `false`, tenant scope) for the
  optional CRM connector. Standalone AI Calling works without CRM.
- Add an `ai_calling` menu key, permission namespace and audit events table. Audit records are
  tenant-scoped and append-only.
- Keep business decisions from section 20 of the implementation plan configurable rather than
  hard-coding a provider, country list, consent evidence rule, billing unit or retry policy.

## Consequences

- CRM-only tenants receive `403` from AI Calling APIs until enabled.
- AI Calling-only tenants can enable and use the module without CRM entitlement or CRM data.
- Existing feature switches retain their current API-stays-live behaviour; AI Calling is
  explicitly documented as an entitlement-gated exception.
- Providers, agents, workflows, campaigns and call lifecycle are implemented in subsequent
  phases on top of this foundation.

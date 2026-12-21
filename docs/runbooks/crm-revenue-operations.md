# CRM and Revenue Operations Runbook

Scope: CRM lead intake/routing, journeys, marketing, support, lifecycle, forecasting, commissions and attribution under `/api/v1/crm`, `/api/v1/support`, `/api/v1/marketing` and `/api/v1/integrations`.

## Deploy

1. Run backend lint and all CRM phase tests.
2. Run `alembic upgrade head`, `python scripts/check_crm_migrations.py`, frontend tests and the production build.
3. Confirm `/health`, `/api/v1/crm/operations/health`, routing workload, support SLA reports and CRM outbox.
4. Deploy backend before frontend. Do not enable campaigns, external qualification approval or payout posting until smoke reconciliation passes.

## Canary

1. Enable CRM routes for one tenant or a controlled user group.
2. Submit one test lead through the public intake and verify dedupe, source provenance, assignment history and first-response SLA.
3. Replay one Meta/WhatsApp webhook and confirm only one lead/message/ticket is created.
4. Create one support ticket, run SLA processing, resolve it and verify CSAT.
5. Run one preview and one campaign recipient batch. Confirm consent, recipient ledger and delivery reconciliation.
6. Compare one deal forecast snapshot with actual Sales/Finance totals.
7. Compare one attribution report, spend record and Finance invoice/conversion record.

## Monitoring

Check `/api/v1/crm/operations/health` for:

- unassigned leads
- overdue CRM activities
- support SLA breaches
- failed/dead-letter campaign recipients
- CRM outbox dead letters
- payout failures

Also monitor `/api/v1/crm/outbox`, `/api/v1/support/sla/process`, `/api/v1/support/reports/sla`, marketing campaign recipient ledgers and payout reconciliation.

Alert thresholds must be configured with the deployment platform. Start with any support breach, payout failure or cross-tenant/consent defect as a page; sustained unassigned lead growth and dead-letter growth as high priority.

## Attribution reconciliation

1. Record campaign/ad spend with the same campaign reference used by touchpoints.
2. Confirm spend, touchpoints and conversions are tenant-scoped and idempotent.
3. Reconcile attributed revenue to Finance invoice totals and refunds/credit notes. Use `warnings` for mixed currencies or unattributed conversion revenue.
4. Do not mix currencies without an approved FX normalization source.
5. Compare first/last/linear/position/time-decay reports. Attribution models allocate existing traceable records only and never rewrite source events.

## Rollback

1. Pause campaigns and journey external actions. Disable CRM write permissions only if the incident requires it.
2. Roll back application images before reversing database migrations.
3. Do not downgrade the database while CRM attribution, consent, outbox or commission payout rows exist. Downgrade only after a fresh-data rehearsal or a data backup/restore decision.
4. Reverse approved commissions or Finance payouts through the commission adjustment/reversal workflow, never by deleting records.
5. Reverse a bad lifecycle or forecast change by normal audited endpoints or correction snapshots.
6. Stop and reconcile any outbox/worker retries before replay.

## Incident sign-off

Record evidence for Sales, Marketing, Support and Finance:

- tenant isolation and permissions test result
- migration rehearsal result
- phase 0–10 test result
- webhook replay and consent test result
- campaign recipient reconciliation
- forecast versus actual reconciliation
- commission payout reconciliation
- attribution versus Finance actual reconciliation
- frontend and Playwright smoke result

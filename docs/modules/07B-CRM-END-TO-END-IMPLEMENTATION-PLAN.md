# 07B — CRM End-to-End Completion Plan (Zoho / SAP parity)

**Module owner:** CRM · **Status:** implemented · **Date:** 2026-12-16
**Normative base:** `07-CRM.md`, `07A-CRM-UNIFIED-ENGAGEMENT-IMPLEMENTATION-PLAN.md`, `Hertex_ERP_Module_Gap_Register.xlsx`, `00-MASTER-ARCHITECTURE.md` (I1–I6, D2–D4, A1–A5).

---

## 1. Gap review (code-verified)

Already present: companies, contacts, leads, deals, activities, configurable stages + lead sources,
lead convert/merge/rescore/score-explanation, consent ledger, engagement timeline, calls +
transcripts + assessments, unified inbox, social accounts/messages/posts, CRM outbox, pipeline report.

Remaining gaps closed by this plan:

| # | Gap | Benchmark | Work packages |
|---|---|---|---|
| R1 | No deal→Sales customer/order handoff; `deal.won` published but never consumed | Zoho CRM↔Books, Odoo opportunity→quotation | W1 |
| R2 | Deal win/lose/advance guards incomplete (amount, activity, lost reason, terminal stages) | Zoho/SAP deal stage gates | W2 |
| R3 | No activity work queue, outcomes, cancellation or reminders (CR-09) | Zoho Tasks / SAP Activities | W3 |
| R4 | Reports only cover pipeline; no funnel, attribution, win/loss, cycle time, quota attainment | Zoho Analytics, SAP CRM reports | W4 |
| R5 | No territories, quotas or commissions (gap register P2 Sales engagement) | Zoho Territoories/Quotas, SAP Sales Comp | W5 |
| R6 | Consent gate still allows `unknown` recipients and has no 24-hour window rule | Meta Cloud API policy, DPDP 2023 | W6 |
| R7 | No email tracking or customer journeys (gap register P2) | Zoho Email Insights / Workflows | W7 |
| R8 | Contact duplicate detection/merge missing; contact consent provenance | Zoho Duplicate Check | W8 |
| R9 | Frontend is generic CRUD only: no Kanban board, score/consent panels, work queue, config, reports, territories/quotas/commissions, journeys | Zoho/SAP UX baseline | W9 |

---

## 2. Work packages

### W1 — Deal-to-order handoff (P1)
- `sales/service.py`: `ensure_customer_for_deal` (dedupe gstin/email/phone/name, idempotent),
  `create_draft_order_for_deal` (optional lines, sequence numbering).
- `crm_deal_handoffs` table: `deal_id`, `idempotency_key`, `customer_id`, `sales_order_id`,
  `status`, `mapping`, `error`, `attempts`, `completed_at`.
- `deal.won` subscriber calls Sales service (CRM never writes `customers` directly, I1).
- `POST /crm/deals/{id}/handoff`, `GET /crm/deals/{id}/handoff`.

### W2 — Deal lifecycle guards
- Win requires amount > 0 and at least one linked activity (CR-06); idempotent on `won_at` (CR-04).
- Lose requires `lost_reason`.
- Advance only moves forward to an active non-terminal stage; terminal stages require win/lose.
- Reopen endpoint for closed deals (audit).

### W3 — Activities work queue
- `status` (`planned|completed|cancelled`), `completed_at`, `cancelled_at`.
- `POST /crm/activities/{id}/complete` (outcome required), `/cancel`, `/remind`.
- `GET /crm/activities/work-queue` (overdue + due today); reminder raises outbox event.
- Completing an activity records an engagement and rescores the linked lead.

### W4 — Reporting
- `GET /crm/reports/funnel` — lead→deal→won counts, conversion rates, cycle time, win/loss reasons, activity volume.
- `GET /crm/reports/attribution` — by source / UTM campaign (CTWA, lead ads), converted & won value.
- `GET /crm/reports/quotas` — quota attainment by owner/territory for the period.
- `GET /crm/reports/commissions` — commission ledger summary by status/owner.
- Pipeline report enriched with activity counts and stale deals.

### W5 — Territories, quotas, commissions
- `crm_territories` (hierarchy, JSON matching criteria, default owner, priority).
- `crm_quotas` (territory/owner, period, amount & count targets) + attainment report.
- `crm_commission_rules` (territory/owner, rate %, flat, min amount, effective dates).
- `crm_commissions` ledger computed on `deal.won` (idempotent), approve/pay/reverse; reversal on lost/reopen.
- Auto-assign territory/owner on lead creation and deal conversion.
- Full CRUD endpoints + permissions.

### W6 — Consent hardening
- Latest consent record is authoritative; `opted_out`/`revoked` always block.
- `unknown` blocks template/marketing sends.
- Free-text service messages allowed only with a verified opt-in or an open 24-hour
  inbound engagement window for a bound lead/contact; otherwise `403 CONSENT_REQUIRED`.
- Append-only revocation and audit retained.

### W7 — Email tracking & journeys
- `crm_email_events` (`sent|delivered|opened|clicked|unsubscribed`), public open pixel and
  click redirect endpoints; unsubscribe revokes consent and opts the subject out.
- `POST /crm/engagements/email` queues a tracked email and records the outbound engagement.
- `crm_journeys` + `crm_journey_enrollments`: trigger events (`lead.created`, `deal.won`,
  `engagement.received`), JSON conditions + steps (task/email), idempotent enrollment,
  process endpoint. Journeys only create activities/engagements (no silent stage changes).

### W8 — Duplicates & contact consent
- `dedupe_key` on contacts, `GET /crm/contacts/duplicates`, `POST /crm/contacts/{id}/merge`.
- Contact creation captures consent provenance when `whatsapp_opt_in` is set.

### W9 — Frontend
- Pipeline Kanban board (`/crm/pipeline`), stage configuration (`/crm/pipeline-config`).
- Deals: advance / win / lose (reason) / handoff; lead score explanation + duplicates.
- Activities work queue (`/crm/work-queue`) with complete/cancel.
- Consent ledger page (`/crm/consent`), reports with funnel/attribution/quotas/commissions,
  territories, quotas, commissions, journeys and email events pages.
- Navigation + routes + source-contract tests updated.

---

## 3. Acceptance / tests

- `backend/app/tests/test_crm_end_to_end.py`: win/lose/advance guards, once-only `deal.won` handoff,
  activity lifecycle, funnel/attribution reports, territory assignment, quota attainment,
  commission idempotency + reversal, consent matrix (opted-in/out/unknown/stale/window),
  email tracking + unsubscribe, journey enrollment, contact dedupe/merge, tenant isolation.
- Existing `test_crm_workflows.py` and `test_integrations.py` remain green.
- Alembic migration `crm_end_to_end` replays after HR head.
- `ruff check`, frontend `npm test`, `npm run build` green.

## 4. Non-goals (unchanged)
- Autonomous outbound dialling / AI-sent messages without approval.
- Social firehose listening, ad authoring, or custom-field designer.
- Duplicating Sales `customers`, Finance journals, or Marketing campaign engine.

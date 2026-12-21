# Hertex ERP — CRM, Customer Lifecycle & Revenue Operations

## Revised End-to-End Workflow, Cross-Module Gap Audit & Production Implementation Plan

**Repository:** `hertex-cyber/hertex_erp_version_1`
**Reviewed revision:** `164d1ce92e2f1715b42a34a06b5a9c74a990ca74` (`main` snapshot used for this review)
**Review date:** 17 December 2026
**Scope:** CRM lead acquisition through customer lifecycle, support, marketing automation, forecasting, commissions, AI qualification, attribution and ERP hand-offs.
**Document status:** Codebase-based implementation specification. This is not a claim that the proposed work has already been implemented.

---

# 1. Executive decision

The earlier CRM roadmap needs to be expanded and corrected. The ERP already contains several of the requested capabilities. They must be completed and connected, not rebuilt as parallel modules.

The correct architecture is:

- **CRM** owns prospects, leads, contacts, deals, activities, scoring, sales journeys, quotas, commissions, sales pipeline and CRM attribution.
- **Sales** owns the canonical customer and s/home/jishnu/hertex-erp/docs/modules/Hertex_CRM_Customer_Lifecycle_Revenue_Operations_Implementation_Plan_v2.mdales orders.
- **Marketing** owns campaign definitions, audiences/segments and campaign sends.
- **Support** owns customer tickets and ticket conversations.
- **Projects** owns delivery work created from support or customer commitments.
- **Integrations** owns channel connectivity, webhooks and external message transport.
- **Finance** owns invoices, receipts, journals and financial posting.
- **HR** owns employee/payroll records; approved commission payouts may be handed to Finance/Payroll through a controlled integration.
- **Analytics** reads the above modules and produces consolidated performance reporting.
- **AI** provides governed recommendations and decision support; it must not bypass business rules, permissions, consent or approvals.

**Do not create another ticketing module, customer table, sales commission module, marketing campaign module, or reporting database.** Extend the current owners and use their existing identifiers and domain events.

## 1.1 Status summary

Status reflects the reviewed code snapshot, not merely a planning document or UI label.

| Capability                    | Existing codebase foundation                                                                                    | Actual current status                               | Work still required                                                                                           |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| CRM lead and deal management  | Leads, contacts, deals, stages, activities, conversion and hand-off workflows                                   | **Implemented foundation**                          | Validate complete lifecycle, routing, permissions, concurrency and deployment                                 |
| Lead sources and intake       | Lead source catalogue, dedupe helpers, UTM fields, WhatsApp/Meta-related ingestion paths                        | **Partial**                                         | Unified intake contract, public website form, Google Ads and remaining source adapters, race-safe idempotency |
| Automatic lead assignment     | Territory model and territory matching                                                                          | **Partial**                                         | Assignment rules, round robin, capacity/availability, history, escalation and UI                              |
| Marketing campaigns           | Campaign, Segment, CampaignSend and CRUD                                                                        | **Partial/scaffolded**                              | Segment evaluator, real send executor, templates, retries, consent, conversion linkage                        |
| Marketing automation          | CRM Journey and JourneyEnrollment, conditions, steps and processor endpoint                                     | **Partial**                                         | Reliable scheduler, visual builder, retry/dead-letter, exit/re-entry rules, channel actions and analytics     |
| Customer support/ticketing    | Support Ticket and TicketMessage, message endpoint, resolve/reopen behaviour, Project work linkage              | **Implemented foundation; operational gaps remain** | SLA engine, assignment, escalation, omnichannel ingestion, CSAT, customer timeline integration                |
| Customer lifecycle management | CRM contacts/deals, Sales customers/orders, Finance invoices/payments, Support tickets and journeys             | **Partial across modules**                          | Unified lifecycle state, health, retention/churn, renewal and customer-success workflows                      |
| Sales forecasting             | Deal stage/probability/weighted amount/expected close date, pipeline report, quotas and quota attainment report | **Basic forecasting foundation**                    | Forecast snapshots, category/commit, forecast accuracy, scenario modelling and history                        |
| Commission and incentives     | CommissionRule, Commission, approval/status/report workflows; quotas                                            | **Basic commission foundation**                     | Tiered plans, splits, accelerators, clawbacks, payroll/finance payout integration and audit controls          |
| AI lead qualification         | Rule-based score, grade, trend, ScoreFact, explanation and call assessment structures                           | **Rule-based foundation**                           | Predictive model, qualification rubric calibration, confidence, next-best-action and model governance         |
| Campaign ROI and attribution  | Lead UTM fields, attribution report, campaign budget/spend and sales data                                       | **Partial**                                         | Campaign-conversion ledger, click IDs, first/last/multi-touch models, cost and revenue reconciliation, ROAS   |
| Analytics                     | Cross-module dashboard KPIs and CRM reports                                                                     | **Basic reporting foundation**                      | Historical snapshots, campaign and lifecycle metrics, forecast accuracy, scheduled refresh/export             |
| ERP hand-off                  | Deal hand-off to Sales customer and existing Sales/Finance flows                                                | **Implemented foundation**                          | Idempotent retries, reconciliation, ownership rules and end-to-end acceptance tests                           |

---

# 2. Codebase review and module ownership

## 2.1 CRM — existing functionality to reuse

Relevant code:

- `backend/app/modules/crm/models.py`
- `backend/app/modules/crm/service.py`
- `backend/app/modules/crm/scoring.py`
- `backend/app/modules/crm/router.py`
- `backend/app/modules/crm/workflow_router.py`
- `backend/app/modules/crm/schemas.py`
- `frontend/src/pages/resources/crm.jsx`

The current CRM model includes:

- `Lead`, `Contact`, `Company`, `Deal`, `Activity`
- `Stage`, `LeadSource`, `Territory`, `Quota`
- `CommissionRule`, `Commission`
- `Journey`, `JourneyEnrollment`
- `ScoreFact`
- `ConsentRecord`
- `Engagement`
- `Call`, `CallTranscript`, `CallAssessment`
- `InboxAssignment`, `SocialAccount`, `SocialMessage`, `SocialPost`
- `OutboxEvent`, `DealHandoff`, `EmailEvent`

Existing workflow routes include:

- Lead rescore and score explanation
- Duplicate lead listing and merge
- Lead conversion
- Stage reorder and deal advance/win/lose/reopen
- Engagement creation
- Pipeline, funnel and attribution reports
- Quota attainment and commission reports
- Deal hand-off
- Journey processing
- Tracked email send/open/click/unsubscribe endpoints
- Call transcript/assessment-related operations

This is significantly more than basic lead CRUD. The revised implementation must preserve these workflows and close their operational gaps.

## 2.2 Support — reuse the real ticketing module

Relevant code:

- `backend/app/modules/support/models.py`
- `backend/app/modules/support/router.py`
- `backend/app/modules/support/service.py`
- `frontend/src/pages/Support.jsx`
- `docs/modules/10-SUPPORT.md`

Existing implementation:

- `support_tickets` via `Ticket`
- `support_ticket_messages` via `TicketMessage`
- Ticket number, subject, description, customer, requester, channel, priority, status, assignee and SLA due date fields
- Ticket CRUD
- Threaded ticket messages
- Resolve endpoint
- A non-internal reply to a resolved ticket reopens it
- `ticket.message.created` event publication
- Support tickets can create/link a Project and Project Task when project work is required

Important missing operational behaviour:

- The `sla_due_at` field exists, but the Support design document says the timer/policy computation and breach enforcement are not implemented.
- Automatic triage and assignment rules are absent or incomplete.
- Escalation and manager notification are not complete.
- A complete WhatsApp inbound-to-ticket subscriber is not established by the reviewed Support router.
- CSAT and reopen policy are not complete.
- Ticket linkage to a CRM lead/contact is not equivalent to the current `customer_id` linkage.

**Decision:** complete `support/`; do not create a second CRM ticket system. Add a customer 360 view that displays tickets from Support.

## 2.3 Marketing — distinguish campaign records from an automation engine

Relevant code:

- `backend/app/modules/marketing/models.py`
- `backend/app/modules/marketing/router.py`
- `docs/modules/11-MARKETING.md`
- `frontend/src/lib/nav.js`
- `frontend/src/App.jsx`

Existing models:

- `Campaign`
- `Segment`
- `CampaignSend`

Existing fields cover campaign name, channel, status, dates, budget, spend, goal, description; segment filters are JSON; campaign sends hold campaign/segment/channel/status/schedule and sent/delivered/failed counters.

Existing routers provide CRUD for campaigns, segments and sends.

The reviewed Marketing module does **not** establish a complete execution engine:

- Segment JSON is not proof that the segment is evaluated against eligible CRM/Sales records.
- CampaignSend counters are not proof that messages are sent.
- A durable campaign send worker, recipient-level delivery ledger, retry policy and pause/resume execution are still required.
- Template lifecycle and provider approval tracking are not complete.
- Campaign-to-lead/deal/order conversion linkage is not complete.
- Meta Conversions API and complete paid-ad attribution are not present in the reviewed Marketing implementation.

CRM Journeys are a separate existing capability. They should orchestrate event-driven sales/customer journeys; Marketing campaigns should manage audience-based campaign execution. They should share consent, templates, delivery adapters and attribution rather than duplicate them.

## 2.4 Customer and Sales — one canonical customer

Relevant code:

- `backend/app/modules/sales/models.py`
- `backend/app/modules/sales/router.py`
- `backend/app/modules/crm/service.py`
- `backend/app/modules/finance/`
- `backend/app/modules/support/`

Sales owns `Customer` (`customers`) and Sales Orders. CRM deals carry a `linked_customer_id`/handoff state in the reviewed model. Finance owns invoices and payments. Support tickets reference `customers.id`.

**Decision:** never add a second `crm_customers` or `marketing_customers` table. CRM contacts/leads are prospect and relationship records; Sales Customer remains the canonical customer account after conversion.

## 2.5 Forecasting and commissions — existing CRM assets

Relevant code:

- `backend/app/modules/crm/models.py`
- `backend/app/modules/crm/service.py`
- `backend/app/modules/crm/workflow_router.py`
- `backend/app/modules/crm/schemas.py`

Existing forecast-related assets:

- Deal amount, probability, stage/stage ID, weighted amount and expected close date
- `pipeline_report()`
- `Quota` with owner/territory, period, target amount and target count
- `quota_attainment_report()`
- Quota report route

Existing incentive assets:

- `CommissionRule` with owner/territory, rate percentage, flat amount, minimum amount and effective dates
- `Commission` with deal, owner, rule, territory, basis, rate, amount, status, approval and paid timestamps, plus tenant idempotency key
- `commission_report()`
- Commission report route and commission status/approval operations

These assets mean forecasting and commission management are **not absent**. They are baseline capabilities that need rule completeness, financial integration, operational controls and tests.

## 2.6 AI — distinguish deterministic scoring from predictive AI

Relevant code:

- `backend/app/modules/crm/scoring.py`
- `backend/app/modules/crm/service.py`
- `backend/app/modules/ai/service.py`
- CRM call assessment models and routes

Existing lead scoring:

- `calculate_lead_score()` uses deterministic feature weights.
- Score is bounded to 0–100.
- Grade, trend, model version and feature explanation are stored.
- `rescore_lead()` persists `ScoreFact` and publishes `lead.scored`.
- CRM exposes a rescore operation and score explanation.

This is a useful explainable rule-based scorer. It is not yet a trained predictive model. The general AI assistant's intent router is primarily rule/regex-driven business reporting; it should not be represented as predictive lead qualification.

## 2.7 Attribution and analytics — existing reporting, missing touchpoint model

Relevant code:

- `backend/app/modules/crm/models.py`
- `backend/app/modules/crm/service.py`
- `backend/app/modules/crm/workflow_router.py`
- `backend/app/modules/marketing/models.py`
- `backend/app/modules/analytics/service.py`
- `backend/app/modules/ai/service.py`

Existing foundations:

- Lead UTM source, medium and campaign fields
- CRM `attribution_report()`
- CRM funnel and pipeline reports
- Campaign budget and spend
- Analytics dashboard reads CRM, Sales, Finance, Support, HR, Inventory, Procurement and Projects data

Still missing for advanced attribution:

- A canonical touchpoint/event ledger connecting anonymous visits, clicks, forms, conversations, leads, deals and orders
- Campaign/ad/ad-set/creative identifiers and external click IDs
- First-touch, last-touch, linear, position-based and time-decay attribution
- Campaign conversion and revenue allocation
- Spend import/reconciliation by campaign/ad
- Revenue and margin reconciliation against Finance
- Attribution model versioning and comparison

## 2.8 Other ERP modules and integration boundaries

| Module                  | Relevance to CRM/revenue operations                                  | Integration requirement                                                                                             |
| ----------------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Identity / RBAC         | Users, roles, tenant boundaries and permissions                      | Every CRM, Support, Marketing, incentive and customer view must remain tenant-scoped and permission-gated           |
| Settings                | Tenant settings, sequences, credentials/configuration                | Store provider settings, campaign defaults, business calendars and number sequences here where appropriate          |
| Integrations            | Webhooks, channel messages, external credentials, messaging adapters | All WhatsApp/Meta/email/SMS/social transport must use this boundary                                                 |
| Sales                   | Canonical customer, orders and sales documents                       | Deal won → customer handoff → order/invoice visibility                                                              |
| Finance                 | Invoices, payments, journals and financial truth                     | Actual revenue, refunds, credit notes and commission payable must reconcile here                                    |
| HR                      | Employee identity, payroll and compensation context                  | Approved commissions may be exported to payroll/Finance under controlled rules; do not write salary fields from CRM |
| Projects                | Delivery projects/tasks and customer work                            | Support ticket or won deal may create delivery work with traceable references                                       |
| Analytics               | Read-only cross-module reporting                                     | Use canonical source tables/events; do not duplicate mutable business records                                       |
| AI                      | Explainable decision support                                         | Read-only recommendations by default; actions require permissions, consent and approvals                            |
| Inventory / Procurement | Product availability, fulfilment and supply                          | Sales promises and forecast should account for product/fulfilment constraints when enabled                          |

---

# 3. Target end-to-end business workflow

## 3.1 Lead acquisition and intake

All channels must call one canonical `LeadIntakeService`. Channel adapters translate provider payloads; they must not independently implement lead creation, deduplication, scoring, routing or journey enrolment.

Supported source categories:

1. Website form / landing page
2. Meta Lead Ads (Facebook and Instagram lead forms)
3. Google Ads lead form extensions / lead form assets
4. WhatsApp inbound and Click-to-WhatsApp
5. Instagram messaging and Facebook Messenger
6. Organic social and campaign landing pages
7. Referral / partner / employee referral
8. Events, QR codes and offline campaigns
9. Manual CRM entry
10. CSV/XLSX import
11. API / partner integrations

For every intake, capture where available:

- Tenant and source connection
- Provider event ID and provider lead ID
- Form, page, account, campaign, ad-set, ad and creative IDs
- External click IDs (for example `gclid`, `fbclid`) where lawfully available
- UTM source, medium, campaign, term and content
- Landing page, referrer and captured timestamp
- Contact details and custom answers
- Consent status, channel, purpose, policy version, capture source and proof
- Raw payload reference and normalized payload version

A source catalogue entry such as `website`, `instagram` or `google_ads` is not evidence that the corresponding live connector is configured and working. Each connector must have a verified setup state and test event.

## 3.2 Canonical intake processing

1. Verify tenant/provider connection and webhook signature.
2. Verify event authenticity, replay window and idempotency key.
3. Normalize provider payload to the shared intake schema.
4. Validate mandatory fields and consent separately from contactability.
5. Resolve identity using provider ID, normalized email and normalized phone; apply safe merge policy.
6. Create or update the lead and append an immutable source/touchpoint record.
7. Preserve original first-touch values; append later touches instead of overwriting attribution.
8. Run deterministic score and qualification checks.
9. Apply assignment policy and persist assignment history.
10. Create first-response activity/task and SLA deadline.
11. Enrol eligible journeys.
12. Publish domain events through a durable outbox.
13. Update dashboards and acquisition reports asynchronously.

**Critical consent rule:** a phone number is not WhatsApp marketing opt-in. A form submission, Meta lead, imported phone number or website enquiry must not silently become marketing consent. Store purpose-specific, channel-specific consent and honour withdrawal.

## 3.3 Assignment policy

Recommended precedence:

1. Explicit owner chosen by an authorised user or trusted integration.
2. Territory match (existing capability).
3. Configured routing rule: product, service, language, region, source, customer tier or skill.
4. Round robin within the eligible team/pool.
5. Least-loaded eligible owner, respecting capacity and availability.
6. Unassigned queue with an SLA and escalation.

Every assignment must store:

- Previous and new owner
- Rule/pool and reason
- Assignment timestamp and actor
- Routing algorithm and version
- Override reason
- Reassignment count

Round robin must be atomic under concurrent lead intake. Do not use a simple read-last-owner-then-update sequence without row locking or an equivalent concurrency-safe mechanism.

Inbox conversation assignment and CRM lead ownership are distinct concepts. Define whether they share a routing pool or have separate policies; do not assume one automatically updates the other.

## 3.4 Qualification and first response

- Calculate a deterministic score immediately using existing CRM scoring.
- Add a structured qualification rubric: need, budget, authority, timeline, product fit, geography, urgency and engagement.
- Record answers and evidence, not just a score.
- Set qualification status and reason.
- Create first-response task with owner and due time.
- Trigger consent-aware acknowledgement only where permitted.
- Escalate overdue first response to the team lead.
- Allow human correction and retain the original AI/rule recommendation for audit.

## 3.5 Sales pipeline

1. New lead
2. Contacted
3. Qualified
4. Deal created
5. Discovery
6. Proposal
7. Negotiation
8. Won or lost

Use existing configurable `Stage` records and transition endpoints. Stage movement must validate required fields, probability, next step and close date. Won/lost transitions must be idempotent and publish canonical events.

A won deal triggers the existing CRM-to-Sales hand-off. The hand-off must create or resolve exactly one canonical Sales Customer and preserve source, campaign, contact and deal references. The CRM must not directly mutate Finance ledgers.

## 3.6 Customer lifecycle after conversion

The lifecycle continues after the lead becomes a customer:

1. **Onboarding:** welcome, setup checklist, owner, product/service activation and onboarding milestones.
2. **Adoption:** usage/engagement milestones and training.
3. **Value realisation:** delivery milestones, order fulfilment, service outcomes and customer goals.
4. **Support:** tickets, conversations, SLA, CSAT and recurring issues.
5. **Renewal / repeat purchase:** renewal or reorder dates, reminders and owner tasks.
6. **Expansion:** cross-sell, upsell, additional branches/products/services.
7. **At-risk:** declining engagement, unresolved critical tickets, payment delays or renewal risk.
8. **Retention / win-back:** approved recovery journey and follow-up.
9. **Churned / inactive:** reason, effective date, lost recurring revenue and reactivation policy.

Use Sales Customer as the canonical account. Link CRM contacts, deals, orders, Finance documents and Support tickets through stable IDs. Customer lifecycle status should be an explicit, auditable projection/state—not inferred inconsistently from a single order or ticket.

## 3.7 Support and customer success

A customer can create a ticket from web, portal, email, WhatsApp or supported social channels. The Integration layer normalizes messages; Support owns the ticket.

- Match sender to canonical customer/contact.
- Create or append to an open ticket using safe conversation/thread rules.
- Apply priority and SLA policy.
- Assign to a support queue/agent.
- Record public replies separately from internal notes.
- Send outbound replies only through Integrations and consent/channel policy.
- Escalate SLA breaches.
- Resolve with resolution category and note.
- Reopen under a defined policy.
- Collect CSAT.
- Surface ticket history and related orders/invoices on Customer 360.
- Create a Project Task when actual delivery/project work is required.

A ticket should not be duplicated as a CRM activity or task. CRM may show a reference/timeline event; Support remains the owner of ticket state and messages.

---

# 4. Detailed scope for the seven advanced capabilities

## 4.1 Advanced marketing automation

### Reuse

- `crm_journeys`
- `crm_journey_enrollments`
- Journey conditions and JSON steps
- Journey enrolment and processor functions in `crm/service.py`
- `marketing_campaigns`
- `marketing_segments`
- `marketing_campaign_sends`
- Existing tracked CRM email endpoints
- Integrations messaging transport and consent records

### Gaps to close

- Durable scheduler/worker and retry semantics for journey processing
- Step-level execution ledger and idempotency keys
- Wait-until and business-calendar support
- Branching, goal completion, suppression, exit and re-entry rules
- Visual journey builder and validation
- Real dynamic segment evaluation using an allow-listed filter DSL
- Campaign recipient ledger and send executor
- Approved templates and template versioning
- Rate limits, quiet hours, unsubscribe/suppression and consent checks
- Provider delivery/read/failure callbacks
- Pause/resume/cancel and dead-letter/replay
- Journey and campaign conversion analytics

### Required automation actions

- Create CRM activity/task
- Assign/reassign owner through routing service
- Send consent-approved email/WhatsApp/SMS
- Update lifecycle status
- Add/remove segment membership or tag
- Notify an internal owner
- Request human approval
- Trigger a webhook through an allow-listed integration
- Enrol or exit another journey under loop protection

### Acceptance criteria

- A journey can be configured, previewed, activated, paused and versioned.
- A contact is not enrolled twice unless re-entry is explicitly enabled.
- Each step executes once despite retries or worker restarts.
- A failed step is visible, retryable and auditable.
- Opt-out immediately suppresses future marketing actions.
- Campaign send totals reconcile to recipient-level statuses.
- Conversion events link to the originating campaign and customer revenue.

## 4.2 Customer support and ticketing

### Reuse

- `support_tickets`
- `support_ticket_messages`
- `/support/tickets` CRUD
- `/support/tickets/{ticket_id}/messages`
- `/support/tickets/{ticket_id}/resolve`
- Existing reply-triggered reopen behaviour
- `ticket.message.created` event
- Support-to-Projects work-item linkage

### Gaps to close

- SLA policy tables and priority/channel mapping
- Business-hours calendar and pause/resume rules
- First response and resolution timers
- Scheduled breach detection and escalation
- Team/queue/skill-based assignment and round robin
- Inbound email/WhatsApp/social/web portal adapters
- Customer/contact matching and thread correlation
- Public reply vs internal note security
- Attachments and safe file handling
- CSAT and resolution categories
- Reopen limits and escalation history
- Customer 360 ticket panel and CRM timeline references
- Support workload, backlog, first response and SLA reports

### Acceptance criteria

- Every ticket has a tenant, requester, channel, priority and auditable status.
- SLA deadlines are calculated from a configured policy.
- Breaches are detected even if no user opens the ticket screen.
- Internal notes can never be delivered to an external channel.
- Repeated provider webhooks do not create duplicate tickets/messages.
- A ticket is linked to the correct canonical customer when identity is known.
- Ticket resolution and CSAT appear on the customer timeline.

## 4.3 Customer lifecycle management

### Reuse

- CRM Contact, Company, Lead and Deal
- Sales Customer and SalesOrder
- Finance Invoice and Payment
- Support Ticket
- CRM Journey/Engagement
- Projects customer-linked work
- Analytics dashboard and reports

### New lifecycle capability

Introduce lifecycle configuration and event history without duplicating the Customer table. Proposed entities:

- `customer_lifecycle_stage` configuration (tenant-defined stages and transitions)
- `customer_lifecycle_events` (append-only stage history, reason, actor, source event)
- `customer_health_snapshots` (versioned health components and computed date)
- `customer_success_plans` (owner, goals, milestones, review date)
- `customer_risk_signals` (risk type, severity, evidence, status)
- `customer_renewals` only if the product has a real renewal/subscription use case; otherwise use Sales opportunities/orders with renewal metadata.

Lifecycle stages should be configurable, for example: onboarding, active, growing, renewal_due, at_risk, dormant, churned. Do not hard-code a single lifecycle that cannot support different business models.

### Health score components

- Product/service adoption
- Recent engagement
- Order/revenue trend
- Renewal proximity
- Outstanding invoice/payment risk
- Open ticket count and severity
- SLA breaches and CSAT
- Customer goals/milestones

A health score is a decision-support indicator, not an objective fact. Persist the component breakdown, model version, data freshness and explanation.

### Acceptance criteria

- Customer 360 shows contacts, leads/deals, orders, invoices/payments, tickets, projects, communications and lifecycle history.
- Lifecycle transitions are auditable and tenant-scoped.
- At-risk customers create a review task or approved journey.
- Churn reasons and effective dates are reportable.
- No duplicate customer master is introduced.

## 4.4 Advanced sales forecasting

### Reuse

- Deal `amount`, `probability`, `weighted_amount`, `expected_close_date`
- Stage default probabilities
- `pipeline_report()`
- Quota and quota attainment reporting
- Sales Orders and Finance actual revenue

### Gaps to close

- Forecast period snapshots (weekly/monthly/quarterly)
- Forecast categories: pipeline, best case, commit, closed
- Owner/team/territory roll-ups
- Stage aging and close-date slippage
- Historical conversion rates by stage/source/segment
- Forecast vs actual and forecast accuracy
- Scenario planning (base/upside/downside)
- Confidence intervals and data sufficiency warnings
- Seasonality and trend analysis after sufficient historical data
- New business vs expansion vs renewal separation
- Forecast adjustment with actor, reason and audit history
- Product availability/fulfilment constraints where relevant

### Forecast calculation principles

- Weighted pipeline = eligible open deal amount × approved probability.
- Commit forecast must use explicit commit criteria; it must not simply include every late-stage deal.
- Closed revenue must come from Sales/Finance canonical actuals, not CRM estimates.
- Prevent double counting when a deal becomes an order/invoice.
- Keep snapshots immutable so historical accuracy can be measured.
- Clearly label deterministic forecast vs statistical/ML prediction.

### Acceptance criteria

- Sales leaders can view forecast by period, owner, team and territory.
- Every forecast number drills down to the underlying deals and actuals.
- Forecast changes are explainable.
- Forecast vs actual is available for closed periods.
- No model is called predictive until trained, validated and monitored on adequate historical data.

## 4.5 Commission and sales incentive management

### Reuse

- `CommissionRule`
- `Commission`
- Quota and quota attainment
- Commission report and status/approval routes
- Identity users and HR employee records
- Finance posting and payroll infrastructure

### Gaps to close

- Effective-dated, versioned commission plans
- Tiered rates and accelerators
- Flat, percentage, margin-based and product-specific plans
- Individual, team and split commissions
- Territory/role/product eligibility
- Thresholds, caps and minimum attainment
- Refund/cancellation clawbacks and reversals
- Partial payment and collection-based commission rules
- Dispute and adjustment workflow
- Approval matrix and segregation of duties
- Payout batches, payroll/Finance integration and reconciliation
- Currency and rounding policy
- Statement per salesperson and audit export

### Critical accounting rules

- Define commission basis explicitly: booked deal value, invoiced net value, collected value or gross margin.
- Snapshot the applicable rule/version and basis at calculation time.
- Do not silently recalculate approved historical commissions when a rule changes.
- A reversal must create a traceable adjustment/reversal record; do not delete paid commissions.
- Approval and payout must be separate states.
- Finance/payroll posting must be idempotent and reconciled.

### Acceptance criteria

- A won deal or qualifying financial event creates at most one commission calculation for the same idempotency key.
- Rule selection is deterministic and explainable.
- Manager approval is recorded with actor and timestamp.
- Approved payout batches reconcile to Finance/Payroll.
- Refunds/credit notes trigger configured clawback rules.
- Salesperson statements show basis, rate, adjustments, approval and payment status.

## 4.6 AI-powered lead qualification and recommendations

### Reuse

- Existing `calculate_lead_score()` and `rescore_lead()`
- `ScoreFact`, score explanation route
- Lead source, engagement, activity and recency fields
- Call, transcript and call assessment structures
- Existing CRM journey and activity actions

### AI roadmap

**Tier 1 — reliable deterministic qualification**

- Keep current score as a transparent baseline.
- Add structured fit, intent, engagement and readiness sub-scores.
- Add required qualification fields and evidence.
- Calibrate score thresholds against sales outcomes.
- Add confidence/data completeness and stale-score indicators.

**Tier 2 — predictive model**

- Train only when enough correctly labelled won/lost/qualified outcomes exist.
- Use temporal train/test splits to avoid leakage.
- Measure precision, recall, calibration and lift by tenant/segment.
- Compare against the existing rule baseline.
- Store model version, training window, feature set and evaluation metrics.
- Provide a safe fallback to deterministic scoring.

**Tier 3 — next-best-action recommendations**

- Recommend call, email, demo, nurture, disqualify, assign specialist or manager review.
- Show evidence and confidence.
- Explain why the recommendation is relevant.
- Human approval for material actions.
- No autonomous price commitments, contract promises, consent changes or deal closure.

### Guardrails

- Do not infer consent from phone/email presence.
- Do not use protected/sensitive attributes as qualification features.
- Respect tenant isolation and role permissions.
- Keep score explanation available to authorised users.
- Log recommendation, model version, action taken and human override.
- Monitor drift, false positives, fairness and outcome quality.

### Acceptance criteria

- Existing rule score remains deterministic and testable.
- AI recommendations are distinguishable from actual business facts.
- Users can accept/reject recommendations and record a reason.
- A model cannot be promoted without evaluation and rollback capability.

## 4.7 Advanced campaign ROI and multi-touch attribution

### Reuse

- Lead UTM fields
- CRM attribution report
- Marketing Campaign budget/spend
- CRM Engagement and EmailEvent
- CampaignSend
- Sales Customer, SalesOrder and Finance actuals

### New attribution ledger

Introduce an append-only `marketing_touchpoints` or equivalent canonical event ledger, owned by the appropriate CRM/Marketing boundary, with:

- tenant and anonymous/session/contact/lead/customer identifiers
- event type and event timestamp
- source, medium, campaign, term, content
- provider, page/form, campaign/ad-set/ad/creative IDs
- click IDs and external event IDs
- landing page/referrer
- consent/legal basis and capture provenance where required
- linked lead/deal/order/customer IDs when resolved
- ingestion source and dedupe key

Preserve first touch and last touch on the customer journey as projections, but retain all touchpoints for attribution models.

### Attribution models

Implement and compare:

- First touch
- Last touch
- Linear
- Position-based (U-shaped)
- Time decay
- Optional data-driven attribution only after sufficient quality/volume

### ROI calculations

- Spend: imported/recorded campaign spend with currency and date range.
- Attributed revenue: allocate actual order/invoice revenue according to the selected model.
- Gross profit / contribution margin: use Finance/COGS where available.
- ROAS = attributed revenue ÷ ad spend.
- ROI = (attributed gross profit − campaign cost) ÷ campaign cost.
- CAC = acquisition spend ÷ newly acquired customers.
- Cost per qualified lead and cost per opportunity.
- Conversion rate by channel, campaign, creative and landing page.

Never treat lead count or deal estimate as realised revenue. Refunds, credit notes and cancellations must adjust realised revenue consistently.

### Acceptance criteria

- A lead can be traced from touchpoint to deal to customer to order/invoice.
- Reports can compare attribution models without rewriting source records.
- Spend and revenue currency/date boundaries are explicit.
- Duplicate webhooks and conversion events do not inflate results.
- Campaign ROI reconciles to Finance actuals.

---

# 5. Unified event and integration architecture

## 5.1 Canonical domain events

Use versioned event contracts. At minimum:

- `lead.received`
- `lead.created`
- `lead.updated`
- `lead.assigned`
- `lead.qualified`
- `lead.scored`
- `lead.converted`
- `deal.created`
- `deal.stage_changed`
- `deal.won`
- `deal.lost`
- `customer.created`
- `customer.lifecycle_changed`
- `customer.at_risk`
- `journey.enrolled`
- `journey.step_completed`
- `campaign.scheduled`
- `campaign.send_started`
- `campaign.recipient_sent`
- `campaign.recipient_failed`
- `campaign.converted`
- `ticket.created`
- `ticket.assigned`
- `ticket.message.created`
- `ticket.sla_breached`
- `ticket.escalated`
- `ticket.resolved`
- `ticket.reopened`
- `commission.calculated`
- `commission.approved`
- `commission.paid`
- `order.created`
- `invoice.posted`
- `payment.received`
- `touchpoint.recorded`

Each event must include `event_id`, `event_type`, `schema_version`, `tenant_id`, `occurred_at`, `correlation_id`, `causation_id` and payload.

## 5.2 Reliability requirements

The repository has an in-process event publisher. In-process fan-out is useful during development but is not, by itself, a durable production event delivery guarantee.

Implement:

- Transactional outbox write in the same DB transaction as the business change
- Background dispatcher with bounded batches and row locking
- Consumer inbox/idempotency ledger
- Retry with exponential backoff and jitter
- Dead-letter state and replay tooling
- Event schema versioning
- Correlation IDs and structured logs
- Per-tenant rate limits and queue isolation where necessary
- Monitoring for oldest pending event, retry count and dead-letter volume

Do not perform long external HTTP sends inside the lead/ticket/deal database transaction.

## 5.3 Integration adapter boundary

External providers connect through Integrations. CRM, Support and Marketing call internal adapter services; they do not call Meta/Google/WhatsApp directly.

Required adapters, sequenced by business priority:

1. Website form API and embeddable form
2. Meta Lead Ads webhook + lead hydration
3. WhatsApp inbound/outbound and Click-to-WhatsApp metadata
4. Google Ads lead form webhook/import
5. Email inbound/outbound
6. Instagram and Messenger messaging
7. CSV/XLSX import and partner API

For each connector: credential setup, signature verification, tenant mapping, health status, test event, replay protection, provider rate-limit handling and disconnect/revocation procedure.

---

# 6. Target data ownership and schema changes

This is a logical design. Reuse existing tables wherever possible and add migrations only after confirming the live model and database state.

| Entity / table family                                                       | Owner                         | Purpose                                       |
| --------------------------------------------------------------------------- | ----------------------------- | --------------------------------------------- |
| `crm_leads`, `crm_contacts`, `crm_companies`, `crm_deals`, `crm_activities` | CRM                           | Prospect and sales relationship records       |
| `crm_stages`, `crm_lead_sources`, `crm_territories`, `crm_quotas`           | CRM                           | Sales configuration and targets               |
| `crm_commission_rules`, `crm_commissions`                                   | CRM                           | Commission calculation and approval records   |
| `crm_journeys`, `crm_journey_enrollments`                                   | CRM                           | Lifecycle/sales journey orchestration         |
| `crm_consent_records`, `crm_engagements`, `crm_score_facts`                 | CRM                           | Consent, interaction and score history        |
| `marketing_campaigns`, `marketing_segments`, `marketing_campaign_sends`     | Marketing                     | Campaign and audience definitions             |
| Proposed campaign recipient/template/conversion records                     | Marketing                     | Execution, delivery and campaign outcomes     |
| `support_tickets`, `support_ticket_messages`                                | Support                       | Ticket and conversation source of truth       |
| Proposed SLA policies/events/CSAT                                           | Support                       | Service-level operation and customer feedback |
| `customers`, `sales_orders`                                                 | Sales                         | Canonical customer and commercial orders      |
| `finance_invoices`, `finance_payments`, journals                            | Finance                       | Financial actuals and postings                |
| Proposed lifecycle events/health snapshots                                  | Customer Success/CRM boundary | Lifecycle projection and health history       |
| Proposed attribution touchpoint ledger                                      | Marketing/CRM boundary        | Immutable cross-channel attribution           |
| Analytics views/reports                                                     | Analytics                     | Read-only cross-module metrics                |

All new tenant-owned entities must:

- Carry `tenant_id`.
- Enforce tenant-scoped queries and foreign-key ownership.
- Have appropriate created/updated/audit metadata.
- Have unique constraints for provider IDs and idempotency keys.
- Avoid storing raw sensitive provider payloads indefinitely.
- Have explicit retention and deletion/anonymisation policies.
- Be covered by Alembic migrations and rollback/recovery plans.

---

# 7. Revised implementation phases

The work must be executed in order. Do not skip the safety, integration or test gates.

## Phase 0 — Baseline, security and production readiness

**Goal:** establish a trustworthy baseline before expanding workflows.

Tasks:

1. Re-fetch current default branch and record exact commit SHA.
2. Inspect migrations, database schema, feature flags, routes, permissions and frontend navigation.
3. Run backend lint/type checks, unit tests, migration checks and frontend tests/build.
4. Confirm every module router is mounted and every permission is registered.
5. Review tenant scoping for every CRM/Support/Marketing/Analytics query.
6. Audit webhook signature verification, tenant resolution and replay protection.
7. Fix consent semantics: phone presence must never mean marketing opt-in.
8. Add correlation IDs and structured logs to ingestion, assignment, send and hand-off.
9. Establish CI baseline and a reproducible staging test environment.

**Exit gate:** no unresolved critical tenant-isolation, consent, webhook-authentication or data-integrity defect; baseline checks documented.

## Phase 1 — Canonical intake and identity resolution

Tasks:

1. Define versioned `LeadIntakeRequest` and normalized source payload.
2. Implement `LeadIntakeService` as the only lead creation/update path.
3. Refactor manual, WhatsApp and Meta lead paths to use the service.
4. Add public website form endpoint with tenant/form token and abuse controls.
5. Add Google Ads and other provider adapters after their credentials and webhook contracts are verified.
6. Implement provider-event idempotency and database uniqueness.
7. Normalize email/phone and implement safe duplicate resolution.
8. Preserve first-touch and append later touchpoints.
9. Capture channel/purpose consent with evidence; implement withdrawal.
10. Add import preview, validation, duplicate report and import audit.

**Tests:** duplicate webhook, concurrent identical lead submissions, same phone across tenants, missing consent, invalid signature, replayed event, partial payload, provider timeout.

**Exit gate:** no valid intake event is silently lost; repeated intake is idempotent; every accepted lead has source and tenant provenance.

## Phase 2 — Assignment, routing and response SLA

Tasks:

1. Reuse Territory matching.
2. Add routing pools and eligibility rules.
3. Add round-robin cursor with atomic update/locking.
4. Add least-loaded and capacity/availability fallback.
5. Add assignment history and override reasons.
6. Define lead owner vs inbox assignee behaviour.
7. Add unassigned queue and escalation.
8. Create first-response activity and SLA deadlines.
9. Add manager/team workload dashboard and routing simulation.

**Tests:** simultaneous lead creation, inactive owner, unavailable owner, territory conflict, manual override, round-robin fairness, full pool, reassignment audit.

**Exit gate:** every lead is assigned by deterministic policy or placed in a visible, SLA-governed unassigned queue.

## Phase 3 — Reliable CRM workflow and journeys

Tasks:

1. Audit current journey step actions and supported action types.
2. Add journey versioning and validation.
3. Add durable step execution ledger and idempotency.
4. Add scheduler/worker, retry/backoff, dead-letter and replay.
5. Add wait, branch, exit, goal and re-entry semantics.
6. Add task reminders, overdue escalation and owner notifications.
7. Gate all external actions by consent, channel rules and quiet hours.
8. Add workflow execution history and admin controls.

**Tests:** worker restart mid-step, duplicate event, repeated processing, failed provider send, opt-out mid-journey, invalid step, journey edit while contacts are enrolled.

**Exit gate:** journeys execute reliably across restarts and do not send prohibited or duplicate messages.

## Phase 4 — Complete Support / Helpdesk

Tasks:

1. Extend existing Support models; do not create a parallel ticket module.
2. Add SLA policy, business calendar and timer computation.
3. Add breach scheduler and escalation rules.
4. Add team/queue/skill assignment and routing.
5. Connect inbound web/email/WhatsApp/social events to ticket creation/reply.
6. Add message thread correlation and provider idempotency.
7. Add attachment security and public/internal message enforcement.
8. Add CSAT, resolution category, reopen policy and reports.
9. Add customer 360 ticket history and CRM timeline references.
10. Keep Project Task creation idempotent for tickets requiring delivery work.

**Tests:** SLA business-hours boundary, breach while no user is online, internal note never sent externally, repeated inbound message, customer reply reopens ticket, cross-tenant ticket ID access, CSAT and reopen flow.

**Exit gate:** Support tickets are operationally assignable, SLA-managed, omnichannel where configured and visible from Customer 360.

## Phase 5 — Marketing campaign execution

Tasks:

1. Add safe segment filter evaluator using an allow-listed field/operator map.
2. Add segment preview, count and eligibility explanation.
3. Add templates with versions, provider approval state and language.
4. Add recipient-level send ledger.
5. Build background campaign executor with batch size, rate limit and pause/resume.
6. Use Integrations adapters for sends.
7. Add consent, suppression, unsubscribe, quiet hours and channel-window checks.
8. Process delivery/read/failure webhooks.
9. Add retry, terminal failure and dead-letter/replay.
10. Connect recipient and conversion events to CRM attribution.

**Tests:** segment injection attempts, changing segment between preview and launch, duplicate send prevention, provider throttling, invalid template, opt-out, partial batch failure and resume.

**Exit gate:** a campaign can be safely configured, previewed, approved, launched, paused, resumed, measured and reconciled at recipient level.

## Phase 6 — Customer 360 and lifecycle management

Tasks:

1. Define canonical customer identity and CRM/Sales relationship rules.
2. Build Customer 360 read model/API from Sales, CRM, Finance, Support and Projects.
3. Add lifecycle stage configuration and transition history.
4. Add onboarding plans, milestones and customer-success owner.
5. Add customer health score with component explanation and freshness.
6. Add renewal/reorder and expansion opportunity workflows where applicable.
7. Add at-risk signals from engagement, ticket, payment and adoption data.
8. Add retention, dormant and churn reasons.
9. Trigger approved lifecycle journeys.
10. Add role-aware masking for financial and personal information.

**Tests:** customer merge, lead conversion, duplicate customer prevention, lifecycle transition history, health score reproducibility, tenant isolation, permission masking.

**Exit gate:** an authorised user can understand a customer's complete commercial and service relationship without duplicate master records.

## Phase 7 — Forecasting and quota management

Tasks:

1. Audit and complete existing deal weighted-amount calculations.
2. Validate stage probability and close-date transition rules.
3. Add forecast categories and explicit commit criteria.
4. Add immutable forecast snapshots by period/team/owner/territory.
5. Add forecast adjustments with reasons and audit.
6. Connect actuals to Sales Orders and Finance posted invoices/receipts.
7. Add forecast vs actual and historical accuracy.
8. Add scenario analysis and data-quality warnings.
9. Add product/fulfilment risk inputs where applicable.
10. Add executive and manager drill-down screens.

**Tests:** probability change, closed deal exclusion, duplicate order/revenue, snapshot immutability, period boundary, timezone and currency consistency.

**Exit gate:** forecasts reconcile to actuals and have explainable historical accuracy.

## Phase 8 — Commission and sales incentives

Tasks:

1. Define commissionable event and basis (booked, invoiced, collected or margin).
2. Add versioned effective-dated plans.
3. Add tiering, accelerators, caps, splits and team incentives.
4. Add clawbacks/reversals for refunds and credit notes.
5. Add disputes and adjustments.
6. Separate calculated, pending, approved, payable, paid and reversed states.
7. Add salesperson commission statements.
8. Integrate approved payout batches with Finance/Payroll through idempotent posting.
9. Add reconciliation and audit export.
10. Apply segregation of duties and approval matrix.

**Tests:** duplicate won event, overlapping rule dates, split commission, refund after payout, approval separation, payroll export retry, rounding and currency.

**Exit gate:** every payout is explainable, approved, idempotent and reconciled.

## Phase 9 — AI qualification and next-best action

Tasks:

1. Establish baseline performance of current `rule-v1`.
2. Add structured qualification evidence and fit/intent/engagement components.
3. Build labelled outcome dataset and data-quality report.
4. Train/test a predictive model only when data sufficiency criteria are met.
5. Compare with rule baseline and require model approval.
6. Add confidence and explanation UI.
7. Add next-best-action recommendation service.
8. Add human accept/reject and override reason.
9. Monitor drift, fairness, precision/recall and business lift.
10. Add rollback to deterministic scoring.

**Tests:** feature leakage, missing data, low confidence, model version change, tenant boundary, stale model, human override and fallback.

**Exit gate:** AI demonstrably improves qualification or prioritisation over the rule baseline without bypassing human controls.

## Phase 10 — Attribution, ROI and analytics

Tasks:

1. Implement canonical touchpoint ledger and provider IDs.
2. Capture landing, click, form, conversation, email, call and offline events.
3. Add campaign/ad spend import and currency/date normalization.
4. Link touchpoints to lead, deal, customer, order and Finance actuals.
5. Implement first-touch and last-touch first; then linear, position-based and time-decay.
6. Add attribution model versioning and comparison.
7. Calculate CAC, cost per qualified lead, cost per opportunity, ROAS and ROI.
8. Reconcile attributed revenue to invoices/payments and handle refunds.
9. Add campaign and channel dashboards with drill-down.
10. Add Meta Conversions API only after event dedupe, consent and revenue linkage are correct.
11. Add scheduled materialised views/report refresh and freshness monitoring.

**Tests:** multiple touchpoints, cross-device identity resolution policy, duplicate conversions, refund, currency conversion, timezone boundary, unattributed revenue and attribution model version change.

**Exit gate:** every reported ROI number can be traced to spend, attribution model, touchpoints and financial actuals.

## Phase 11 — Production hardening and release

Tasks:

1. Full regression across CRM, Marketing, Support, Sales, Finance and Integrations.
2. Load tests for webhook intake, round-robin assignment, journey worker and campaign sends.
3. Security tests for tenant isolation, permissions, webhooks, uploads and exports.
4. Data migration rehearsal and rollback plan.
5. Queue, scheduler and outbox monitoring.
6. Alerting for stuck leads, unassigned leads, breached SLAs, failed sends, dead-letter events and payout failures.
7. Operational runbooks and support ownership.
8. Production canary, reconciliation and rollback.
9. User acceptance testing by sales, marketing, support and finance.
10. Release sign-off with evidence.

**Exit gate:** all critical workflows pass staging acceptance, production monitoring is active and rollback/reconciliation procedures are proven.

---

# 8. API and UI workstreams

Exact route names must follow existing router conventions and be finalised after inspecting the current OpenAPI contract.

| Area          | API/UI deliverable                                                                                 |
| ------------- | -------------------------------------------------------------------------------------------------- |
| Lead intake   | Public form endpoint, source connection settings, import wizard, intake event log                  |
| Assignment    | Routing rules, pools, round-robin configuration, simulation, assignment history, unassigned queue  |
| Qualification | Score explanation, qualification rubric, recommended next action, override controls                |
| Journeys      | Journey builder, validation, version history, execution log, retry/dead-letter controls            |
| Marketing     | Segment builder/preview, template manager, campaign launch/pause/resume, recipient delivery ledger |
| Support       | Queue views, SLA policies, assignment, escalation, CSAT, channel/thread timeline                   |
| Customer 360  | Customer overview, lifecycle, contacts, deals, orders, invoices, tickets, projects, engagements    |
| Forecasting   | Forecast board, categories, snapshots, adjustments, actual-vs-forecast                             |
| Incentives    | Commission plans, calculation preview, approval, disputes, payout batches, statements              |
| Attribution   | Touchpoint explorer, campaign/ad performance, model comparison, ROI drill-down                     |
| Analytics     | Executive dashboard, saved reports, exports, scheduled refresh and data freshness                  |

All write endpoints require explicit permission checks, tenant scoping, audit records and idempotency where requests can be retried.

---

# 9. Security, privacy and compliance requirements

1. Tenant isolation on every read, write, join, export, worker and webhook path.
2. Webhook signature verification and replay protection.
3. Provider credential encryption and rotation.
4. Purpose-specific consent with capture evidence, policy version and revocation.
5. No implicit opt-in from phone/email presence.
6. Suppression lists and unsubscribe processing before campaign sends.
7. Internal support notes never leave the system.
8. Financial and personal fields masked by permission.
9. AI feature governance and exclusion of protected/sensitive features.
10. Audit trail for assignment, lifecycle changes, deal transitions, commission approvals and payout.
11. Retention and deletion/anonymisation policy for raw webhook payloads and marketing data.
12. Export/download permission checks and audit.
13. Rate limits and abuse protection on public forms and webhooks.
14. Secrets must never appear in logs, events or error messages.

---

# 10. Test strategy and production acceptance

## 10.1 Required automated test layers

- Unit tests: scoring, qualification, attribution calculations, commission calculations, SLA calendars and lifecycle transitions.
- Service tests: intake, dedupe, assignment, conversion, journeys, campaign execution, ticket routing and payout.
- API tests: permissions, schemas, validation, idempotency and tenant isolation.
- Integration tests: Meta/Google/WhatsApp/email adapters using provider fixtures and mocked external calls.
- Concurrency tests: duplicate lead intake, round robin, journey execution, campaign send and commission calculation.
- Migration tests: fresh database upgrade, upgrade from supported existing revision and rollback/recovery rehearsal.
- Frontend tests: form validation, routing configuration, journey builder, support queue, customer 360, forecast and commission screens.
- Playwright E2E: one complete happy path per critical workflow.
- Load tests: webhook bursts, campaign batches and worker backlog.

## 10.2 End-to-end acceptance scenarios

1. Website lead → dedupe → score → round robin → first-response SLA → activity → deal → won → Sales Customer.
2. Meta lead webhook replay → one lead only → source/UTM preserved → assignment history.
3. Google Ads lead → campaign/ad attribution → qualification → opportunity.
4. WhatsApp inbound → consent-aware identity resolution → CRM engagement or Support ticket according to intent.
5. Customer reply to resolved ticket → ticket reopens → SLA restarts according to policy.
6. Ticket SLA breach → escalation → manager queue → resolution → CSAT.
7. Lead journey → wait → branch → task/message → exit on conversion or opt-out.
8. Marketing campaign → dynamic segment → recipient ledger → provider callbacks → conversion.
9. Customer at-risk signal → customer-success task → approved retention journey.
10. Deal forecast snapshot → closed order/invoice → actual vs forecast.
11. Won deal → commission calculation → approval → payout batch → Finance/Payroll reconciliation.
12. Multi-touch path → lead → deal → order/invoice → attribution model comparison and ROI.

## 10.3 Release blockers

Do not call the CRM/revenue-operations scope production complete if any of these remain:

- A valid lead source silently drops leads.
- A repeated webhook creates duplicate leads, messages, tickets, orders or commissions.
- Tenant data can be read or mutated across tenants.
- Marketing messages can be sent without valid consent/policy checks.
- A lead can remain unassigned without queue visibility and SLA.
- Ticket SLA fields exist but timers are not enforced.
- Campaign records can be marked sent without recipient-level delivery evidence.
- Commission can be paid twice or changed after approval without an adjustment record.
- Forecasts count CRM estimates as actual revenue.
- Campaign ROI cannot reconcile to Finance actuals.
- Background jobs can fail permanently without retry/dead-letter visibility.
- Critical workflows lack automated tests and staging acceptance evidence.

---

# 11. Recommended implementation priority

The highest-risk and highest-dependency sequence is:

1. Phase 0: security, consent, baseline and observability.
2. Phase 1: unified lead intake and identity.
3. Phase 2: routing and SLA.
4. Phase 3: reliable journeys and event execution.
5. Phase 4: complete Support using the existing module.
6. Phase 5: execute campaigns using existing Marketing records.
7. Phase 6: Customer 360 and lifecycle.
8. Phase 7: forecast snapshots and accuracy.
9. Phase 8: commission rules and Finance/Payroll payout.
10. Phase 9: predictive AI after clean outcome data exists.
11. Phase 10: multi-touch attribution and ROI after reliable touchpoint and revenue data exists.
12. Phase 11: production release hardening.

**Dependency warning:** do not prioritise predictive AI or multi-touch ROI before identity resolution, consent, event reliability and financial revenue linkage are trustworthy. Those features will produce misleading output if their input data is incomplete.

---

# 12. Definition of done

The combined CRM, Customer Lifecycle and Revenue Operations scope is complete only when:

- All configured lead sources have verified end-to-end intake tests.
- Every lead is routed or placed in a monitored unassigned queue.
- Dedupe and idempotency work under concurrent requests.
- Lead qualification is explainable and overrideable.
- Journeys and campaigns execute reliably with retries and consent enforcement.
- Support operates with real SLA timers, assignment, escalation and customer context.
- Customer 360 uses the canonical Sales Customer and reads related ERP modules.
- Lifecycle changes, health signals and churn outcomes are auditable.
- Forecasts show snapshots, categories and actual-vs-forecast accuracy.
- Commissions have effective-dated rules, approvals, reversals and reconciled payouts.
- AI recommendations are evaluated, governed and safely fall back to deterministic rules.
- Attribution traces touchpoints to actual financial outcomes and supports model comparison.
- Tenant isolation, RBAC, audit, retention and monitoring are verified.
- Backend/frontend tests, migrations, E2E and load/security tests pass.
- Staging UAT is signed off by Sales, Marketing, Support and Finance.
- Production deployment, monitoring and rollback are verified.

---

# 13. Important implementation notes

- This document is an implementation plan based on static inspection of the reviewed GitHub revision. It does not mean the listed phases have been coded, deployed or tested.
- Existing docs in the repository include older module-state snapshots. Where those documents conflict with later code, this plan uses the inspected code paths and identifies the discrepancy rather than assuming the old status is still current.
- The review does not prove that provider credentials, production webhooks, external ad accounts, background workers or scheduled jobs are configured in a live tenant.
- A route, model, schema or frontend navigation item alone is not proof of a complete production workflow.
- Before implementation, re-check the latest default branch and migrations. If the branch has moved since the reviewed SHA, re-run this gap assessment against the new revision.
- Keep implementation in small, reviewable phases with a branch/PR, migration, tests and evidence for each phase. Do not report a phase complete merely because its code was committed.

---

# 14. Code references reviewed

The following paths were inspected or used as codebase evidence:

**CRM**

- `backend/app/modules/crm/models.py`
- `backend/app/modules/crm/service.py`
- `backend/app/modules/crm/scoring.py`
- `backend/app/modules/crm/router.py`
- `backend/app/modules/crm/workflow_router.py`
- `backend/app/modules/crm/schemas.py`
- `frontend/src/pages/resources/crm.jsx`

**Marketing**

- `backend/app/modules/marketing/models.py`
- `backend/app/modules/marketing/router.py`
- `docs/modules/11-MARKETING.md`
- `frontend/src/lib/nav.js`
- `frontend/src/App.jsx`

**Support**

- `backend/app/modules/support/models.py`
- `backend/app/modules/support/router.py`
- `backend/app/modules/support/service.py`
- `frontend/src/pages/Support.jsx`
- `docs/modules/10-SUPPORT.md`

**Sales, Finance and HR**

- `backend/app/modules/sales/models.py`
- `backend/app/modules/finance/models.py`
- `backend/app/modules/hr/models.py`
- `backend/app/modules/hr/router.py`

**Analytics, AI and architecture**

- `backend/app/modules/analytics/service.py`
- `backend/app/modules/ai/service.py`
- `backend/app/core/events.py`
- `docs/HERITEX_ERP_AUDIT/modules/00-MASTER-ARCHITECTURE.md`
- `docs/HERITEX_ERP_AUDIT/PLAN-CONFORMANCE-CHECKLIST.md`

---

**End of revised implementation plan.**

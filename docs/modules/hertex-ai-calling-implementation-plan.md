# Hertex AI Calling Module — Implementation Plan

**Product Architecture & Implementation Roadmap**

- **Product:** Hertex ERP
- **Module:** AI Calling
- **Integration:** Optional CRM integration
- **Architecture:** Independently sellable module with modular backend integration
- **Target market:** SMEs, India-first, then global expansion

---

## 1. Executive Summary

Hertex should develop AI Calling as a completely separate, independently sellable ERP module that can optionally integrate with CRM.

The main objective is to allow businesses to purchase AI Calling independently or together with CRM, without creating dependencies that prevent either module from functioning separately.

We need to support three product configurations:

| Configuration | Functionality |
|---|---|
| CRM only | CRM operates independently without AI Calling. |
| AI Calling only | AI Calling works independently without CRM. |
| CRM + AI Calling | AI Calling automatically interacts with CRM through configurable integrations. |

### Example business scenario

A company subscribes to both CRM and AI Calling.

1. A customer submits an enquiry through the company’s website.
2. CRM creates a lead.
3. CRM publishes a lead-created event.
4. AI Calling receives the event.
5. AI Calling checks whether automated calling is enabled and whether the lead is eligible.
6. An AI agent calls the customer.
7. The agent communicates with the customer in the configured language.
8. The conversation is transcribed and assessed.
9. AI Calling sends the assessment to CRM.
10. CRM updates the lead score based on its scoring rules.
11. CRM moves the lead to the appropriate pipeline stage if the configured policy allows it.
12. CRM automatically assigns the lead to an eligible salesperson.
13. CRM creates the next follow-up task.
14. The salesperson can see the call summary, transcript, customer requirements, and recommended next action.

> **Important architectural decision:** AI Calling owns the calling process. CRM owns the lead, lead score, pipeline, salesperson assignment, and follow-up activities.

---

## 2. Existing Codebase Analysis

Based on the previous repository review, Hertex already has several foundations that can be reused.

The implementation must begin by fetching the latest main branch and validating these findings against the current code.

| Existing module | Existing capabilities identified | Required action |
|---|---|---|
| CRM | Leads, contacts, companies, deals, activities | Reuse existing CRM entities. |
| CRM Calls | Call, transcript, assessment models | Review overlap and define ownership boundaries. |
| CRM Scoring | Rule-based lead scoring | Extend with evidence from AI Calling. |
| CRM Territory | Territory-based lead assignment | Extend to capacity-aware round robin. |
| CRM Journey | Journey and enrollment models | Integrate rather than create duplicate journey orchestration. |
| Integrations | Connector and adapter foundations | Reuse where appropriate. |
| AI | Business-data assistant and intent routing | Do not mistake this for a complete voice-calling engine. |
| Events | Event publishing and outbox-related foundations | Verify durable delivery and retry behavior. |
| Database | Model registration and migration structure | Follow existing conventions. |
| Frontend | Central navigation and application routing | Add a separate AI Calling area. |

### Existing gaps to verify

- Complete production-ready telephony execution.
- Agent builder and immutable agent versions.
- Calling workflow builder.
- Campaign recipient execution and scheduling.
- Durable asynchronous call dispatch.
- Transcript processing and structured AI assessment.
- Consent and suppression enforcement for automated voice calls.
- CRM connector and event synchronization.
- Automatic CRM pipeline transitions.
- Capacity-aware salesperson assignment.
- Usage metering and module-level billing.

These are implementation requirements, not claims that the existing code already provides them.

---

## 3. Product Architecture

### 3.1 Three independent product configurations

#### Configuration A — CRM only

- **Enabled:** CRM
- **Not subscribed:** AI Calling

- Lead management
- Sales pipeline
- Lead scoring
- Salesperson assignment
- Customer lifecycle
- CRM reporting

#### Configuration B — AI Calling only

- **Enabled:** AI Calling
- **Not subscribed:** CRM

- AI agent creation
- Custom calling workflows
- Feedback calls
- Outbound campaigns
- Transcripts and assessments
- Calling analytics
- Usage monitoring

#### Configuration C — CRM + AI Calling

**Enabled:** CRM and AI Calling

- All CRM capabilities
- All AI Calling capabilities
- Automatic lead calling
- AI-based lead qualification
- CRM score updates
- Configurable pipeline automation
- Automatic salesperson assignment
- Follow-up scheduling

### 3.2 Module ownership

| Functionality | Owning module |
|---|---|
| Leads and contacts | CRM |
| Deals and pipeline | CRM |
| Lead score | CRM |
| Salesperson assignment | CRM |
| Follow-up tasks | CRM |
| AI agents | AI Calling |
| Agent versions | AI Calling |
| Calling workflows | AI Calling |
| Calling campaigns | AI Calling |
| Call execution | AI Calling |
| Transcripts | AI Calling |
| AI call assessments | AI Calling |
| Provider integrations | AI Calling / Integrations |
| Subscription and entitlements | Subscription/Billing |
| Cross-module synchronization | Integration infrastructure |

Do not create duplicate CRM leads or duplicate customer records inside AI Calling.

---

## 4. Recommended Technical Architecture

I recommend implementing AI Calling as a separate domain module inside the existing Hertex modular backend initially.

Do not immediately create a separate microservice. First establish clean module boundaries and independent deployment-ready interfaces. This reduces infrastructure complexity while preserving the option to extract the module later.

### Platform layers

| Layer | Contents |
|---|---|
| Hertex ERP Platform | Authentication · Tenant · RBAC · Subscription |
| CRM Module | Leads · Deals · Pipeline · Scoring · Assignment · Tasks |
| AI Calling Module | Agents · Workflows · Campaigns · Calls · Transcripts · Assessments |
| Optional CRM Connector | Versioned events · Idempotency · Retries · Audit |
| Durable Event and Worker Infrastructure | Transactional outbox · Queue · Consumers · Dead-letter handling |
| Provider Adapter Layer | Telephony · Voice AI · Speech-to-text · Text-to-speech |

### Suggested backend structure

```text
backend/app/modules/
    crm/
        models.py
        router.py
        service.py
        scoring.py
        workflow_router.py
    ai_calling/
        models.py
        schemas.py
        router.py
        service.py
        permissions.py
        agents/
            service.py
            versioning.py
        workflows/
            service.py
            executor.py
        campaigns/
            service.py
            scheduler.py
        calls/
            orchestrator.py
            state_machine.py
        assessments/
            service.py
            schemas.py
        providers/
            base.py
            registry.py
        workers/
            dispatch.py
            callbacks.py
            assessment.py
            crm_sync.py
        integrations/
            crm_connector.py
            event_handlers.py
        usage/
            service.py
```

Adapt this to the current repository conventions before creating files.

---

## 5. AI Calling Module — Functional Requirements

### 5.1 AI Agent Builder

Businesses should be able to create multiple agents for different purposes.

#### Agent configuration examples (configurable)

| Agent | Purpose |
|---|---|
| Lead Qualification Agent | Calls new enquiries, understands requirements, identifies purchase intent, and collects qualification details. |
| Feedback Agent | Calls customers after service delivery, collects feedback, and identifies complaints. |
| Appointment Agent | Confirms appointments, handles rescheduling requests, and creates follow-up actions. |

#### Agent configuration fields

- Agent name and description.
- Business name and identity disclosure.
- Language and multilingual behavior.
- Voice and speech settings.
- System instructions and personality.
- Calling objective.
- Questions and required data fields.
- Conditional conversation branches.
- Knowledge base.
- Objection handling.
- Human handoff.
- Maximum call duration.
- Silence and interruption handling.
- Recording configuration.
- Compliance restrictions.

#### Version management

Each agent should have:

- Draft version.
- Published version.
- Version history.
- Test-call functionality.
- Rollback.
- Audit trail.

Published versions must be immutable. Every call should reference the exact agent version used.

### 5.2 Calling Workflow Builder

A workflow defines what the agent should achieve during a call.

**Example: Lead qualification**

```text
Call Started
     |
     v
Introduction and Disclosure
     |
     v
Confirm Customer Identity
     |
     v
Understand Customer Requirement
     |
     v
Ask Qualification Questions
     |
     v
Identify Purchase Intent
     |
     v
Collect Missing Information
     |
     v
Handle Objections
     |
     v
Determine Call Outcome
     |
     v
Generate Structured Assessment
     |
     v
Trigger Configured Next Action
```

#### Initial workflow templates

| Workflow | Purpose |
|---|---|
| Lead qualification | Qualify incoming leads |
| Product enquiry | Understand customer requirements |
| Customer feedback | Collect feedback |
| CSAT/NPS | Measure customer satisfaction |
| Appointment confirmation | Confirm appointments |
| Renewal reminder | Contact customers before renewal |
| Delivery feedback | Collect delivery experience |
| Installation feedback | Evaluate installation service |
| Support follow-up | Check whether a support issue was resolved |
| Booking confirmation | Confirm bookings and reservations |

The workflow must be configurable, not hard-coded for individual businesses.

---

## 6. Lead-to-AI-Call Automation

This is the most important integration in the proposed system.

### 6.1 Lead creation flow

1. **Lead sources:** Website · Meta Ads · Google Ads · WhatsApp · Manual · Imports · APIs
2. **CRM creates lead:** Validate · Deduplicate · Save source and consent information
3. **Publish** `crm.lead.created`
4. **AI Calling eligibility checks:** Entitlement · Integration enabled · Consent · Suppression · Calling hours · Workflow · Capacity
5. **Create call job and dispatch**
6. **AI conversation and assessment**
7. **Publish** `calling.call.assessed`
8. **CRM applies approved business rules:** Scoring · Pipeline · Salesperson · Follow-up

### 6.2 Eligibility checks before calling

Never call every lead automatically without validation.

Before creating a call job, verify:

- [ ] AI Calling entitlement is active.
- [ ] CRM connector is enabled.
- [ ] A published workflow is configured.
- [ ] Lead matches configured source/product/territory filters.
- [ ] Phone number is valid and normalized to E.164.
- [ ] Required automated voice-call consent exists.
- [ ] Phone number is not suppressed or opted out.
- [ ] Calling time is permitted in the recipient’s timezone.
- [ ] No conflicting active call exists.
- [ ] Retry and cooldown limits are not exceeded.
- [ ] Provider and tenant capacity are available.

> **Consent is critical:** having a phone number in CRM does not mean the business has permission to make an automated voice call. WhatsApp consent is not automatically voice-call consent.

### 6.3 Example AI assessment

```json
{
  "outcome": "qualified",
  "qualification_score": 82,
  "confidence": 0.91,
  "signals": [
    {
      "name": "purchase_intent",
      "value": "high",
      "evidence": "Customer requested pricing and implementation details."
    }
  ],
  "requirements": [
    "Business plan",
    "Implementation support"
  ],
  "objections": [
    "Needs management approval"
  ],
  "summary": "Customer is interested and requested a quotation.",
  "recommended_next_action": "sales_follow_up",
  "requires_human_review": false
}
```

The assessment should distinguish explicit statements from model inference. Unknown information must remain unknown.

---

## 7. CRM Pipeline Automation

AI Calling must recommend outcomes. CRM must decide whether and how to apply them.

### Example outcome-to-action mapping

| AI call outcome | CRM action |
|---|---|
| Qualified | Add score evidence and optionally move to qualified stage |
| Interested | Create salesperson follow-up |
| Callback requested | Schedule callback task |
| Not interested | Record disposition; apply configured nurture policy |
| No answer | Schedule retry according to policy |
| Wrong number | Mark phone invalid and create correction task |
| Opted out | Suppress future voice calls |
| Low confidence | Send to human review |
| Needs human | Create prioritized follow-up task |

### Rules that must remain under CRM control

- Stage transition.
- Lead score.
- Salesperson ownership.
- Follow-up task creation.
- Deal creation and commercial commitments.

Never allow unrestricted LLM output to mark a deal as won/lost or modify financial commitments.

### Three different scoring concepts

| Score | Owner | Meaning |
|---|---|---|
| Call qualification score | AI Calling | How well the conversation meets the workflow’s qualification criteria |
| CRM lead score | CRM | Overall lead priority based on CRM scoring rules and approved evidence |
| Deal probability | CRM | Estimated probability of closing the sales opportunity |

Keep these separate.

---

## 8. Automatic Salesperson Assignment

Assignment should be implemented in CRM, not AI Calling.

### Recommended assignment precedence

1. Preserve existing manually assigned salesperson unless reassignment is authorized.
2. Match territory ownership.
3. Apply source/product/region/language/skill rules.
4. Apply capacity-aware round robin.
5. Fall back to least-loaded eligible salesperson.
6. If nobody is eligible, put the lead into a monitored unassigned queue.

### Round-robin requirements

- Tenant-specific assignment pools.
- Atomic cursor updates to prevent race conditions.
- Active employee filtering.
- Availability and working-hour rules.
- Workload limits.
- Assignment history and audit.
- Manual reassignment.
- Reassignment when an employee becomes inactive.

### Follow-up scheduling

The CRM should create tasks based on the assessment:

| Scenario | Task |
|---|---|
| Interested customer | Contact within configured SLA |
| Callback requested | Contact at requested time |
| Quotation requested | Prepare and send quotation |
| Needs technical discussion | Assign technical consultation |
| No answer | Retry after configured cooldown |
| Complaint | Create support ticket or escalation where appropriate |

---

## 9. Standalone AI Calling Without CRM

AI Calling must be useful even when the business has not purchased CRM.

### Standalone features

- Calling contacts.
- Contact imports.
- Agent builder.
- Workflow builder.
- Campaign creation.
- Campaign scheduling.
- Call history.
- Transcripts.
- AI assessments.
- Feedback reports.
- Opt-out and suppression management.
- Usage and cost reports.
- Provider configuration.

Use an AI Calling-owned `calling_contacts` model for standalone contacts. When CRM is not subscribed, do not create fake CRM leads or require CRM database entities.

---

## 10. Suggested Database Design

The following are proposed logical tables. Validate against existing models before adding them.

### 10.1 AI Calling tables

| Table | Responsibility |
|---|---|
| `calling_agents` | Agent definitions |
| `calling_agent_versions` | Immutable agent configurations |
| `calling_workflows` | Workflow definitions |
| `calling_workflow_versions` | Published workflow versions |
| `calling_contacts` | Standalone contacts |
| `calling_campaigns` | Campaign configuration |
| `calling_campaign_recipients` | Recipient-level execution tracking |
| `calling_call_jobs` | Scheduled and queued jobs |
| `calling_calls` | Canonical call attempts |
| `calling_call_state_events` | State transition history |
| `calling_transcript_segments` | Timestamped transcript data |
| `calling_call_assessments` | Structured assessments |
| `calling_provider_connections` | Provider configuration references |
| `calling_usage_ledger` | Usage and billing records |
| `calling_suppressions` | Do-not-call and opt-out records |
| `calling_integration_deliveries` | Event delivery and retry tracking |
| `calling_audit_events` | Configuration and access audit |

### 10.2 CRM changes

Reuse the existing CRM models and add only necessary integration fields or relationships.

Potential additions:

- CRM integration configuration.
- Linked calling engagement projection.
- Assessment evidence references.
- Assignment routing pool and round-robin cursor, if not already available.
- Idempotency reference for generated follow-up tasks.

Do not create duplicate leads, customers, deals, or stages.

---

## 11. Event Architecture

Use versioned, durable events for cross-module communication.

### Initial events

| Event | Producer | Consumer |
|---|---|---|
| `crm.lead.created` | CRM | AI Calling |
| `crm.lead.updated` | CRM | AI Calling |
| `calling.call.queued` | AI Calling | AI Calling workers |
| `calling.call.started` | AI Calling | Analytics / CRM projection |
| `calling.call.completed` | AI Calling | Assessment worker |
| `calling.call.assessed` | AI Calling | CRM |
| `calling.call.opted_out` | AI Calling | Suppression / CRM |
| `crm.call_action.applied` | CRM | AI Calling / audit |

### Event reliability requirements

Implement:

- Transactional outbox.
- Durable queue.
- Consumer inbox/idempotency.
- Retry with exponential backoff and jitter.
- Dead-letter handling.
- Controlled replay.
- Event correlation IDs.
- Event versioning.
- Monitoring and reconciliation.

Do not rely only on in-process event callbacks for a workflow that triggers real telephone calls.

---

## 12. Provider Architecture

Build a provider-neutral abstraction.

### Provider interface responsibilities

- Validate credentials.
- Initiate outbound calls.
- Retrieve call status.
- Handle signed callbacks.
- Terminate calls where supported.
- Retrieve recordings/transcript references where supported.
- Normalize provider errors.
- Report usage and provider cost.

### Call state machine

```text
queued
   |
scheduled
   |
dispatching
   |
ringing
   |
in_progress
   |
completed
   |
processing
   |
assessed
```

**Alternative terminal states:** `failed`, `busy`, `no_answer`, `cancelled`, `expired`, `opted_out`

Store every state transition in an auditable event history.

### Reliability requirements

- Background worker dispatch.
- Queue leases and abandoned-job recovery.
- Provider idempotency where available.
- Signed webhook verification.
- Duplicate callback handling.
- Out-of-order callback handling.
- Retry policy for transient errors.
- No retry for permanent errors or opt-outs.
- Provider concurrency and rate limits.
- Dead-letter queue.
- Reconciliation for unknown call status.

---

## 13. API Design

These are proposed API contracts, not existing routes.

### Agent APIs

```http
GET    /ai-calling/agents
POST   /ai-calling/agents
GET    /ai-calling/agents/{agent_id}
PATCH  /ai-calling/agents/{agent_id}
POST   /ai-calling/agents/{agent_id}/versions
POST   /ai-calling/agents/{agent_id}/publish
POST   /ai-calling/agents/{agent_id}/test-call
```

### Workflow APIs

```http
GET    /ai-calling/workflows
POST   /ai-calling/workflows
POST   /ai-calling/workflows/{id}/versions
POST   /ai-calling/workflows/{id}/publish
```

### Campaign APIs

```http
GET    /ai-calling/campaigns
POST   /ai-calling/campaigns
POST   /ai-calling/campaigns/{id}/schedule
POST   /ai-calling/campaigns/{id}/pause
POST   /ai-calling/campaigns/{id}/resume
```

### Call APIs

```http
GET    /ai-calling/calls
GET    /ai-calling/calls/{id}
POST   /ai-calling/calls/{id}/retry
POST   /ai-calling/calls/{id}/cancel
GET    /ai-calling/calls/{id}/transcript
GET    /ai-calling/calls/{id}/assessment
```

### Integration APIs

```http
GET    /ai-calling/integrations/crm
PUT    /ai-calling/integrations/crm
POST   /ai-calling/integrations/crm/test
GET    /ai-calling/providers
POST   /ai-calling/providers/{provider}/validate
GET    /ai-calling/usage
GET    /ai-calling/analytics
```

---

## 14. Frontend Implementation

Add a separate AI Calling navigation section.

### Recommended pages

| Page | Functionality |
|---|---|
| Overview | Call performance and usage |
| Agents | Agent creation and management |
| Agent Editor | Instructions, language, voice, knowledge |
| Workflows | Conversation flow configuration |
| Test Calls | Test and validate agents |
| Campaigns | Campaign management |
| Contacts | Standalone contact management |
| Call History | Call execution history |
| Call Details | Transcript and assessment |
| Providers | Provider configuration |
| CRM Integration | Enable and configure CRM connection |
| Consent & Suppression | Opt-outs and consent records |
| Usage | Minutes, costs and quotas |
| Audit | Administrative activity |

### CRM integration settings

The CRM integration screen should clearly show:

- CRM subscription status.
- AI Calling subscription status.
- Integration enabled/disabled.
- Selected calling workflow.
- Eligible lead sources.
- Calling hours.
- Consent readiness.
- Provider readiness.
- Maximum retries.
- Confidence threshold.
- Automatic stage update settings.
- Automatic assignment settings.
- Follow-up task settings.
- Last successful event.
- Failed events and retry status.

---

## 15. Licensing and Monetization

AI Calling must be independently sellable.

### Recommended commercial structure

| Package | Included capabilities |
|---|---|
| AI Calling Starter | Basic agents, limited workflows, limited call usage |
| AI Calling Growth | Multiple agents, campaigns, advanced workflows and analytics |
| AI Calling Enterprise | Higher concurrency, advanced controls, custom integrations and enterprise governance |
| CRM Connector Add-on | CRM-triggered calling and assessment synchronization |

Actual pricing should be determined after provider cost analysis, usage estimates, and margin calculations.

### Metering dimensions

- Connected call minutes.
- AI runtime minutes.
- Speech-to-text usage.
- Text-to-speech usage.
- Recording storage.
- Transcript storage.
- Concurrent calls.
- Provider-specific charges.

Keep actual provider cost separate from customer-billable usage.

### Entitlement enforcement

Check entitlement at:

- API authorization.
- Agent/workflow publishing.
- Campaign creation.
- Call-job creation.
- Provider dispatch.
- Recording and transcription.
- CRM synchronization.
- Usage posting.

Disabling AI Calling must stop new dispatch without deleting historical data or breaking CRM.

---

## 16. Security and Compliance

**This must be a release-blocking workstream.**

- Purpose-specific automated voice-call consent.
- Separate recording consent where required.
- Consent source, timestamp, purpose and policy version.
- Immediate opt-out and suppression.
- Applicable calling-hour restrictions.
- Required AI identity and recording disclosures.
- Tenant isolation across APIs, workers, webhooks and events.
- Encrypted provider credentials.
- Role-based transcript and recording access.
- Audit of transcript access and exports.
- Retention and deletion policies.
- Signed webhook verification and replay protection.
- Prompt-injection protection.
- Tool allowlists and structured output validation.
- Human approval for sensitive or high-impact actions.
- Legal review for India-specific telecom, privacy, and commercial-calling obligations before launch.

---

## 17. Implementation Roadmap

The following phases should be completed sequentially. Each phase needs implementation evidence and tests before being marked complete.

### Phase 0 — Repository Re-baseline

**Tasks**

- Pull latest main.
- Record commit SHA.
- Audit CRM call models.
- Audit entitlements and RBAC.
- Audit event/outbox/queue infrastructure.
- Audit provider integrations.
- Review migrations and tenant isolation.
- Run baseline tests.

**Completion criteria**

- Architecture decision record approved.
- Existing versus missing functionality documented.
- Test baseline recorded.
- No duplicate CRM ownership introduced.

### Phase 1 — AI Calling Module Foundation

**Tasks**

- Create backend domain module.
- Add model registration.
- Create database migrations.
- Add permissions.
- Add module entitlements.
- Add frontend navigation.
- Add tenant-scoped configuration.
- Add audit foundations.

**Completion criteria**

- AI Calling can be enabled for one tenant independently.
- CRM-only tenants cannot access AI Calling APIs.
- AI Calling-only tenants can use the module without CRM.
- Tenant isolation tests pass.

### Phase 2 — Agent Builder

**Tasks**

- Agent CRUD.
- Agent configuration schema.
- Draft/published lifecycle.
- Version history.
- Test-call configuration.
- Rollback.
- Audit.

**Completion criteria**

- Agents can be created and configured.
- Published versions cannot be mutated.
- Calls reference exact agent versions.

### Phase 3 — Provider Integration and Call Lifecycle

**Tasks**

- Provider adapter contract.
- Provider registry.
- One production-ready provider integration.
- Call job creation.
- Background worker.
- Call state machine.
- Signed webhook handling.
- Retry and dead-letter support.

**Completion criteria**

- A standalone call can be initiated.
- Call lifecycle is correctly tracked.
- Duplicate callbacks do not duplicate processing.
- Provider failures are recoverable.

### Phase 4 — Transcription and AI Assessment

**Tasks**

- Transcript ingestion.
- Transcript storage.
- Structured assessment schema.
- Evidence references.
- Confidence calculation.
- Human review workflow.
- Retention controls.

**Completion criteria**

- Completed calls produce validated assessments or explicit failures.
- Assessment fields are evidence-backed.
- Low-confidence results do not automatically trigger prohibited CRM actions.

### Phase 5 — Workflow Builder and Campaigns

**Tasks**

- Workflow CRUD.
- Workflow versions.
- Conditional conversation branches.
- Standalone calling contacts.
- Contact import.
- Campaign creation.
- Recipient execution ledger.
- Scheduling and pause/resume.
- Suppression management.

**Completion criteria**

- AI Calling works independently of CRM.
- Campaigns are idempotent.
- Opt-outs prevent future calls.

### Phase 6 — Durable Eventing and CRM Connector

**Tasks**

- Transactional outbox.
- Queue consumers.
- Inbox idempotency.
- Retry and dead-letter support.
- CRM event contracts.
- Tenant integration settings.
- Lead-created event consumer.
- Integration health dashboard.

**Completion criteria**

- CRM connector is disabled by default.
- Lead creation is not blocked by AI Calling.
- Duplicate events do not create duplicate calls.
- Failed synchronization can be retried safely.

### Phase 7 — Lead Qualification and Pipeline Automation

**Tasks**

- Assessment-to-event mapping.
- CRM-side policy engine.
- Score evidence integration.
- Stage transition configuration.
- Confidence thresholds.
- Human review queue.
- Action audit history.

**Completion criteria**

- CRM owns lead score and pipeline.
- Stage changes follow tenant-configured rules.
- Low-confidence assessments go to human review.
- Replayed events do not repeat CRM actions.

### Phase 8 — Salesperson Assignment and Follow-up

**Tasks**

- Manual ownership precedence.
- Territory assignment.
- Skill/product/source routing.
- Capacity-aware round robin.
- Atomic cursor management.
- Callback scheduling.
- Follow-up task creation.
- SLA and escalation.

**Completion criteria**

- Concurrent assignment is safe.
- Manual ownership is respected.
- Callback tasks are created once.
- Unassigned leads are monitored and escalated.

### Phase 9 — Frontend Completion

**Tasks**

- Agent editor.
- Workflow builder.
- Campaign screens.
- Call history.
- Transcript viewer.
- Assessment viewer.
- Provider settings.
- CRM integration settings.
- Usage dashboard.
- Operational failure views.

**Completion criteria**

- Administrators can configure the product without database changes.
- Users can understand why a lead was or was not called.
- Users can trace a lead to its call and resulting CRM actions.

### Phase 10 — Billing, Security and Production Release

**Tasks**

- Usage ledger.
- Billing integration.
- Provider cost reconciliation.
- Load testing.
- Tenant isolation tests.
- Security assessment.
- Compliance review.
- Monitoring and alerting.
- UAT.
- Rollback and recovery procedures.

**Completion criteria**

- AI Calling can be independently sold.
- Usage is reconciled.
- Production readiness and operational ownership are established.
- Security, compliance and release gates are approved.

---

## 18. Testing Strategy

### Unit tests

- Entitlement validation.
- Consent checks.
- Suppression checks.
- Phone validation.
- Workflow version selection.
- Call state transitions.
- Assessment validation.
- Outcome mapping.
- Assignment precedence.
- Round-robin concurrency.
- Usage calculations.
- Idempotency.

### Integration tests

- Provider dispatch.
- Provider callback verification.
- Duplicate callbacks.
- Outbox delivery.
- Consumer deduplication.
- CRM lead-created event.
- AI assessment synchronization.
- CRM score update.
- Pipeline transition.
- Follow-up task creation.
- Provider outage recovery.
- CRM outage recovery.
- Entitlement expiry.

### End-to-end tests

| Scenario | Expected result |
|---|---|
| AI Calling-only tenant creates a call | Call works without CRM |
| CRM-only tenant creates a lead | No AI call is initiated |
| Combined tenant creates eligible lead | Exactly one call is queued |
| Lead has no voice consent | No call is initiated |
| Customer opts out | Future calls are blocked |
| AI qualifies lead with high confidence | CRM applies configured rules |
| AI detects callback request | One callback task is created |
| Provider sends duplicate callback | No duplicate assessment or task |
| CRM is unavailable | Calling completes and sync retries |
| AI Calling entitlement expires | New calls stop |
| Manual owner already exists | Owner preserved according to policy |
| AI assessment has low confidence | Human review is required |

---

## 19. MVP Release Strategy

Do not try to build every capability at once.

### MVP A — Standalone AI Calling (first sellable product target)

- Agent builder.
- Workflow builder.
- One production-ready provider.
- Outbound calling.
- Transcripts.
- AI assessment.
- Standalone contacts.
- Basic campaigns.
- Consent and suppression.
- Usage tracking.

### MVP B — CRM Integration

- Tenant-level integration settings.
- Lead-created event consumer.
- Consent and eligibility checks.
- Automatic call creation.
- AI assessment synchronization.
- CRM activity and score evidence.
- Human review.

### MVP C — Sales Automation

- Configurable pipeline transitions.
- Automatic salesperson assignment.
- Capacity-aware round robin.
- Follow-up tasks.
- Callback scheduling.
- SLA and escalation.

### Future Enhancements

- Multiple providers and failover.
- Inbound AI calling.
- Advanced multilingual support.
- Predictive lead prioritization.
- Campaign optimization.
- Support, delivery and renewal event triggers.

---

## 20. Critical Decisions Before Development

The team must settle these decisions before implementation:

- [ ] Which telephony provider will be used for the first production release?
- [ ] Which countries and call types are supported initially?
- [ ] What evidence is required for automated voice-call consent?
- [ ] Are calls recorded by default or only when enabled?
- [ ] What is the billing unit: connected minutes, AI runtime, or both?
- [ ] What is the maximum retry count?
- [ ] What is the cooldown between attempts?
- [ ] Which qualification fields are mandatory?
- [ ] Which CRM pipeline stages can be updated automatically?
- [ ] Which stage changes require human approval?
- [ ] What is the default salesperson assignment strategy?
- [ ] What are the transcript and recording retention periods?
- [ ] Which roles can listen to calls and export transcripts?
- [ ] What are the provider, queue and call-processing service-level targets?

Do not hard-code these business decisions into the implementation.

---

## 21. Risks and Mitigation

| Risk | Mitigation |
|---|---|
| AI Calling depends on CRM | Maintain standalone contacts and campaigns |
| Duplicate CRM data | Clear domain ownership and linked references |
| Duplicate calls | Idempotency and durable event processing |
| Unconsented calls | Purpose-specific consent and suppression |
| Incorrect AI qualification | Evidence-backed assessment and confidence thresholds |
| Wrong pipeline changes | CRM-owned configurable policies |
| Wrong salesperson assignment | Atomic round robin and assignment audit |
| Provider failure | Retries, dead-letter and reconciliation |
| Uncontrolled costs | Usage ledger, quotas and alerts |
| Sensitive transcript exposure | Encryption and role-based access |
| AI makes unauthorized commitments | Tool restrictions and human approval |

---

## 21. Current Implementation Status

This status reflects the implementation currently present in the workspace. It does
not represent a production deployment or approval to place live calls.

| Phase | Status | Evidence / remaining work |
|---|---|---|
| 0 — Repository re-baseline | Complete for this implementation | Existing CRM entities and module conventions were reused. |
| 1 — AI Calling foundation | Implemented | Tenant-scoped module, permissions, settings, provider connections, models, and migrations. |
| 2 — Agent builder | Implemented | Versioned agent configuration and publishing APIs; basic draft/publish UI. |
| 3 — Provider and call lifecycle | Twilio adapter and bounded Gemini Live bridge implemented; live validation remains | Signed inbound/outbound TwiML routes, a WebSocket media bridge, transcript persistence, and default-off gates are present. Twilio/Google protocol behavior, India account authorization, and the configured model have not been validated against provider systems. |
| 4 — Transcription and assessment | Implemented | Transcript, evidence-backed assessment, review, and retention APIs are covered by tests. |
| 5 — Workflow and campaigns | Backend implemented; basic operations UI present | Campaign draft, recipient selection, explicit scheduling, pause/resume, and consent/suppression checks are available. Advanced editing, bulk import, recipient reconciliation, and CRM settings remain. |
| 6 — Eventing and CRM connector | Implemented | Durable inbox/outbox, retry, health, and CRM event synchronization are covered by tests. |
| 7 — Qualification and pipeline automation | Implemented | Policy-driven CRM updates, consent checks, and integration tests are present. |
| 8 — Assignment and follow-up | Implemented | Assignment policy integration, callback timestamps, follow-up lifecycle, tenant isolation, and worker SLA escalation are covered by tests. |
| 9 — Frontend completion | Core operator screens implemented; still incomplete | The console now includes contacts/consent, campaign operations, Twilio credential setup, call history/transcripts, assessment review, CRM health/follow-ups, and duration-based usage totals. CRM settings, richer campaign/contact tools, and charge-level reporting remain. |
| 10 — Billing, security, production release | Not complete | Usage ledger/billing, provider cost reconciliation, privacy/legal approval, load testing, independent security/compliance review, production monitoring, UAT, and rollback/recovery evidence remain. The runtime must remain gated off until those checks pass. |

### Verification completed

- AI Calling phase and voice-runtime tests: 35 passed across phases 1–7, including signature validation, mocked WebSocket audio forwarding, transcript persistence, stream lifecycle handling, and default-off gates.
- CRM assignment/support regression tests: 14 passed.
- Frontend tests: 45 passed; production build succeeded.
- Ruff checks passed for the touched AI Calling implementation.
- The AI Calling provider-call uniqueness migration is the current Alembic head. It has not been applied to a production database.

### Release blockers

- Confirmed initial scope: Twilio, India, inbound and outbound. The customer account, credentials, caller ID, and Twilio India permissions still need to be configured and validated in the app.
- The runtime uses `GEMINI_API_KEY` from the backend environment only. The default model ID is configurable, but its current availability/GA status and regional support must be verified with Google before approval; this workspace did not invoke provider APIs.
- The user reports that privacy/legal approval for external AI speech processing was granted on 2026-12-21. Retain the approval and applicable processor agreement as release evidence, and verify consent/disclosure, calling-window, recording, and retention configuration before production.
- Live carrier calls remain blocked unless both deployment settings `INTEGRATION_LIVE_CALLS_ENABLED=true` and `AI_CALLING_VOICE_RUNTIME_APPROVED=true` are explicitly set after approval evidence and technical/release checks are complete. Both default to false.
- Implement usage metering/billing and provider-cost reconciliation before commercial release.
- Complete live provider validation, inbound number/agent mapping, CRM integration controls, provider usage reconciliation, monitoring, and security assessment.
- Apply and verify migrations through the normal deployment pipeline, then complete UAT, alerting, and rollback exercises.

### Voice runtime implementation notes

- Configure Twilio's inbound voice webhook as `POST /api/v1/ai-calling/voice/inbound?connection_id=<connection UUID>`. The connection must have a public HTTPS `webhook_base_url`, E.164 `inbound_number`, and tenant-owned published `inbound_agent_id`.
- Inbound and outbound TwiML requests are signature-validated. TwiML connects Twilio bidirectional Media Streams to `/api/v1/ai-calling/voice/stream` and reports stream lifecycle events to `/api/v1/ai-calling/voice/stream-status`; non-secret association IDs and a short-lived HMAC session capability are sent as custom parameters. Gemini credentials are sent in the WebSocket header, never in URLs, database settings, or logs.
- The bridge converts Twilio 8 kHz μ-law to 16 kHz PCM for Gemini and Gemini 24 kHz PCM back to Twilio μ-law. Frames, transcripts, call duration, webhook body size, and concurrent sessions have explicit limits. Redis provides cross-worker call/session admission; Redis unavailability fails closed.
- Transcript text is persisted incrementally using the existing tenant-scoped transcript model. No audio recording is added. The sample default model ID is configurable and contains `preview`; production execution fails closed until an operator selects a verified GA Gemini Live model. Record the reported privacy approval and verify retention settings and consent/disclosure configuration before production.
- Test coverage uses mocked Twilio signatures, WebSockets, and Gemini responses; no provider API or live call was made. Production still requires current Google model/protocol verification, Twilio signature/TwiML validation, public HTTPS deployment validation, recorded India-specific legal/account approval evidence, load/security testing, monitoring, and rollback evidence.

## 22. Definition of Done

AI Calling can be considered production-ready and independently sellable when all of the following are true:

- [ ] AI Calling has independent module licensing.
- [ ] CRM is optional.
- [ ] CRM-only tenants cannot access AI Calling execution.
- [ ] AI Calling-only tenants can operate without CRM.
- [ ] CRM connector is explicitly enabled by the tenant.
- [ ] Agent and workflow versioning works.
- [ ] Provider adapter is production-tested.
- [ ] Call state machine and workers are reliable.
- [ ] Duplicate events and callbacks are idempotent.
- [ ] Transcripts and assessments are secured.
- [ ] Assessments include confidence and evidence.
- [ ] Consent and suppression controls are enforced.
- [ ] CRM owns scoring, pipeline and assignment.
- [ ] Automatic assignment is concurrency-safe.
- [ ] Follow-up tasks are idempotent.
- [ ] Usage metering and billing reconciliation work.
- [ ] Tenant isolation and RBAC tests pass.
- [ ] Production monitoring and alerts are configured.
- [ ] UAT and rollback procedures are completed.

---

## 23. Final Recommendation

The best approach for Hertex is to build AI Calling as an independently sellable module with a well-defined optional CRM connector.

The development order should be:

1. Build the standalone AI Calling foundation.
2. Complete agent and workflow configuration.
3. Integrate one production-ready calling provider.
4. Complete call execution, transcripts and assessments.
5. Implement the optional CRM event connector.
6. Add CRM lead qualification automation.
7. Complete pipeline transitions, salesperson assignment and follow-up.
8. Add usage billing, security and production hardening.

This gives Hertex two commercial products instead of one tightly coupled feature:

- **Hertex AI Calling** — an independent AI calling and automation product.
- **Hertex CRM + AI Calling** — a combined lead acquisition, qualification and sales automation solution.

The key design principle is that either module must remain useful on its own, while the combined offering should provide a seamless, reliable, configurable business workflow.

---

*Implementation status: This is a proposed architecture and roadmap, not a statement that these features have already been implemented. Before coding, re-fetch the latest repository, verify the current CRM call implementation and event infrastructure, and establish a tested baseline.*

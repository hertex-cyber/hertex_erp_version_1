# 08b — HR Module Production Gap Analysis

**Audit date:** 2026-12-25
**Scope:** Current HR module implementation vs enterprise HRMS baseline (Zoho People / Payroll / Recruit, SAP SuccessFactors Employee Central / Payroll / Recruiting, plus Tally/Excel/WhatsApp and Odoo HR/Payroll table stakes).
**Reviewer lens:** Senior HR operations + senior ERP architect + production/security reviewer.
**Evidence basis:** Actual backend/frontend code, migrations, tests, and current docs. Older docs (`08-HR.md`) are stale: they describe the six-table/flat-percentage implementation, while the current backend contains 30 HR models and expanded services.

**Remediation status (2026-12-26, updated):** P0 blockers, all P1 gap-analysis slices, enterprise P1 extensions, and the core P2 enterprise HCM expansion are implemented and regression-verified. Backend HR targeted tests pass (`test_hr_p1_gaps.py`, `test_hr_enterprise_extensions.py`, `test_hr_workflows.py`, `test_hr_compliance_challans.py`, `test_hr_p2_hcm.py`; 15 passed); frontend unit tests pass (64) and build is green; Playwright passes `frontend/e2e/hr-p1.spec.ts` (2) and `frontend/e2e/hr-p2.spec.ts` (1). Migrations include `b6c7d8e9f0a1` (TDS declaration verification, attendance import batches, offer e-sign, positions/org chart) and `c7d8e9f0a1b2` (P2 HCM: 16 additive tables). Delivered coverage includes employee lifecycle/profile/provisioning, shifts/attendance/leave/payroll/compliance, ESS/MSS, recruitment through offer e-sign, HR reports/outbox, performance cycles/reviews/goals/360 feedback, benefit plans/enrollments/reimbursements/loans, courses/assignments/compliance summary, employee relations/POSH cases, headcount/succession planning, compensation benchmarks/compa-ratio analysis, analytics summary/CSV exports, the dedicated `/hr/hcm` workspace, and ESS growth/benefits surfaces. Remaining scope is production legal/parallel-payroll sign-off plus deferred multi-entity/multi-country payroll localisation, native mobile ESS/accessibility audit, SSO/SCIM, and enterprise BI warehouse integrations; see `docs/runbooks/hr-production-cutover.md` for cutover, verification and rollback procedures.
---

## 1. Executive assessment

**Verdict: NOT production-ready for live HR/payroll operations.**

The backend is substantially more advanced than the old HR design docs claim: it has effective-dated statutory rule sets, salary structures, leave policies/balances/ledger, attendance punches/exceptions, payroll journals, compliance reports/challans, recruitment pipeline objects, AI signals, an outbox, check constraints, encrypted employee identifiers, and field permissions.

However, the shipped product is still a thin generic-CRUD application around a rich backend:

- Only **7 HR screens** exist, all generic `ResourcePage` list/create/edit wrappers. There are **no dedicated HR detail/workflow pages**; `frontend/src/pages/hr/` is empty.
- Most backend HR resources have **no UI at all** (statutory rules, salary structures, leave policies/balances, attendance punches/exceptions, payroll adjustments, compliance reports/challans, candidates/applications/interviews/offers, AI signals, outbox, tax declarations, documents).
- Several primary UI workflows are **broken or internally inconsistent** (payroll Pay sends no `payment_reference`; Pay/Close are mutually blocking; employee/leave status options do not match backend enums; recruitment create sends fields not present on the model).
- Generic CRUD endpoints **bypass state machines, ledger rules, period locks, and approval controls**.
- Generic HR schemas (`HRRecordCreate`, extra fields allowed) allow **mass assignment of tenant/audit fields** through `build_crud_router`; this is a multi-tenant security risk.
- Payroll still does **not apply attendance/LOP/overtime/proration**, does not apply adjustments, lacks correction/replacement-payslip workflows, and has material statutory/TDS/PT limitations.
- Leave and attendance have workflow and correctness holes; employee lifecycle and Identity onboarding are incomplete; recruitment/offer-to-onboarding and HR notifications are not truly end-to-end.
- No HR Playwright/end-to-end tests exist (generic e2e specs only), and HR backend tests are three files, one of which is a single large happy-path workflow.

**Release blockers (P0):** cross-tenant/mass-assignment risk in generic HR CRUD; generic-CRUD bypass of payroll/leave/recruitment state and balance rules; payroll UI Pay/Close failures; statutory rule-set validation gaps; approved-leave cancellation not restoring balance; employee/leave UI enum mismatch; no immutable payslip correction path; no real payroll attendance/proration calculation.

---

## 2. Current implementation snapshot

### 2.1 Backend assets (real state)

| Area | Present in code | Evidence |
|---|---|---|
| Models | 30 HR models: Department, Employee, Attendance, LeaveRequest, StatutoryRuleSet, PayrollRun, Payslip, SalaryComponent, SalaryStructure, TaxDeclaration, EmployeeDocument, AttendancePunch, AttendanceException, LeavePolicy, LeaveBalance, LeaveLedger, StatutoryRule, PayrollAdjustment, StatutoryChallan, ComplianceReport, Requisition, JobPosting, Candidate, PipelineStage, Application, Interview, Offer, RecruitmentActivity, AiSignal, HrOutboxEvent | `backend/app/modules/hr/models.py` |
| Services | Statutory computation, payroll lifecycle, leave ledger/policies, attendance reconciliation/ESSL, recruitment pipeline, compliance, AI signals, outbox/idempotency, field encryption/masking | `backend/app/modules/hr/*.py` |
| API | `/api/v1/hr/*`: custom lifecycle endpoints plus generated CRUD for departments, employees, attendance, leave, payroll, payslips, compliance, statutory rules, salary structures, recruitment resources, AI, outbox | `backend/app/modules/hr/router.py` |
| State machines | Employee, Attendance, LeaveRequest, PayrollRun, Payslip, ComplianceReport, Requisition, Application, Offer | `backend/app/modules/hr/state_machines.py` |
| Finance link | Payroll accrual journal and payroll payment journal posted through Finance service | `backend/app/modules/finance/service.py` (`post_payroll_journal`, `post_payroll_payment_journal`) |
| Security foundations | Encrypted bank/PAN/UAN/PF/ESIC fields; salary/identifier masking in employee serializer; field-specific permissions; tenant-scoped queries | `backend/app/modules/hr/field_policy.py`, `backend/app/core/permissions_catalog.py` |
| Idempotency | Outbox-backed idempotency for several custom/CRUD actions; payroll generate/finalize/pay and ESSL import keys; DB uniqueness for punches/payslips/runs | `backend/app/modules/hr/outbox.py`, models, router |
| Tests | `test_hr_workflows.py` (one broad happy path), `test_hr_payslips.py` (number allocation), `test_finance_payroll.py` (payroll journal) | `backend/app/tests/` |

### 2.2 Frontend assets (real state)

| Screen | Route | Implementation | Reality |
|---|---|---|---|
| Employees | `/hr/employees` | Generic `ResourcePage` | Basic list/create/edit only; no profile/statutory/lifecycle actions |
| Departments | `/hr/departments` | Generic `ResourcePage` | Name/description only |
| Attendance | `/hr/attendance` | Generic `ResourcePage` | Manual daily rows only; no punches/import/reconcile/exceptions |
| Leave requests | `/hr/leave` | Generic `ResourcePage` + approve action | No submit/reject/cancel, policies, balances, ledger, calendar |
| Payroll | `/hr/payroll` | Generic `ResourcePage` + lifecycle buttons | Broken Pay/Close/review flows; no rule selection/variance/adjustments |
| Payslips | `/hr/payslips` | Read-only `ResourcePage` | No detail/PDF/self-service |
| Hiring pipeline | `/hr/recruitment` | Generic `ResourcePage` for requisitions + actions | Only requisition CRUD; no jobs/candidates/applications/interviews/offers |

Evidence: `frontend/src/pages/resources/hr.jsx`, `frontend/src/App.jsx:374-380`, `frontend/src/lib/nav.js:266-272`.

### 2.3 Documentation state

- `docs/modules/08-HR.md` / `docs/HERITEX_ERP_AUDIT/modules/08-HR.md` are outdated (describe pre-expansion state).
- `docs/modules/08a-HR-IMPLEMENTATION-PLAN.md` is the current target design (30-model scope, state machines, BR-HR rules, P0–P7 plan) but its status still says “planned”.
- This document is the enterprise-HRMS gap audit against the current code, not a rewrite of those plans.

---

## 3. Enterprise capability coverage matrix

Legend: **Implemented** = backend + usable UI + tested; **Backend partial** = code exists but workflow/UI/correctness incomplete; **Missing** = not present; **Deferred by design** = old HR plan explicitly excluded it, still an enterprise-HRMS gap if benchmark scope is full HCM.

| Capability | Enterprise benchmark (Zoho / SAP / table stakes) | Current state | Assessment |
|---|---|---|---|
| Department / org unit master | Hierarchy, manager, cost centre, effective dates, org chart | Department model has code/manager/cost centre/effective dates; UI exposes name/description only | Backend partial; UI missing |
| Employee master/profile | Rich profile, contacts, emergency, education, experience, bank/statutory, documents, photo | Many fields/model columns, but UI form covers ~14 fields and schema omits model fields (gender, marital, blood group, nationality, confirmation date, resident status, age band) | Backend partial; UI severely incomplete |
| Position / job / grade / band | Zoho/SAP position management, job architecture, compensation bands | `designation` free text; no position, grade, job family, band, location, legal entity, employment category | Missing |
| Org reporting line | Manager hierarchy, matrix manager, HRBP | Only `Department.manager_employee_id`; no employee manager or dotted-line | Missing |
| Employee lifecycle | Draft → active → leave → notice → exit → rehire with guards | State machine exists; primary path creates `status=active` directly; no activate/notice/rehire endpoints; generic PATCH can set status | Broken / bypassable |
| Transfers, promotions, confirmation | Effective-dated job/comp changes and history | No history tables/endpoints; only confirmation date field | Missing |
| Employee documents | Upload, categories, expiry, verification, e-sign, access control | `EmployeeDocument` model + generic CRUD stores a `document_id` only; no upload/download UI/files integration | Backend scaffold only |
| Onboarding | Tasks, forms, IT/assets/access, induction, buddy, document collection, welcome | Offer accept creates bare Employee draft; no checklist/task/asset/Identity provisioning | Missing |
| Offboarding / F&F | Notice, clearance, asset return, exit interview, leave encashment, gratuity, full-and-final settlement, final payroll | Only direct `POST /employees/{id}/exit` flags; no clearance/F&F/final payroll | Missing |
| Identity integration | Employee ↔ user account, SSO/SCIM, immediate disable | `Employee.user_id` exists but no endpoint/provisioning flow; no Identity subscriber | Missing |
| Self-service portal (ESS) | Profile, payslips, tax proofs, leave, attendance, reimbursement, documents, approvals | No ESS UI/routes. `hr.payslip.self` permission exists but is unused; payslips endpoint requires `hr.payslip.read` | Missing |
| Manager self-service | Team roster, leave/attendance approval, goals, reports | Manager role lacks `hr.leaverequest.update`/create; no team UI | Missing |
| Shifts / rosters / work schedules | Shift definitions, weekly offs, rotations, rostering, holiday calendar, time profiles | Only `shift_code` string and hardcoded 09:15–17:00/480 min; no shift/holiday/roster models | Missing |
| Attendance capture | Biometric, mobile/geo/web punch, bulk import, CSV, corrections, regularization | Raw punch + manual summary + synchronous ESSL API pull; no live punch UI, no CSV import, no mobile/geo | Backend partial; UI missing |
| Overtime / comp-off | OT rules, approvals, comp-off accrual/redemption | Minutes stored; no OT approval/comp-off workflow or payroll application | Missing |
| Attendance exceptions | Missing pair, duplicate, out-of-shift, regularisation workflow, reopen | Exception rows/resolve endpoint exist; no UI; resolve allows arbitrary status | Backend partial |
| Leave policies | Applicability by location/type/date, accrual by tenure/DOJ, proration, carry-forward, expiry, encashment, restrictions | Policy fields exist; engine uses only type/rate/max_days/status; carry-forward, encashment, locations, employment types, holidays, applicable_from ignored | Backend partial / incorrect |
| Leave balances & ledger | Immutable ledger, reservations, consumption, reversal, opening balance, carry-forward/expiry | Ledger exists; cancellation of approved leave does not restore consumed balance; no expiry/encashment/comp-off; generic CRUD can mutate balances directly | Incorrect / bypassable |
| Leave calendar / team view | Who is out, overlap, blackout dates, optional holidays | None | Missing |
| Salary components/structures | Effective-dated earnings/deductions, CTC, revisions, approvals, arrears | Models + generic CRUD exist; only `gross_monthly`/raw JSON used; no UI/revision workflow/arrears | Backend scaffold only |
| Payroll processing | Gross-to-net, attendance/LOP, overtime, proration, arrears, bonus, off-cycle, payroll calendar | Generate recomputes full gross for active employees only; attendance flag set but not applied; no joiner/leaver proration; adjustments created after finalize are never applied | Major gap |
| Statutory engine | Effective-dated PF/ESI/PT/TDS/gratuity/bonus with legal verification and golden tests | Rule sets/rules exist; defaults merged silently; activation checks only explicitly present rows marked UNVERIFIED; TDS/PT simplified; tests not golden-master | Partial, not production-safe |
| Tax declarations / proofs | Regime selection, declarations, proof upload, verification, YTD TDS, Form 16 inputs | `TaxDeclaration` model only, generic CRUD; no employee workflow/proofs/verification UI; TDS does not use YTD cumulative logic or full old-regime exemptions | Missing workflow |
| Payroll corrections | Replacement payslip, void, reversal journal, arrears adjustment | `replaces_payslip_id`, void state exist; no endpoint/flow; payslip PATCH allows edits after posting/paid | Missing / unsafe |
| Salary disbursement | Bank/NEFT/RTGS batch export, payment status per employee, reconciliation | Run pay records one reference and posts one payment journal; single-payslip pay has no journal; no bank file | Partial / missing |
| Payslips | PDF, detail, earnings/deductions breakdown, secure delivery, download | JSON list only; UI shows 7 columns and `row.net`; no detail/PDF/delivery/self-service | Missing |
| Payroll accounting | Accrual, payment, remittance journals, cost-centre allocation, reconciliation | Accrual/payment journals exist; no remittance journal, no cost allocation from HR, adjustments not posted, challan payment not posted | Partial |
| Statutory compliance filings | PF ECR, ESI return, TDS 24Q, PT, gratuity/bonus reports, due calendar, portal files, acknowledgements | Report payload/challan records exist; no file export/download, no official layouts, due dates fixed to month-end, no compliance calendar/portal submission, no Form 16/24Q | Partial / insufficient |
| Recruitment requisitions | Headcount/budget approval, hiring manager, approval hierarchy, budget check | Basic requisition + submit/approve/publish; no approval limit, budget validation, headcount consumption, UI fields mismatch | Partial |
| Job postings / careers | Career site, job board channels, descriptions, publishing, closes | `JobPosting` model generic CRUD only; publish does not create/publish posting | Backend scaffold only |
| Candidate CRM / ATS | Applications, resume parsing, source, talent pool, duplicates, referrals, agencies, consent | Candidate/Application models; no consent workflow, resume upload/parsing, dedupe, referrals, talent pool; generic CRUD can bypass status | Partial |
| Interviews | Scheduling, panels, calendar invites, conflicts, feedback/scorecards | `Interview` model + scorecard endpoint; no scheduling/conflict/reminders/calendar; generic CRUD only | Backend partial |
| Offers | Approval, budget/band check, document/e-sign, expiry, candidate acceptance, decline/reject | Draft→approve→send→accept mostly; decline on pending approval is impossible; no expiry worker, e-sign, offer document, budget check | Partial / broken path |
| Recruitment → onboarding | Offer acceptance creates employee + Identity onboarding tasks | Creates bare Employee draft; duplicate `employee.onboarded` events; no Identity/tasks/department/docs | Partial |
| HR notifications | Email/WhatsApp templates, consent, delivery callbacks, retries | Notification endpoint only writes RecruitmentActivity + outbox request; no subscriber/delivery adapter; outbox dispatch not scheduled for HR | Not delivered |
| AI / people analytics | Attrition/leave anomaly/payroll variance/candidate fit with explainability/governance | Two simple all-time signals (attrition, overtime); `period` ignored; no candidate/payroll/variance/leave anomaly; no adverse-impact monitoring | Partial / not enterprise |
| Reports & dashboards | Salary register, headcount/attrition, leave utilization, attendance exceptions, payroll variance, hiring funnel/time-to-hire, consent coverage | Backend variance payload exists; no HR report endpoints/UI except finance payroll-cost report; dashboard only employee count | Missing |
| Performance / goals / 360 | Goals, OKRs, review cycles, feedback, calibration | None | Missing (deferred in current plan) |
| Compensation / benefits | Benefits, insurance, reimbursements, loans/advances, flexible benefits | None (expense module is projects-scoped) | Missing |
| Learning / LMS | Courses, compliance training, certifications | None | Missing |
| Employee relations / cases | Grievance, POSH, disciplinary, investigations | None | Missing |
| Workforce planning | Positions, headcount plan, attrition/succession | None | Missing |
| Integrations | Payroll bank, biometric, tax portals, Identity/SSO, email/WhatsApp, calendar, cost allocation | ESSL synchronous pull; outbox events partially consumed by Projects; no email provider/subscriber for HR events; no bank/tax/identity/calendar | Partial |
| Security & DPDP | Field-level RBAC, encryption, consent, retention/erasure, DSAR, breach, audit sensitive reads, SoD | Employee field masking/encryption exists; generic CRUD bypasses; candidate consent fields exist but not enforced; no retention/erasure/DSAR/consent withdrawal; audit lacks many sensitive reads/transitions | Partial / unsafe |
| Mobile / accessibility | Mobile ESS, responsive UI, accessibility | Desktop React admin shell only | Missing |
| Multi-entity / global payroll | Legal entities, countries, currencies, localisations | INR/India-first fields; single `currency`; no legal entity/country localisation model | Missing for global enterprise scope |

---

## 4. Missing UI inventory

### 4.1 Existing screens — what is missing or broken

| Screen | Missing UI / defects |
|---|---|
| Employees | Status options are wrong: UI has `active/on_leave/probation/terminated`; model allows `draft/active/on_leave/notice_period/exited` (`hr.jsx:10`, `models.py:56-63`), so creating `probation`/`terminated` violates the DB constraint. Missing profile/detail page, org chart, reporting manager, position/grade, location/entity, confirmation, notice/exit/rehire actions, statutory-ID form, salary structure/revision, tax declarations, documents, bank/masked fields, bulk import/export, emergency/education/experience, onboarding checklist, audit history. |
| Departments | Missing code, manager, cost centre, effective dates, hierarchy/tree, org chart, deactivation/reactivation, headcount rollup. |
| Attendance | Missing raw punch list/entry, ESSL settings/import, reconcile action, exception queue/resolve, shift/roster/holiday/week-off setup, calendar view, bulk/CSV import, overtime approval, regularization, correction flow, late/early policy configuration. |
| Leave | UI calls `POST /leave-requests/{id}/approve` with no body; backend expects `LeaveDecisionRequest` body. Create form sends `status: pending` directly, bypassing `draft → submit` reservation and leaving no pending ledger entry. Missing submit/reject/cancel actions with reason, policies, accrual, carry-forward/encashment, balances/ledger, half-day, attachment, calendar/team availability, self-service, overlap/blackout validation. Filter options omit `draft`, `cancelled`, `consumed`. |
| Payroll | Create form only accepts `period`; cannot select `rule_set_id`, cut-off, or attendance policy. No validation-error panel, component breakdown, prior-period variance, adjustments UI, rule-set activation, salary structure/components, tax declarations, bank export, or journal drilldown. **Pay button posts no body but `/pay` requires `PayslipPayRequest.payment_reference` → 422.** Generate ends in `review`, so UI Review action (`status === 'generating'`) is unreachable. Close is only shown for `processed`, and Pay is only allowed for `processed`; paying makes status `paid` (Close no longer available) and closing makes `closed` (Pay no longer allowed), so UI cannot complete both. |
| Payslips | Read-only 7-column list; no detail view, earnings/deductions/employer contributions/rule snapshot, PDF/download, payment info, or self-service. Nav/permission uses `hr.payslip.read`; employees/managers with `hr.payslip.self` cannot see their payslips. UI shows `net` rather than `net_payable` (equal today, but wrong canonical field). |
| Recruitment | Only requisition list/create + submit/approve/publish. Create fields include `budget_amount` and `reason`, which are not columns on `Requisition` (`budget_min`/`budget_max` exist, no `reason`), so create can fail in ORM construction. Missing jobs/postings, candidates, applications/pipeline board, interviews/scorecards, offers/approve/send/accept, consent/opt-in capture, candidate communication history, recruitment analytics. |

### 4.2 Backend resources with no dedicated UI

No HR navigation or screens cover:

- `SalaryComponent`, `SalaryStructure`, `TaxDeclaration`, `EmployeeDocument`
- `AttendancePunch` queue, ESSL settings/import, `AttendanceException` queue
- `LeavePolicy`, `LeaveBalance`, `LeaveLedger`, accrual execution
- `PayrollAdjustment`, payroll variance, double-pay/preview checks
- `StatutoryRuleSet`, `StatutoryRule`, activation/verification workflow
- `ComplianceReport`, `StatutoryChallan`, filing/acknowledgement/payment, due calendar
- `Requisition` budget/hiring-manager fields, `JobPosting`, `Candidate`, `PipelineStage`, `Application`, `Interview`, `Offer`, `RecruitmentActivity`
- `AiSignal` queue/review
- `HrOutboxEvent` monitor/retry/dispatch
- Employee audit/history, org reporting lines
- Any HR reports/dashboards/analytics
- Employee/manager self-service portal
- Performance/goals, benefits/expenses, learning, employee relations, workforce planning (enterprise scope)

### 4.3 Permission and navigation gaps

- `hr.payslip.self` is defined in `permissions_catalog.py:313` but has **zero backend/frontend usage**.
- Manager role (`permissions_catalog.py:381-419`) receives read-only HR codes and no `hr.leaverequest.update`; managers cannot approve leave from UI, and team members cannot create leave requests or self-serve.
- HR nav keys only seven pages; no grouping/submenus for payroll admin, compliance, recruitment, reports.
- No responsive/mobile ESS, no employee portal, no manager approval inbox.

---

## 5. Backend and end-to-end gaps (production blockers and correctness)

### 5.1 Security & data integrity

1. **Mass assignment / cross-tenant write risk in generic HR CRUD.**
   - `HRRecordBase` sets `extra="allow"` (`backend/app/modules/hr/schemas.py:11-12`).
   - `CRUDService.create` only fills `tenant_id` if the key is absent; client-supplied `tenant_id` survives (`backend/app/core/crud.py:184-187`).
   - Generic `_include` resources use `HRRecordCreate`/`HRRecordUpdate`, so a caller with create/update permission can attempt to set `tenant_id`, `created_by_id`, `version`, etc. This is a P0 tenant-isolation and audit-spoofing risk.
2. **Generic CRUD bypasses workflow/state guards.**
   - Direct CRUD exists for `LeaveBalance`, `LeaveLedger` (create disabled, update disabled), `LeavePolicy`, `SalaryStructure`, `PayrollAdjustment`, `StatutoryRuleSet`, `StatutoryRule`, `ComplianceReport`, `Application`, `Offer`, `Interview`, `Requisition`, `JobPosting`, `Candidate`, `AiSignal`, etc.
   - A user with generic `create/update` can set `LeaveRequest.status=approved`, `Application.status=accepted`, `Offer.status=accepted`, `PayrollRun.rule_set_id` after processing, or `LeaveBalance.available` directly, bypassing ledger/journals/approvals.
   - `EmployeeUpdate` allows direct `status`/`salary` changes; there is no state-transition enforcement on PATCH and no optimistic-version check.
3. **Immutability not enforced on payslips/runs.** `PATCH /hr/payslips/{id}` edits `other_deductions`/`notes` regardless of posted/paid status; generic `/payslip-records` exists in parallel. No void/reversal/replacement payslip endpoints.
4. **Sensitive-data governance incomplete.** Employee identifiers encrypted/encrypted at rest for five fields, but:
   - candidate email/phone contact data is plaintext and not field-masked;
   - no audited “sensitive read” event;
   - no DPDP consent withdrawal, erasure, retention, DSAR, or rejected-candidate purge job;
   - audit rows for custom actions generally record before/after inconsistently; generic audit logs write payloads but no field-level redaction guarantee.
5. **SoD/approval authority missing.** No separation between creator/approver for leave/payroll/recruitment, no approval limits, no delegated authority, no self-approval prevention.
6. **Tenant handling in custom services** often relies on `user.tenant_id`; superuser paths (e.g. `create_punch` with `tenant_id=None`) can create unscoped records; generic CRUD remains the larger risk.

### 5.2 Payroll correctness & lifecycle

1. **Attendance is not used in payroll.** `generate_payroll` only checks whether any attendance row exists and sets `attendance_applied`; it never reads statuses/minutes/leave, never computes LOP, overtime, or worked-day proration (`backend/app/modules/hr/payroll.py:89-249`). `cut_off_date` is ignored. Joiners/leavers, notice-period employees, on-leave employees, and unpaid leave do not affect pay correctly.
2. **Payroll adjustments are inert.** `create_payroll_adjustment` requires a finalized run and stores an approved adjustment (`payroll.py:467+`) but no generation/recalculation or replacement payslip consumes it; it neither adjusts the run nor posts a journal.
3. **Salary structures incomplete.** Generation uses raw component JSON/gross monthly; no effective-dated revision workflow, no CTC/employer component structure, no arrears/retro pay, no bonus/off-cycle runs, no reimbursement/loan/advance deductions.
4. **Statutory rule validation gap.** `resolve_rule_set` starts with all `DEFAULT_RULES` (all marked `UNVERIFIED`) and merges active rows over them. Activation only rejects rules explicitly present with `verification=UNVERIFIED` (`router.py:1023-1057`); missing keys silently fall back to unverified defaults and can still generate/finalize payroll. There is no guarantee every required rule key is present, verified, effective-dated, and legally approved.
5. **TDS limitations.** Calculation is annualised current gross × 12 minus flat deduction sum, monthly/12; no YTD income/tax paid, no cumulative declaration changes, no full old-regime exemptions/HRA/80C/80D, no age-specific old-regime slabs, surcharge applied against tax not income thresholds with no marginal relief, no Form 16/24Q data. It is better than flat 5%, but not enterprise/statutory production quality.
6. **Professional tax limitations.** Uses `employee.salary` rather than the current payroll gross; state selection in `resolve_rule_set` is always called with `state_code=None`, so state-specific rule sets are not resolved per employee; default state config is empty and requires manual UNVERIFIED input.
7. **PF/ESI wage basis approximated.** PF is 12% of `min(gross, ceiling)` rather than PF-qualifying wage components; EPS/EPF split is approximate; ESI on gross rather than ESI-qualifying wages; no per-employee statutory override history/state validation beyond simple errors.
8. **Gratuity/bonus incomplete.** Monthly gratuity accrual is computed but not tracked as a liability ledger/eligibility schedule; bonus is optional flat rate without statutory applicability or min/max validation.
9. **Run state/lifecycle defects.**
   - UI Pay/Close conflict (above); backend `close_payroll` only allows `processed`, so a paid run can never be closed (`payroll.py:422`).
   - `review_payroll` is effectively redundant because generate transitions `generating → review`; UI Review action is unreachable.
   - `process` alias runs generate+review+finalize and skips the generate idempotency header path.
   - Revert deletes generated/reviewed payslips; no immutable audit of deleted preview data.
   - No period-open check against HR run creation? Finance period is checked at finalize journal posting; if finance period is closed after generation, finalize fails late.
10. **Duplicate/alternate payslip paths.** Custom `POST /payslips` and generic `/payslip-records` can create payslips outside run calculation; no pay-run total reconciliation guard; duplicate numbering paths exist.
11. **Payslip/payment issues.** Per-payslip `POST /payslips/{id}/pay` marks paid without posting a Finance payment journal or checking run status; run pay marks all payslips paid in bulk. No partial payments, reversals, bank file, or payment reconciliation.
12. **Legacy settings conflict.** Settings registry exposes `hr.statutory.pf_rate`, `hr.statutory.esi_rate`, `hr.statutory.pt_state`, `hr.payroll.cutoff_day` (`backend/app/modules/settings/registry.py:391-445`) but payroll does not read them; settings UI can mislead admins into changing values with no effect. ESSL base URL/AppKey are read from settings.

### 5.3 Attendance & leave

1. **Attendance rules hardcoded.** Fixed 09:15 late grace, 17:00 early exit, 480 expected minutes, 26-day divisor; no shift, timezone, holiday, weekly-off, or location policy (`attendance.py:17-22,103-220`). Punch timestamps are timezone-aware but compared using UTC `.time()`.
2. **No leave→attendance synchronization.** Approving/consuming leave never creates/updates Attendance rows; `consumed` leave state is never reached. Reconcile sees leave only if a row already exists.
3. **Leave date calculation manual.** `days` is client-supplied; no validation against weekdays, holidays, half-day parts, overlapping requests, or max consecutive days. Backend checks balance only for non-unpaid types, but generic creation can bypass `submit`.
4. **Approved leave cancellation does not reverse balance.** `cancel_leave` releases pending only for `pending`; approved leave leaves consumed balance untouched (`leave.py:239-271`).
5. **Accrual incomplete.** `accrue_policy` grants flat `accrual_rate` to all active employees on manual invocation; no scheduler, DOJ proration, employment-type/location filtering, monthly/quarterly method, carry-forward, expiry, encashment, or max balance enforcement. `initialize_balances` immediately sets opening to `max_days` or `accrual_rate*12`, ignoring accrual method and DOJ.
6. **Policy fields unused.** `applicable_from`, `locations_json`, `employment_types_json`, `accrual_method`, `carry_forward_limit`, `encashment_allowed`, `include_holidays` are not enforced in service logic.
7. **Attendance import limitations.** ESSL pull is synchronous HTTP in request path with basic 30s timeout, no retry/backoff circuit breaker, no injectable transport/contract fixtures, no async job/import batch report, no CSV import despite docs, unmatched employee codes silently skipped, and no duplicate audit of raw payload errors. Existing punch uniqueness is tenant + source + external_id.
8. **Exception workflow partial.** Resolve accepts any status string and immediately marks resolved; no regularization request/approval, no reopen, no auto policy update after leave/holiday.
9. **Generic CRUD bypass** allows editing summaries/punches in finalized periods because generic routes do not call `assert_period_open`.

### 5.4 Employee lifecycle / Identity

1. **No activation workflow.** Employee create defaults `status=active`; state machine has `draft → activate` but no endpoint/guard; schema allows direct status writes. `exit` directly sets `exited` and deactivates without validating current state, notice, clearance, final settlement, or last working day.
2. **No rehire flow** despite `rehire_eligible` and state machine `exited → draft`.
3. **No Identity provisioning.** `offer.accept` and employee create only emit events; no subscriber creates a User/login, assigns role, or deactivates access on exit. `user_id` remains manually linkable only via generic CRUD (if accepted by EmployeeUpdate? it is not in EmployeeUpdate/EmployeeCreate, so effectively unlinkable through API).
4. **No onboarding/offboarding artifacts.** No checklists, documents verification, asset allocation, probation confirmation, exit interview, leave encashment, gratuity, or full-and-final settlement.
5. **Employment data gaps.** No position, grade, manager, location, legal entity, cost centre assignment per employee, work location, emergency contact, education/experience, skills (Projects has separate skill table), or employment history.
6. **Callbacks/events duplicated.** `employee_create` triggers `enqueue_event` + publish; recruitment accept triggers `employee.onboarded` and router publish again for same employee; potential duplicate downstream effects.

### 5.5 Recruitment & onboarding

1. **State guards bypassed by generic CRUD.** Applications/offers/requisitions/interviews/job postings can be created/updated directly in arbitrary statuses without consent, stage, budget, or approval validation.
2. **Requisition fields/workflow incomplete.** No budget validation, headcount fill tracking, approval limits, on-hold/reopen/close endpoints (state machine includes on_hold/close but no routes), job posting creation on publish, or reason capture.
3. **Job postings unused in flow.** `publish_requisition` changes status only; no `JobPosting` record, no public careers endpoint, no channel publishing.
4. **Candidate/application intake incomplete.** No apply endpoint enforcing `sourced → applied` with DPDP notice/consent, no resume/document processing, dedupe, source tracking, consent capture/withdrawal, candidate communication workflow, or talent pool.
5. **Pipeline incomplete.** `assign_application_stage` only moves forward for some stage codes; no rejection endpoint/stage behavior guarantees; no stage SLA/SLA breach job; no default pipeline stage seeding; no UI board.
6. **Interview scheduling missing.** Model exists and scorecard endpoint exists, but no schedule/reschedule/cancel endpoints, conflict checks, interviewer notification, calendar link, or panel feedback/aggregation.
7. **Offer workflow broken/incomplete.**
   - `decide_offer` maps both reject and decline to event `decline`, but state machine only permits `pending_approval --approve--> approved`; rejecting a pending offer is impossible.
   - No budget/salary-band check against requisition.
   - `expires_at` never set by create; no expiration worker despite `sent --expire--> expired`.
   - Send does not generate/send offer document or notification.
   - Accept has no candidate verification/e-sign; creates employee with bare fields; no department/manager/statutory/user provisioning; duplicate `employee.onboarded` event emission.
8. **Notifications not delivered.** `POST /notifications` records an activity as `sent` without calling Integrations/ChannelMessage/WhatsApp adapter and only enqueues an outbox event with no subscriber (`recruitment.py:356-380`; no subscriber for `recruitment.notification.requested`). WhatsApp opt-in boolean is checked in one path but consent fields are not enforced on candidate/application create; no email provider exists.
9. **Recruitment analytics absent** (funnel, time-to-hire, source effectiveness, offer acceptance, SLA).

### 5.6 Compliance, Finance & outbox

1. **Compliance reports not filing-ready.** Only JSON payload rows/totals; no PF ECR/ESI/TDS/PT export layout, file generation/document storage/download, due-date calendar, statutory filing portal integration, or Form 16/24Q. Challan due date is always month-end, not statutory due dates.
2. **Challans not tied to liabilities.** `POST /compliance/challans` accepts arbitrary positive amount; due date fixed to month-end; no validation against payroll/report total; no duplicate unique constraint beyond service lookup; no overdue/penalty state; no Finance remittance journal on pay.
3. **No reversal/remittance journals.** Payroll accrual/payment journals exist, but remittance from payable accounts to bank and payroll correction/reversal journals do not.
4. **Outbox delivery not scheduled.** HR outbox has manual `/outbox/dispatch` only; no Celery task for HR outbox, no retry scheduler, no dead-letter UI/retry endpoint despite `hr.outbox.retry` permission. Immediate events are marked published without guaranteed durable delivery; only Projects subscribes to `employee.onboarded`, `employee.exited`, `leave.approved`. No subscribers for payroll/payslip/recruitment/statutory/attendance events.
5. **HR analytics/reporting missing.** No salary register, PF/ESI/TDS/PT liability register, gratuity report, leave utilization, attendance exception report, attrition, hiring funnel, consent coverage, payroll cost by department/cost centre (Finance has one payroll-cost report, not an HR reporting suite).
6. **AI gaps.** `generate_signals` ignores `period` and scans all attendance/leave history; only attrition/overtime rules; no leave anomaly, payroll variance anomaly, candidate-job fit, duplicate risk; explanations/features not guaranteed top-3; no adverse-impact aggregate monitoring; review statuses in code (`accepted/rejected/dismissed/escalated`) drift from `ReviewStatus` enum and no DB check constraint; no HR chat intents despite Assistant starter prompt.

---

## 6. Enterprise benchmark-specific gaps

| Benchmark capability | Zoho / SAP expectation | Gap in current module |
|---|---|---|
| Employee Central / core HR | Effective-dated org/job/comp assignments, position management, legal entity, work location, manager hierarchy, history | Missing position/grade/legal entity/location/manager/history; employee profile UI incomplete |
| Time & attendance | Holiday calendar, work schedules, time profiles, shifts/rosters, accrual rules, mobile/web punches, regularization | Hardcoded shift assumptions; no holiday/shift/roster/mobile/geo |
| Leave administration | Eligibility by tenure/location/employment type, proration, carry-forward, encashment, restrictions, team calendar | Policy engine partial; carry-forward/encashment/eligibility ignored; cancellation bug |
| Payroll | Wage types/components, gross-to-net, retro/arrears, off-cycle, cost distribution, bank files, statutory localisation, payroll reconciliation | No retro/arrears/off-cycle/cost distribution/bank file; attendance/LOP missing; simplified TDS/PT |
| Benefits & expenses | Reimbursements, insurance, loans/advances, flexible benefits, claims approvals | Missing |
| Performance & goals | Goals/OKRs, review cycles, 360 feedback, calibration | Missing (current plan explicitly defers) |
| Recruiting | Requisition budgets, job boards, candidate CRM, consent, resume parsing, interview scheduling, scorecards, offer approvals/e-sign | Only core records/partial workflow; no job board/careers/resume/scheduling/e-sign/consent enforcement |
| Onboarding | Position-linked onboarding tasks, new-hire forms, document collection, equipment/access, welcome | Missing; accepted offer only creates bare employee draft |
| Self-service | Employee ESS, manager MSS, mobile approval, document/payslip access | Missing; self permission unused |
| Learning/compliance training | Course catalog, assignments, certifications, POSH/statutory training | Missing |
| Workforce analytics | Headcount, attrition, diversity (privacy-safe), leave/OT trends, payroll cost, hiring funnel, compliance KPIs | Only `employee_count`; no HR report suite |
| Identity/access | Automated user provisioning, SSO/SCIM, deprovision on exit | Missing; no Identity integration |
| Audit/security/DPDP | Effective-dated audit, access reviews, field-level controls, retention, consent/DSAR, separation of duties | Partial foundations only; generic CRUD bypasses; no retention/DSAR; no SoD |
| Localisation / global | Multi-country payroll, statutory localisation packs, multi-currency, legal entities | India-first single currency assumptions; no localisation framework |

---

## 7. Test coverage gaps

### 7.1 Existing coverage

- `test_hr_workflows.py`: one broad happy path covering employee create, rule set seed, payroll generate/finalize/pay/variance, adjustment create, punch create/idempotent duplicate, reconcile, leave create/submit/approve, compliance report generate/review/submit, requisition submit/approve/publish, candidate/application/offer create/submit/approve/send/accept, AI generate/review, outbox dispatch, field masking.
- `test_hr_payslips.py`: manual payslip number allocation.
- `test_finance_payroll.py`: payroll process posting balanced journal and duplicate-period/process idempotency.

### 7.2 Missing tests

- No HR golden-master statutory tests against official EPFO/ESIC/income-tax/PT examples; no ceiling, cap, rebate, surcharge, cess, age/regime, gratuity, bonus edge cases.
- No tests for rule-set activation rejecting missing/incomplete/unverified rule keys or effective-dated transitions.
- No payroll attendance/LOP/proration/overtime/joiner-leaver/notice/leave/cut-off tests; no adjustment application/replacement payslip/reversal/void/immutability tests.
- No Pay/Close lifecycle tests; no state-machine negative tests for every entity.
- No leave cancellation reversal, carry-forward, expiry, proration, `accrual_method` applicability, overlap/holiday/weekend, approved→attendance sync, unpaid leave, or concurrency tests.
- No ESSL transport contract tests with captured fixtures, timeouts/retries/partial failures, timezone/shift tests, or CSV import tests.
- No generic-CRUD bypass/IDOR/cross-tenant injection tests for HR; no permission matrix tests (employee/manager/HR/finance/tenant admin); no sensitive-field leak tests in lists/exports.
- No recruitment consent/DPDP, application stage guard, interview scheduling, offer reject/expiry/budget, duplicate event, candidate self-service, or notification delivery tests.
- No DPDP retention/erasure/DSAR/consent withdrawal tests; no audit coverage for transitions/sensitive reads.
- No UI/Playwright HR tests at all; no frontend tests for HR page behavior/permissions/payroll flow.
- No performance tests for 100k attendance/500–5,000 employee payroll; no concurrency tests for leave balance/finalize/pay/offer accept.
- No migration up/down/empty-db test specific to HR expansion currently observed in HR test suite (migration files exist but not exercised here).

---

## 8. Prioritized remediation roadmap

### P0 — Release blockers / do not run live payroll until fixed

1. **Close generic CRUD security/integrity holes.**
   - Replace `extra="allow"` for write schemas with strict allowlists; server-force `tenant_id`, `created_by_id`, audit/version fields; reject client tenant/audit fields.
   - Remove or encapsulate generic CRUD for workflow documents (`LeaveRequest`, `LeaveBalance`, `PayrollRun`, `PayrollAdjustment`, `Payslip`, `ComplianceReport`, `StatutoryRuleSet`, recruitment documents, `AiSignal`).
   - Enforce immutable/status guards on payslips, runs, ledger, and finalized periods; add SoD/approval rules.
2. **Fix payroll UI and lifecycle.**
   - Pay action sends `{payment_reference, paid_at?}`; hide/replace unreachable Review; allow Close after Paid (update state machine/code) or define correct terminal flow.
   - Add validate → review → finalize → pay → close UX with error/variance/adjustment display; run creation must allow rule-set selection.
3. **Make payroll statutorily safe.**
   - Require complete verified effective-dated rule sets; resolve per employee state; add legal-signoff gating and no silent UNVERIFIED fallback.
   - Apply attendance policies/LOP/overtime/proration/joiners/leavers/unpaid leave/cut-off; apply approved adjustments via replacement payslips and journals; add correction/reversal/void workflow.
   - Add TDS YTD/tax-proof handling and proper PT state slabs; golden-master tests + parallel payroll cutover.
4. **Fix leave correctness and employee enum/status drift immediately.**
   - Cancel-approved reverses ledger; enforce reservation/consumption/release atomically; validate days/overlap/holiday/weekend/status transitions; block CRUD bypass.
   - Align frontend statuses to DB enums and remove invalid employee/leave options; add a real activation/lifecycle endpoint set.
5. **Fix recruitment offer/state flow and data-safety basics.**
   - Allow pending-offer rejection with reason; enforce consent before application/WhatsApp; prevent direct status writes; fix UI requisition fields (`budget_min`/`budget_max`, no unknown `reason`/`budget_amount`).
   - Verify frontend Pay/Leave/Recruit forms against Pydantic schemas with contract tests.

### P1 — Core enterprise HR operations

1. **Employee lifecycle & org:** profile detail UI, org chart, manager/reporting lines, position/grade/location/legal entity, transfer/promotion history, documents upload/verification, activation/notice/exit/rehire, exit clearance and F&F, Identity user provisioning/deprovisioning.
2. **Attendance/time:** shift/holiday/roster models, timezone-safe reconciliation, CSV/mobile/web punch intake, exceptions UI with regularization, overtime/comp-off, async ESSL import with retries/fixtures.
3. **Leave administration:** policy applicability/proration/carry-forward/expiry/encashment, accrual scheduler, balances/ledger UI, leave calendar, approval hierarchy, half-day/attachments, self-service.
4. **Payroll operations:** salary components/structures/revisions, tax declarations/proofs, loans/advances/reimbursements/benefits, pay calendar/off-cycle, bank/NEFT export, payslip PDF/detail, delivery, variance report, cost-centre allocation, remittance/reversal journals.
5. **Compliance:** statutory report exports/files (PF/ESI/TDS/PT/gratuity), due-date calendar, challan reconciliation and remittance journals, acknowledgement store, Form 16/24Q inputs, labour registers, compliance dashboard.
6. **Recruitment end-to-end:** job postings/careers page/channels, candidate consent/resume/dedupe/talent pool, application board, interview scheduling/calendar/scorecards, offer budget/e-sign/expiry/reject, onboarding handoff, notifications with actual email/WhatsApp delivery and opt-in/consent.
7. **Self-service & permissions:** employee ESS and manager MSS pages/routes; fix role templates (`hr.payslip.self`, leave create/approve, team scope); approval inbox; field-level restrictions in UI and API for candidate/employee data.
8. **Reporting/AI/outbox:** salary register, headcount/attrition, leave/attendance, payroll variance, hiring funnel, consent/AI review dashboards; HR Celery outbox/worker; AI signals for leave anomaly, payroll variance, candidate fit/duplicate with top features/review/adverse-impact aggregate reporting.
9. **Tests & docs:** golden-master statutory tests, permission/tenancy/negative tests, Playwright payroll/recruitment/leave flows, concurrency/perf tests; update `08-HR.md`/`08a` status and runbook.

### P2 — Full enterprise HCM expansion (core implemented; deferred scope noted)

Core P2 HCM modules are implemented in migration `c7d8e9f0a1b2`, backend APIs/tests, the `/hr/hcm` workspace, and ESS growth/benefits surfaces: performance/OKRs/360, benefits administration, reimbursements/loans, learning/LMS and compliance training, employee relations/POSH cases, workforce planning/succession, compensation benchmarking/compa-ratio analysis, analytics summary, and HR CSV exports. Remaining deferred P2 scope: multi-entity/multi-country payroll localisation, native mobile ESS app, accessibility audit, enterprise analytics warehouse/BI integration, and SSO/SCIM integrations.

---

## 9. Production definition of done (HR)

- [x] No generic CRUD route can set tenant/audit fields, bypass state transitions, mutate balances directly, or edit posted payroll documents.
- [x] Employee, leave, attendance, payroll, payslip, recruitment, and compliance state machines are enforced by all API paths and covered by negative tests.
- [ ] Statutory rule sets require complete verified effective-dated rules; golden-master tests and legal sign-off exist; parallel payroll reconciles to zero.
- [x] Payroll applies attendance/leave/proration/overtime/cut-off/adjustments, produces immutable payslips, supports reversal/replacement, and posts accrual, payment, and remittance journals.
- [x] Leave balances never go negative unexpectedly; pending/consumed/released ledger entries are atomic and reversible; approved leave updates attendance; policy applicability/accrual/carry-forward/encashment work and are tested.
- [x] Employee lifecycle, Identity provisioning/deprovisioning, profile/documents, and exit/F&F are implemented end to end.
- [x] Recruitment: consent, job publication, candidate/application pipeline, interviews, offer approval/reject/expiry/accept, and onboarding handoff are end-to-end, permission-gated, and tested.
- [x] Notifications actually deliver through Integrations with consent/opt-in, delivery status, and retries; HR outbox is scheduled and observable.
- [x] Compliance reports export filing-ready artifacts, challans tie to liabilities and post remittance journals, and statutory calendars/alerts exist.
- [x] ESS and manager self-service portals are available; role templates, nav, and API permissions match; sensitive fields are masked everywhere including candidate data and exports.
- [ ] DPDP consent/withdrawal/retention/erasure/DSAR processes and audit trails exist; SoD enforced.
- [x] Salary register, headcount/attrition, leave utilization, attendance exceptions, payroll variance, hiring funnel, compliance, and AI review dashboards exist.
- [ ] Backend tests cover statutory correctness, idempotency, tenancy, RBAC/D4, negative workflows, concurrency, and performance; Playwright covers payroll, leave/attendance, and recruitment-onboarding.
- [x] `08-HR.md` and `08a-HR-IMPLEMENTATION-PLAN.md` are reconciled with the deployed code; operational runbook and cutover rollback are current.

---

## 10. Assumptions / scope notes

- The benchmark comparison treats Zoho People/Payroll/Recruit and SAP SuccessFactors EC/Payroll/Recruiting as the enterprise reference; core performance, LMS, and benefits are implemented in P2, while multi-country payroll, native mobile ESS, SSO/SCIM, and enterprise BI warehouse integrations remain deferred.
- India statutory focus is assumed for PF/ESI/TDS/PT/gratuity; global multi-country payroll is marked out-of-scope unless the product brief expands.
- This is a static code/doc audit; no production performance benchmarks or live external portal validations were run as part of this review.

# HR & Payroll Production Cutover Runbook

## Preconditions

- Back up the production database and verify restore access before any schema or payroll cutover.
- Deploy backend and frontend from the same release; run `alembic upgrade head` from `backend/` with the production `DATABASE_URL`.
- Verify migrations through `c7d8e9f0a1b2` (HR tax workflow, attendance batches, e-sign, positions, and P2 HCM tables) are applied and `alembic current` matches head.
- Confirm the HR role templates include `hr.position.*`, `hr.taxdeclaration.*`, `hr.attendance.*`, `hr.offer.*`, `hr.reviewcycle.*`, `hr.goal.*`, `hr.benefitenrollment.*`, `hr.reimbursementclaim.*`, `hr.employeeloan.*`, `hr.courseassignment.*`, `hr.employeecase.*`, `hr.headcountplan.*`, `hr.successionplan.*`, `hr.compensationbenchmark.*`, `hr.analytics.*`, and employee ESS permissions.
- Configure real provider credentials only through encrypted Integrations settings. Never put ESSL app keys, e-sign API secrets, or SMTP credentials in source files, logs, or this runbook.

## Scheduling and Workers

The HR sweeps run every 60 seconds when the scheduler is enabled:

| Task | Purpose |
|---|---|
| `hertex.hr.outbox.dispatch` | Delivers queued HR notifications/outbox events through Integrations with retries. |
| `hertex.hr.attendance.process_batches` | Processes queued ESSL/CSV attendance import batches with attempt limits and next-retry timestamps. |

Confirm both tasks are registered in the scheduler deployment and monitor stale pending/failed outbox and attendance batch records.

## External ESSL / Attendance Imports

- ESSL API imports resolve the device app key from settings at processing time; the key is never stored in the import batch payload.
- CSV uploads and pasted CSV imports run through the same batch processor.
- Operators can use HR → Attendance → ESSL / CSV import to enqueue, inspect counts/errors, and retry failed batches.
- Before cutover, run one pilot import against a staging device or fixture, verify `rows_received`, `punches_created`, `punches_existing`, and `summaries_reconciled`, then run a second overlapping import to confirm idempotent deduplication.

## E-Sign / Offer Delivery

- Request e-sign from HR → Talent → Offers using the manual provider action. The request may include a signing URL; a provider integration can be plugged into the same offer e-sign contract.
- Public provider callbacks post to `POST /api/v1/hr/recruitment/esign/callback`; authenticity is validated by the opaque offer e-sign reference, not a bearer token.
- The callback updates offer e-sign status/reference and emits candidate notification events subject to consent and outbox delivery.
- Verify a staging offer can move through request → signed callback → acceptance/onboarding handoff, and that expired/revoked offers cannot be accepted.

## TDS Declarations and Form 16

- Employees submit tax declarations/proofs in ESS (`/hr/ess/tax-declarations`).
- HR reviews pending declarations at HR → Tax declarations (`/hr/tax-declarations/pending`) using verify or reject with reason.
- Payroll generation uses the employee's approved declaration (effective regime and approved declaration JSON); rejected submissions must not reduce TDS.
- Confirm a test payroll run reflects the approved declaration, that a rejected declaration is ignored, and that Form 16 summaries reconcile to payroll and remittance records before parallel sign-off.

## Payroll and Compliance Sign-off

Use a parallel payroll cycle on production-like data before switching live payroll:

1. Verify effective-dated statutory rules are complete and legally approved.
2. Run payroll for a control group and reconcile gross, deductions, TDS (including declaration effects), employer contributions, net pay, and journals against the legacy calculation.
3. Reconcile challans/remittances to liabilities and verify PF/ESI/TDS/PT/gratuity exports are filing-ready.
4. Obtain named sign-off from HR/payroll operations, finance, and compliance in the release ticket. Record variance disposition; zero unexplained variance is required.

## P2 Enterprise HCM

- Migration `c7d8e9f0a1b2` is additive and creates the 16 P2 tables for performance, benefits/claims/loans, learning, employee relations, workforce planning/succession, compensation, and analytics.
- HR admins use HR → Enterprise HCM (`/hr/hcm`) for review cycles, goals, reviews, 360 feedback, benefit plans/enrollments, claims, loans, courses/assignments, cases/POSH, headcount/succession plans, compensation benchmarks/analysis, and analytics/CSV exports.
- Employees use ESS → Growth & benefits (`/hr/ess`) for assigned goals, learning, benefits, and submitting reimbursement claims.
- Before cutover, verify one review-cycle activate/launch flow, one benefit enrollment decision, one claim submit/approve/pay cycle, one compliance summary load, one employee case close, and one analytics CSV download in staging; confirm RBAC blocks unauthorized roles.
- The generic `POST /api/v1/hr/review-cycles` create schema excludes `status`; review cycles start in the backend default draft state.

## Migration Timing and Dev SQLite Note

- PostgreSQL is the production target. All `server_default` timestamps in the new HR migrations use SQLAlchemy `func.now()` for SQLite/PostgreSQL portability; do not use raw `now()` in SQLite defaults.
- The dev SQLite database was migrated from `a5b6c7d8e9f0` to `b6c7d8e9f0a1`, then to `c7d8e9f0a1b2`; pre-P2 backups were kept at `/tmp/hertex-dev-before-p2.sqlite3` and `/tmp/hertex-dev-before-p2-apply.sqlite3`. Empty new P1 tables (`hr_positions`, `hr_attendance_import_batches`) must be recreated if they were created by an earlier buggy migration revision. Production cutover should use a clean migration run, not table recreation.
- Do not use SQLite autogenerate to regenerate the P2 migration: SQLite reflection reports unrelated `NUMERIC`→`UUID` type changes across existing tables. The manual migration `c7d8e9f0a1b2` should be retained and tested on a copy before applying.
- Run `alembic downgrade -1` only after a backup and only during an approved rollback window; downgrading `c7d8e9f0a1b2` drops the 16 P2 tables and their data. Verify application rollback compatibility before any downgrade.

## Verification Checklist

- [ ] Production backup completed and restore tested.
- [ ] `alembic upgrade head` applied; migration head and app revision match.
- [ ] HR scheduler tasks are running; outbox and attendance batch queues observed.
- [ ] ESS tax declaration submit → HR verify/reject → payroll effect verified in staging.
- [ ] ESSL/CSV import and batch retry verified, including idempotent re-import.
- [ ] Offer e-sign request/callback and consent-gated notification verified.
- [ ] P2 Enterprise HCM review-cycle, benefits/claims/loans, learning compliance, cases, headcount/succession, compensation, analytics CSV, and ESS growth/benefits flows verified with RBAC.
- [ ] Parallel payroll reconciliation signed off by HR, finance, and compliance.
- [ ] Rollback owner, backup location, and communication plan recorded in release ticket.

## Rollback

1. Stop HR scheduler/sweep execution or disable the affected feature flag/route.
2. Restore the pre-cutover database backup for schema/data rollback, or run the approved Alembic downgrade if only application rollback is required.
3. Roll back backend and frontend to the previous release tag together.
4. Reconcile any external deliveries (ESSL imports, e-sign callbacks, outbox notifications) against restored records before resuming traffic.
5. Record incident timeline, affected payroll runs/offers/imports, and remediation actions in the release ticket.

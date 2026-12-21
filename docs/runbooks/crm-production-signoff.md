# CRM Production Sign-off

## Staging UAT

Run against a live staging deployment:

```bash
python scripts/check_crm_staging.py --base-url https://staging.example.com --email <uat-admin> --password <uat-password>
```

Required evidence:

- Health and login pass.
- A website lead is accepted once and preserves provenance.
- Assignment history is present.
- A Support ticket can be created and linked to the lead.
- CRM operations health responds without cross-tenant data.
- Provider readiness report is reviewed, but no secret values are printed.

## Provider Credentials

Configure real credentials through the encrypted external credential API/UI:

```text
PUT /api/v1/integrations/external/providers/{provider}/credentials
POST /api/v1/integrations/external/providers/{provider}/test-connection
POST /api/v1/integrations/external/providers/{provider}/credentials/{field}/commit
```

Use the rollback endpoint for failed rotations. Providers must not be enabled for live sends until:

- The credential is committed.
- A test connection passes.
- Webhook signature verification is configured.
- Consent and suppression checks pass.
- Delivery callbacks are reconciled.

Never place real secrets in `.env`, source files, logs or sign-off documents.

## Human Sign-off

Record named sign-off in the release ticket:

| Area | Approver | Required evidence |
|---|---|---|
| Sales | Sales lead | Routing, lead SLA, pipeline, forecast and handoff |
| Marketing | Marketing lead | Segments, consent, campaigns, callbacks and attribution |
| Support | Support lead | Queues, SLA, escalation, reopen and CSAT |
| Finance | Finance lead | Actual revenue, commissions, clawbacks and payout reconciliation |

No live canary is authorized until all four approvals are recorded.

## Live Canary

1. Deploy backend first and verify health/migrations.
2. Enable CRM routes for one tenant or a controlled cohort.
3. Process one real-intake test and one webhook replay test.
4. Verify routing, ticket SLA, campaign recipient status and attribution reconciliation.
5. Monitor `/api/v1/crm/operations/health` continuously during the canary.
6. Stop writes and roll back application if tenant leakage, duplicate delivery, consent breach or financial mismatch occurs.

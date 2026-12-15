# Phase 1 — Production encryption-key lifecycle runbook

## Scope

This runbook covers the application-managed AES-256-GCM key used by the Settings Secret Vault. It does not prove which keys are currently deployed. The production operator must complete the inventory and evidence checklist below against the actual hosting environment before release.

## Required production configuration

- `ENVIRONMENT=production`.
- `JWT_SECRET`: unique random secret with at least 32 UTF-8 bytes. Do not reuse the development or CI value.
- `SETTINGS_ENCRYPTION_KEY`: exactly 32 random bytes, represented as 64 hexadecimal characters (recommended).
- `SETTINGS_ENCRYPTION_KEY_VERSION`: positive integer, initially `1`.
- Store keys in the deployment platform's secret manager/KMS-backed secret store. Never commit keys to Git, container images, logs, tickets, or this runbook.
- Production startup now fails closed if the JWT secret or active vault key is missing/weak, or if configured key versions collide.

Generate a new key with:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

## Inventory before rotation

Record the following in the organisation's restricted secrets inventory (never record key material itself):

- Environment and deployment identifier.
- Active key version and secret-manager reference.
- Every legacy key version still needed to decrypt stored rows.
- Count of `setting_secrets` rows grouped by `key_version`.
- Count of enabled MFA users and whether each stored `mfa_secret` uses the encrypted `enc:v1:` format or a legacy representation.
- Backup/snapshot identifier and restore-test evidence.
- Named operator and independent reviewer.

Do not remove a previous key until all rows encrypted with it have been rewrapped and verified. MFA ciphertext is a separate data population and must be checked independently; a successful Settings Vault rewrap does not prove MFA migration.

## Rotation procedure

1. Take and verify a restorable database backup.
2. Generate a new 32-byte key; store it as a new version in the secret manager.
3. Deploy the new active key version while retaining all required prior key versions in `SETTINGS_ENCRYPTION_KEY_PREVIOUS` or `SETTINGS_ENCRYPTION_KEY_RING`.
4. Run a read/decrypt verification for every stored secret version. Stop if any row cannot be decrypted; do not overwrite or delete ciphertext.
5. Rewrap secrets in controlled batches using the Settings secret rewrap operation. Verify row counts and plaintext checksums inside the application process; never export plaintext or log it.
6. Verify all Settings rows now use the active version and exercise integration consumers.
7. Verify MFA ciphertext independently: all enabled MFA users must still be able to complete TOTP verification after deployment. Any legacy format requires a separately reviewed migration with backup, rollback and user-impact plan.
8. Keep the previous key available for the agreed rollback window. Only after independent verification and backup retention approval should the previous key be removed.
9. Record the deployment, counts, test results, reviewer and approval in the restricted change record.

## Rollback

- Do not delete the prior key while any ciphertext may depend on it.
- If verification fails, restore the prior active key/version and restart the application.
- If a batch rewrap partially completed, both old and new versions must remain available. Re-run inventory and verification before retrying.
- Restore database ciphertext only from a verified backup if data corruption is confirmed; coordinate database restore with all application writes.

## Acceptance checklist

- [ ] Actual production key references and versions inventoried by an authorised operator.
- [ ] Database backup restore test passed.
- [ ] Settings Vault rows enumerated by key version; all rows decrypt successfully.
- [ ] Rewrap completed and all active rows verified under the new key version.
- [ ] Enabled MFA users and legacy ciphertext formats enumerated.
- [ ] MFA compatibility/migration test passed without exposing secrets.
- [ ] Rollback rehearsal completed.
- [ ] Independent security reviewer approved key retirement.
- [ ] Evidence linked from Phase 1 release issue.

## Current release status

Code-level production configuration validation and this operational runbook are implemented. Production key custody, existing ciphertext inventory, MFA migration verification, and rotation rehearsal remain deployment-owner acceptance tasks. Do not mark the lifecycle gate complete from CI alone.

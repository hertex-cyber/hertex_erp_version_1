# Phase 2 — P1 Operational Completeness Execution Plan

**Branch:** `phase-2/p1-operational-completeness`  
**Base:** Phase 1 head `709665fdd3b94e2853fe0e56edf9b4c4bbeea7c4`  
**Release rule:** Phase 2 work is isolated from Phase 1. Do not merge or deploy Phase 2 until Phase 1 is accepted and merged.  
**Ordering rule:** Execute 2.1 → 2.2 → 2.3 → 2.4 → 2.5. Do not skip a milestone or mark a milestone complete based on code presence alone.

This plan follows `docs/modules/99-IMPLEMENTATION-SEQUENCE.md` and the module-level implementation plans. It is a working execution record, not a claim that the items below are already implemented or tested.

## Phase 2 release gate

A complete, tested end-to-end flow must work:

1. Sales order created and stock reserved.
2. Warehouse picks and fulfils the order.
3. Invoice is posted and payment is recorded.
4. Stock and GL journals reconcile.
5. Procurement PO is approved, GRN is received, vendor invoice is matched, and vendor payment is posted.
6. Tenant isolation, audit, idempotency, outbox delivery and Playwright journeys pass.

## 2.1 Inventory valuation + GRNI correctness (first; do not skip)

### Verified starting point on Phase 1 branch

- `Product` currently has no `avg_cost`, `last_cost`, or valuation-method field.
- `StockMove` has `quantity`, `unit_cost`, optional warehouse/bin, and journal linkage. It has tenant-scoped idempotency uniqueness.
- Generic StockMove update/delete routes are disabled. This is a useful integrity foundation.
- The stock-level report currently values stock using `Product.purchase_price`; that is not a moving weighted-average valuation and must not be represented as authoritative inventory valuation.
- GRN receipt creates stock moves and calls `post_goods_receipt_accrual`. Finance has `GRNAccrual` and vendor-invoice/GRN allocation records.
- Vendor-invoice posting contains GRNI allocation/reconciliation logic, but its complete accounting behaviour and regression coverage must be verified against real cases before acceptance.
- The documented accounting policy is weighted average for v1; FIFO is deferred to v1.5. Value is carried by stock moves, with product average/last cost maintained for reporting; do not introduce a separate valuation-layer table without an approved architecture change.

### Work items (in order)

1. **GRNI accounting audit and repair**
   - Trace GRN receipt → stock movement → GRNI journal → vendor invoice allocation → GRNI reversal/variance → AP.
   - Prove inventory is not debited twice.
   - Prove partial receipts and partial invoice allocations cannot over-clear or clear another PO's accrual.
   - Prove retry/idempotency and row-lock behaviour under concurrent receipt/invoice approval.
   - Add aged/open GRNI report and reconciliation tests if missing.
2. **Weighted-average cost engine**
   - Define cost precision/rounding and negative-stock behaviour.
   - Calculate moving average atomically for receipts; derive issue cost from the current average.
   - Preserve historical StockMove unit cost; never rewrite posted ledger history.
   - Backfill opening average cost from reliable posted receipt history; quarantine products with no reliable cost history rather than silently using purchase price.
   - Ensure returns/reversals use the original movement cost and do not distort average cost.
3. **Inventory valuation report and GL reconciliation**
   - Report quantity, average cost and total value with tenant and warehouse scope.
   - Reconcile valuation totals to the configured inventory GL balance; surface differences instead of silently adjusting them.
   - Replace the current purchase-price proxy in stock-level reporting or clearly separate it from authoritative valuation.
4. **Regression and migration**
   - Migration upgrade/downgrade and backfill tests.
   - Receipt → sale → return/reversal test with exact expected weighted-average and COGS values.
   - GRN → partial invoice → final invoice test; verify GRNI balance reaches zero only when fully allocated.
   - Multi-tenant and multi-warehouse isolation tests.
   - PostgreSQL concurrency tests; SQLite-only tests are not sufficient for row-lock guarantees.

### Acceptance criteria

- Inventory quantity equals the sum of posted stock movements.
- Stock value equals the sum of ledger movement values under the selected weighted-average policy.
- COGS is posted at issue cost and inventory credit matches the same cost.
- GRN creates one inventory debit and one GRNI credit; invoice approval clears the relevant GRNI and credits AP without a second inventory debit except a separately explained, approved cost variance.
- Partial receipts/invoices reconcile without over-allocation.
- Valuation report and inventory GL reconcile, with explicit exception output for any difference.
- All tests pass on PostgreSQL and CI.

## 2.2 Sales orders — reservations, fulfilment, returns, credit limits

- Add durable stock reservations and available quantity (on-hand minus active reservations).
- Reserve on the correct order transition; consume on fulfilment; release on cancellation/expiry.
- Enforce customer credit limit using outstanding AR plus the proposed exposure, with explicit authorised override and audit.
- Implement returns and credit notes as linked, idempotent compensating documents/movements.
- Acceptance: concurrent orders cannot reserve the same last unit; over-limit orders are blocked absent approved override; return/credit note reconciles stock, tax and AR.

## 2.3 Warehouse — bin stock, picking, cycle counts

- Make bin-level balances first-class while preserving StockMove as the source of truth.
- Add pick tasks/confirmations and cycle-count variance approval.
- Keep warehouse/bin ownership tenant-scoped; validate source and destination bins.
- Acceptance: pick/pack/ship is traceable; transfer and count adjustments create append-only movements; bin totals reconcile to warehouse totals.

## 2.4 POS — offline queue, settlement, stock check

- Preserve Phase 1 tender journal work and verify cash, card and UPI clearing-account mappings.
- Implement durable offline sale queue, sync endpoint, idempotency keys and explicit conflict handling.
- Never silently duplicate or discard a sale; offline price/stock conflicts must be surfaced for resolution.
- Acceptance: network interruption → queue → retry/sync yields one sale, one payment and one stock issue; session Z-report reconciles tenders and cash variance.

## 2.5 Procurement — approval chains and line-level three-way match

- Enforce role `approval_limit` with delegated approval and the documented second-approver/CFO policy threshold.
- Lock PO/GRN/invoice records across approval and receipt races.
- Match each PO line against received quantity and invoice unit price/quantity; persist a human-readable match report.
- Add/verify vendor payment journal, AP reduction, paid status and idempotency.
- Acceptance: below-limit approver blocked; authorised escalation works; mismatched lines fail with a useful report; PO → GRN → invoice → payment balances and is retry-safe.

## Cross-cutting Definition of Done (every milestone)

- Alembic migration is safe on an existing tenant and a blank database.
- Unit, integration, tenant-isolation, guard, idempotency and PostgreSQL concurrency tests pass.
- RBAC and field-level access are enforced.
- Every state transition is audited; required domain events use the durable outbox.
- Frontend journey and Playwright coverage are included.
- Documentation/conformance status is updated only after tests pass.
- No merge or deployment without explicit release approval.

## Execution log

- [x] Phase 2 branch created from the current Phase 1 head.
- [x] Existing module specifications and implementation sequence reviewed.
- [x] Initial codebase gap scan recorded above.
- [ ] 2.1 GRNI accounting audit completed.
- [ ] 2.1 weighted-average cost engine implemented and tested.
- [ ] 2.1 valuation report and GL reconciliation implemented and tested.
- [ ] 2.1 accepted.
- [ ] 2.2 accepted.
- [ ] 2.3 accepted.
- [ ] 2.4 accepted.
- [ ] 2.5 accepted.
- [ ] Phase 2 end-to-end release gate passed.

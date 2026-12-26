import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.events import publish
from app.core.exceptions import ConflictError, ValidationError
from app.modules.finance.models import (
    Account,
    AssetDepreciation,
    BankAccount,
    BankTransaction,
    FinanceApproval,
    FinancialPeriod,
    FixedAsset,
    GRNAccrual,
    Invoice,
    InvoiceTaxLine,
    JournalEntry,
    JournalLine,
    Payment,
    TaxCode,
    TaxRegistration,
    VendorInvoiceReceiptAllocation,
    VendorPayment,
)
from app.modules.finance.schemas import (
    BankMatchRules,
    FixedAssetCreate,
    JournalEntryCreate,
    JournalReversalCreate,
    PaymentCreate,
    ReceivableRow,
    TrialBalanceRow,
)
from app.modules.identity.models import User
from app.modules.inventory.models import StockMove
from app.modules.procurement.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    POLine,
    VendorInvoice,
    VendorInvoiceTaxLine,
)
from app.modules.settings.numbering import commit as commit_number
from app.modules.settings.numbering import document_number
from app.modules.settings.service import settings_service

# Canonical chart-of-accounts codes shared with the seed data.
CASH = "1010"
ACCOUNTS_RECEIVABLE = "1100"
INVENTORY = "1200"
ACCOUNTS_PAYABLE = "2000"
GOODS_RECEIVED_NOT_INVOICED = "2100"
SALES_REVENUE = "4000"
INVENTORY_ADJUSTMENT_EXPENSE = "5000"
SALARIES_EXPENSE = "5200"
PAYROLL_LIABILITIES = {
    "pf": ("2210", "provident fund payable"),
    "esi": ("2220", "employee state insurance payable"),
    "tds": ("2230", "payroll TDS payable"),
    "net": ("2240", "net salaries payable"),
    "professional_tax": ("2250", "professional tax payable"),
    "employer_pf": ("2260", "employer provident fund payable"),
    "employer_esi": ("2270", "employer ESI payable"),
    "gratuity": ("2280", "gratuity payable"),
    "bonus": ("2290", "bonus payable"),
}
GST_STATE_CODES = frozenset(
    {
        *(f"{code:02d}" for code in range(1, 39)),
        "96",
        "97",
        "99",
    }
)


async def resolve_bank_match_rules(db: AsyncSession, user: User) -> BankMatchRules:
    effective = await settings_service.resolve_all(db, tenant_id=user.tenant_id)
    return BankMatchRules(
        date_tolerance_days=effective["finance.bank.match.date_tolerance_days"],
        amount_mode=effective["finance.bank.match.amount_mode"],
        reference_required=effective["finance.bank.match.reference_required"],
        max_candidates=effective["finance.bank.match.max_candidates"],
    )


def bank_match_date_bounds(txn_date: date, rules: BankMatchRules) -> tuple[date, date]:
    delta = timedelta(days=rules.date_tolerance_days)
    return txn_date - delta, txn_date + delta


async def _account_by_code(
    db: AsyncSession, tenant_id, code: str
) -> Optional[Account]:
    stmt = select(Account).where(Account.code == code, Account.is_active.is_(True))
    if tenant_id:
        stmt = stmt.where(Account.tenant_id == tenant_id)
    return await db.scalar(stmt)


async def _require_account(
    db: AsyncSession, tenant_id, code: str, label: str
) -> Account:
    account = await _account_by_code(db, tenant_id, code)
    if account is None:
        raise ValidationError(
            f"Chart of accounts is missing the {label} account ({code}); import or create it first"
        )
    return account


def _validate_lines(lines: list) -> tuple[Decimal, Decimal]:
    total_debit = sum((line.debit or Decimal("0") for line in lines), Decimal("0"))
    total_credit = sum((line.credit or Decimal("0") for line in lines), Decimal("0"))
    if total_debit != total_credit:
        raise ValidationError(
            f"Journal entry is unbalanced: debit {total_debit} != credit {total_credit}"
        )
    if total_debit <= 0:
        raise ValidationError("Journal entry must have a non-zero amount")
    for line in lines:
        debit = line.debit or Decimal("0")
        credit = line.credit or Decimal("0")
        if (debit > 0) == (credit > 0):
            raise ValidationError("Each journal line must have either a debit or a credit")
        if debit < 0 or credit < 0:
            raise ValidationError("Debit and credit values cannot be negative")
        if debit >= Decimal("1000000000000") or credit >= Decimal("1000000000000"):
            raise ValidationError("Journal amounts exceed the supported precision")
        if debit != debit.quantize(Decimal("0.01")) or credit != credit.quantize(Decimal("0.01")):
            raise ValidationError("Journal amounts cannot have more than two decimal places")
    return total_debit, total_credit


async def tenant_has_gst_setup(db: AsyncSession, tenant_id: UUID) -> bool:
    return bool(
        await db.scalar(
            select(TaxRegistration.id)
            .where(
                TaxRegistration.tenant_id == tenant_id,
                TaxRegistration.is_active.is_(True),
            )
            .limit(1)
        )
    )


async def calculate_tax_snapshot(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    tax_code_id: UUID,
    registration_id: UUID,
    place_of_supply_state_code: str,
    taxable_amount: Decimal,
    description: Optional[str] = None,
) -> dict:
    if taxable_amount < 0 or taxable_amount != taxable_amount.quantize(Decimal("0.01")):
        raise ValidationError("Taxable amount cannot be negative or have more than two decimals")
    registration = await db.scalar(
        select(TaxRegistration).where(
            TaxRegistration.id == registration_id,
            TaxRegistration.tenant_id == tenant_id,
            TaxRegistration.is_active.is_(True),
        )
    )
    if registration is None:
        raise ValidationError("GST registration must be active and belong to this tenant")
    if registration.state_code not in GST_STATE_CODES:
        raise ValidationError("GST registration has an invalid state code")
    if place_of_supply_state_code not in GST_STATE_CODES:
        raise ValidationError("Place of supply must be a valid two-digit Indian GST state code")
    code = await db.scalar(
        select(TaxCode).where(
            TaxCode.id == tax_code_id,
            TaxCode.tenant_id == tenant_id,
            TaxCode.is_active.is_(True),
        )
    )
    if code is None:
        raise ValidationError("GST tax code must be active and belong to this tenant")
    if code.cgst_rate + code.sgst_rate != code.igst_rate:
        raise ValidationError("GST tax code has inconsistent component rates")
    if code.tax_type != "taxable" and any(
        (code.cgst_rate, code.sgst_rate, code.igst_rate)
    ):
        raise ValidationError("Non-taxable GST codes cannot have tax rates")

    same_state = registration.state_code == place_of_supply_state_code
    cgst_rate = code.cgst_rate if same_state and code.tax_type == "taxable" else Decimal("0")
    sgst_rate = code.sgst_rate if same_state and code.tax_type == "taxable" else Decimal("0")
    igst_rate = code.igst_rate if not same_state and code.tax_type == "taxable" else Decimal("0")
    cgst_amount = (taxable_amount * cgst_rate / Decimal("100")).quantize(Decimal("0.01"))
    sgst_amount = (taxable_amount * sgst_rate / Decimal("100")).quantize(Decimal("0.01"))
    igst_amount = (taxable_amount * igst_rate / Decimal("100")).quantize(Decimal("0.01"))
    output_accounts = {
        "cgst": code.output_cgst_account_id,
        "sgst": code.output_sgst_account_id,
        "igst": code.output_igst_account_id,
    }
    input_accounts = {
        "cgst": code.input_cgst_account_id,
        "sgst": code.input_sgst_account_id,
        "igst": code.input_igst_account_id,
    }
    amounts = {"cgst": cgst_amount, "sgst": sgst_amount, "igst": igst_amount}
    for component, amount in amounts.items():
        if amount == 0:
            continue
        if output_accounts[component] is None:
            raise ValidationError(f"Tax code has no output liability mapping for {component.upper()}")
        output_account = await db.scalar(
            select(Account).where(
                Account.id == output_accounts[component],
                Account.tenant_id == tenant_id,
                Account.account_type == "liability",
                Account.is_active.is_(True),
            )
        )
        if output_account is None:
            raise ValidationError(f"Output {component.upper()} account must be an active liability")
        if code.can_claim_itc:
            if input_accounts[component] is None:
                raise ValidationError(f"Tax code has no input asset mapping for {component.upper()}")
            input_account = await db.scalar(
                select(Account).where(
                    Account.id == input_accounts[component],
                    Account.tenant_id == tenant_id,
                    Account.account_type == "asset",
                    Account.is_active.is_(True),
                )
            )
            if input_account is None:
                raise ValidationError(f"Input {component.upper()} account must be an active asset")

    return {
        "tax_code_id": code.id,
        "registration_id": registration.id,
        "tax_type_snapshot": code.tax_type,
        "can_claim_itc_snapshot": code.can_claim_itc,
        "description": description,
        "place_of_supply_state_code": place_of_supply_state_code,
        "taxable_amount": taxable_amount,
        "cgst_rate": cgst_rate,
        "sgst_rate": sgst_rate,
        "igst_rate": igst_rate,
        "cgst_amount": cgst_amount,
        "sgst_amount": sgst_amount,
        "igst_amount": igst_amount,
        "output_cgst_account_id": output_accounts["cgst"],
        "output_sgst_account_id": output_accounts["sgst"],
        "output_igst_account_id": output_accounts["igst"],
        "input_cgst_account_id": input_accounts["cgst"] if code.can_claim_itc else None,
        "input_sgst_account_id": input_accounts["sgst"] if code.can_claim_itc else None,
        "input_igst_account_id": input_accounts["igst"] if code.can_claim_itc else None,
    }


def tax_line_totals(lines) -> tuple[Decimal, Decimal]:
    taxable = sum((line.taxable_amount for line in lines), Decimal("0"))
    tax = sum(
        (line.cgst_amount + line.sgst_amount + line.igst_amount for line in lines),
        Decimal("0"),
    )
    return taxable, tax


async def _tax_journal_lines(
    db: AsyncSession,
    tenant_id: UUID,
    journal_entry_id: UUID,
    tax_lines,
    *,
    output: bool,
) -> list[JournalLine]:
    totals: dict[UUID, Decimal] = {}
    for tax_line in tax_lines:
        for component in ("cgst", "sgst", "igst"):
            amount = getattr(tax_line, f"{component}_amount")
            account_id = getattr(
                tax_line,
                f"{'output' if output else 'input'}_{component}_account_id",
            )
            if amount:
                if account_id is None:
                    side = "output liability" if output else "input credit"
                    raise ValidationError(f"GST tax line has no {side} account mapping")
                totals[account_id] = totals.get(account_id, Decimal("0")) + amount
    expected_type = "liability" if output else "asset"
    if totals:
        valid_accounts = set(
            (
                await db.scalars(
                    select(Account.id).where(
                        Account.id.in_(totals),
                        Account.tenant_id == tenant_id,
                        Account.account_type == expected_type,
                        Account.is_active.is_(True),
                    )
                )
            ).all()
        )
        if valid_accounts != set(totals):
            raise ValidationError(
                f"GST tax accounts must remain active same-tenant {expected_type} accounts before posting"
            )
    return [
        JournalLine(
            tenant_id=tenant_id,
            journal_entry_id=journal_entry_id,
            account_id=account_id,
            description="Output GST liability" if output else "Recoverable input GST",
            debit=Decimal("0") if output else amount,
            credit=amount if output else Decimal("0"),
        )
        for account_id, amount in totals.items()
    ]


async def ensure_period_open(db: AsyncSession, tenant_id, entry_date: date) -> None:
    tenant_periods = select(FinancialPeriod.id).where(FinancialPeriod.tenant_id == tenant_id)
    has_periods = await db.scalar(tenant_periods.limit(1))
    if has_periods is None:
        return

    matching_periods = list(
        (
            await db.scalars(
                select(FinancialPeriod)
                .where(
                    FinancialPeriod.tenant_id == tenant_id,
                    FinancialPeriod.start_date <= entry_date,
                    FinancialPeriod.end_date >= entry_date,
                )
                .with_for_update()
            )
        ).all()
    )
    if not matching_periods:
        raise ValidationError(
            f"No financial period is configured for {entry_date.isoformat()}"
        )
    if len(matching_periods) > 1:
        raise ConflictError("Overlapping financial periods prevent posting")
    period = matching_periods[0]
    if period.status != "open":
        raise ValidationError(f"Financial period '{period.name}' is closed")


async def create_financial_period(
    db: AsyncSession, user: User, *, name: str, start_date: date, end_date: date
) -> FinancialPeriod:
    if start_date > end_date:
        raise ValidationError("Period start date must be on or before its end date")

    overlap = select(FinancialPeriod.id).where(
        FinancialPeriod.tenant_id == user.tenant_id,
        FinancialPeriod.start_date <= end_date,
        FinancialPeriod.end_date >= start_date,
    )
    if await db.scalar(overlap.limit(1)):
        raise ConflictError("Financial periods cannot overlap")

    period = FinancialPeriod(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        name=name.strip(),
        start_date=start_date,
        end_date=end_date,
        status="open",
    )
    db.add(period)
    await db.flush()
    return period


async def set_financial_period_status(
    db: AsyncSession, user: User, period: FinancialPeriod, *, status: str
) -> FinancialPeriod:
    if period.status == status:
        return period

    if status == "closed":
        if period.close_signed_at is None or period.close_signed_by_id is None:
            raise ConflictError("Period close requires a recorded sign-off")
        draft_count = await db.scalar(
            select(func.count())
            .select_from(JournalEntry)
            .where(
                JournalEntry.tenant_id == period.tenant_id,
                JournalEntry.entry_date >= period.start_date,
                JournalEntry.entry_date <= period.end_date,
                JournalEntry.status == "draft",
                JournalEntry.is_active.is_(True),
            )
        )
        if draft_count:
            raise ConflictError(
                f"Cannot close this period while {draft_count} draft journal "
                f"{'entry' if draft_count == 1 else 'entries'} remain"
            )
        period.closed_by_id = user.id
        period.closed_at = datetime.now(timezone.utc)
    else:
        period.closed_by_id = None
        period.closed_at = None
        period.close_signed_by_id = None
        period.close_signed_at = None
        period.close_signoff_reason = None

    period.status = status
    await db.flush()
    return period


async def create_journal_entry(
    db: AsyncSession,
    user: User,
    payload: JournalEntryCreate,
    *,
    idempotency_key: Optional[str] = None,
) -> JournalEntry:
    _validate_lines(payload.lines)
    await ensure_period_open(db, user.tenant_id, payload.entry_date)
    if idempotency_key is not None:
        key = idempotency_key.strip()
        if len(key) < 8 or len(key) > 128:
            raise ValidationError("Idempotency key must be between 8 and 128 characters")
        existing = await db.scalar(
            select(JournalEntry)
            .where(
                JournalEntry.tenant_id == user.tenant_id,
                JournalEntry.idempotency_key == key,
            )
            .options(selectinload(JournalEntry.lines))
        )
        if existing is not None:
            existing_lines = sorted(
                [
                    (
                    line.account_id,
                    line.description,
                    line.debit,
                    line.credit,
                    )
                    for line in existing.lines
                ],
                key=lambda row: (str(row[0]), row[1] or "", row[2], row[3]),
            )
            requested_lines = sorted(
                [
                    (
                    line.account_id,
                    line.description,
                    line.debit or Decimal("0"),
                    line.credit or Decimal("0"),
                    )
                    for line in payload.lines
                ],
                key=lambda row: (str(row[0]), row[1] or "", row[2], row[3]),
            )
            if (
                existing.entry_date != payload.entry_date
                or existing.reference != payload.reference
                or existing.memo != payload.memo
                or existing_lines != requested_lines
            ):
                raise ConflictError("Idempotency key was already used for a different journal request")
            return await get_journal_entry(db, user, existing.id)
    account_ids = {line.account_id for line in payload.lines}
    account_stmt = select(Account.id).where(
        Account.id.in_(account_ids),
        Account.tenant_id == user.tenant_id,
        Account.is_active.is_(True),
    )
    valid_account_ids = set((await db.scalars(account_stmt)).all())
    if valid_account_ids != account_ids:
        raise ValidationError("Every journal line must use an active account in this tenant")

    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=user.tenant_id,
            on_date=payload.entry_date,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=payload.entry_date,
        reference=payload.reference,
        memo=payload.memo,
        status="draft",
        source_module="finance",
        source_document_type="manual_journal",
        idempotency_key=idempotency_key.strip() if idempotency_key else None,
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    for line in payload.lines:
        db.add(
            JournalLine(
                tenant_id=user.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=line.account_id,
                description=line.description,
                debit=line.debit or Decimal("0"),
                credit=line.credit or Decimal("0"),
            )
        )
    await db.flush()
    return await get_journal_entry(db, user, entry.id)


async def get_journal_entry(db: AsyncSession, user: User, entry_id) -> JournalEntry:
    stmt = (
        select(JournalEntry)
        .options(selectinload(JournalEntry.lines).selectinload(JournalLine.account))
        .where(JournalEntry.id == entry_id)
        .with_for_update()
    )
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(JournalEntry.tenant_id == user.tenant_id)
    entry = await db.scalar(stmt)
    if entry is None:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Journal entry not found")
    return entry


async def post_journal_entry(db: AsyncSession, user: User, entry: JournalEntry) -> JournalEntry:
    if entry.status == "posted":
        return entry
    await ensure_period_open(db, entry.tenant_id, entry.entry_date)
    _validate_lines(entry.lines)
    account_ids = {line.account_id for line in entry.lines}
    account_stmt = select(Account.id).where(
        Account.id.in_(account_ids),
        Account.tenant_id == entry.tenant_id,
        Account.is_active.is_(True),
    )
    valid_account_ids = set((await db.scalars(account_stmt)).all())
    if valid_account_ids != account_ids:
        raise ValidationError("Every journal line must use an active account in this tenant")
    entry.status = "posted"
    entry.posted_by_id = user.id
    entry.posted_at = datetime.now(timezone.utc)
    await db.flush()
    return entry


async def reverse_journal_entry(
    db: AsyncSession,
    user: User,
    entry: JournalEntry,
    payload: JournalReversalCreate,
) -> tuple[JournalEntry, bool]:
    entry_id = entry.id
    entry_tenant_id = entry.tenant_id
    user_tenant_id = user.tenant_id
    is_superuser = user.is_superuser
    if entry_tenant_id != user_tenant_id and not is_superuser:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Journal entry not found")
    if entry.reversal_of_id is not None:
        raise ConflictError("A reversal journal cannot itself be reversed")
    if entry.status != "posted":
        raise ValidationError("Only posted journal entries can be reversed")
    if not payload.reason.strip():
        raise ValidationError("A reversal reason is required")
    await ensure_period_open(db, entry.tenant_id, payload.reversal_date)

    existing_reversal = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.reversal_of_id == entry.id,
            JournalEntry.tenant_id == entry.tenant_id,
        )
    )
    if existing_reversal is not None:
        return existing_reversal, False

    _validate_lines(entry.lines)
    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=entry_tenant_id,
            on_date=payload.reversal_date,
            user=user,
        )
    reversal = JournalEntry(
        tenant_id=entry.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=payload.reversal_date,
        reference=f"REV:{entry.entry_number}",
        memo=f"Reversal of {entry.entry_number}: {payload.reason.strip()}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        reversal_of_id=entry.id,
    )
    db.add(reversal)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        reversal_stmt = (
            select(JournalEntry)
            .options(selectinload(JournalEntry.lines).selectinload(JournalLine.account))
            .where(
                JournalEntry.reversal_of_id == entry_id,
                JournalEntry.tenant_id == entry_tenant_id,
            )
        )
        if not is_superuser and user_tenant_id is not None:
            reversal_stmt = reversal_stmt.where(JournalEntry.tenant_id == user_tenant_id)
        existing_reversal = await db.scalar(reversal_stmt)
        if existing_reversal is None:
            raise ConflictError("Journal reversal conflicts with another ledger update") from exc
        return existing_reversal, False
    db.add_all(
        [
            JournalLine(
                tenant_id=entry.tenant_id,
                created_by_id=user.id,
                journal_entry_id=reversal.id,
                account_id=line.account_id,
                description=f"Reversal: {line.description}" if line.description else "Reversal",
                debit=line.credit,
                credit=line.debit,
            )
            for line in entry.lines
        ]
    )
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=reversal.id, user=user
    )
    return await get_journal_entry(db, user, reversal.id), True


async def _existing_posting(db: AsyncSession, tenant_id, reference: str) -> bool:
    stmt = select(JournalEntry.id).where(
        JournalEntry.reference == reference, JournalEntry.status == "posted"
    )
    if tenant_id:
        stmt = stmt.where(JournalEntry.tenant_id == tenant_id)
    return (await db.scalar(stmt)) is not None


async def create_invoice_from_proposal(
    db: AsyncSession,
    user: User,
    *,
    customer_id: Optional[UUID],
    issue_date: date,
    due_date: Optional[date],
    subtotal: Decimal,
    tax: Decimal,
    total: Decimal,
    currency: str,
    notes: Optional[str],
    reference: str,
) -> Invoice:
    invoice_number = await document_number(
            db,
            key="invoice",
            prefix="INV",
            tenant_id=user.tenant_id,
            on_date=issue_date,
            user=user,
        )
    invoice = Invoice(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        invoice_number=invoice_number,
        customer_id=customer_id,
        issue_date=issue_date,
        due_date=due_date,
        status="sent",
        subtotal=subtotal,
        tax=tax,
        total=total,
        currency=currency,
        notes=f"{notes or ''}\n{reference}".strip(),
    )
    db.add(invoice)
    await db.flush()
    await commit_number(
        db, invoice_number, document_type="Invoice", document_id=invoice.id, user=user
    )
    await post_invoice_journal(db, user, invoice)
    return invoice


async def post_invoice_journal(db: AsyncSession, user: User, invoice: Invoice) -> Optional[JournalEntry]:
    """Post AR debit / revenue credit for a customer invoice (idempotent)."""
    if invoice.total <= 0:
        return None
    reference = f"INV:{invoice.invoice_number}"
    if await _existing_posting(db, user.tenant_id, reference):
        return None
    await ensure_period_open(db, user.tenant_id, invoice.issue_date)
    tax_lines = list(
        (
            await db.scalars(
                select(InvoiceTaxLine).where(InvoiceTaxLine.invoice_id == invoice.id)
            )
        ).all()
    )
    if not tax_lines and await tenant_has_gst_setup(db, invoice.tenant_id):
        raise ValidationError("Classify every invoice line with a GST tax code before posting")
    taxable_amount = invoice.total - invoice.tax
    if tax_lines:
        line_taxable, line_tax = tax_line_totals(tax_lines)
        if line_taxable != taxable_amount or line_tax != invoice.tax:
            raise ValidationError("Invoice totals do not match its saved GST line snapshots")
        taxable_amount = line_taxable
    ar = await _require_account(db, user.tenant_id, ACCOUNTS_RECEIVABLE, "accounts receivable")
    revenue = await _require_account(db, user.tenant_id, SALES_REVENUE, "sales revenue")

    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=user.tenant_id,
            on_date=invoice.issue_date or date.today(),
            user=user,
        )
    entry = JournalEntry(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=invoice.issue_date or date.today(),
        reference=reference,
        memo=f"Sales invoice {invoice.invoice_number}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="sales",
        source_document_type="invoice",
        source_document_id=invoice.id,
        idempotency_key=f"sales_invoice:{invoice.id}:post",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    journal_lines = [
        JournalLine(
            tenant_id=user.tenant_id,
            journal_entry_id=entry.id,
            account_id=ar.id,
            description="Accounts receivable",
            debit=invoice.total,
            credit=Decimal("0"),
        ),
        JournalLine(
            tenant_id=user.tenant_id,
            journal_entry_id=entry.id,
            account_id=revenue.id,
            description="Sales revenue",
            debit=Decimal("0"),
            credit=taxable_amount if tax_lines else invoice.total,
        ),
    ]
    journal_lines.extend(
        await _tax_journal_lines(
            db,
            invoice.tenant_id,
            entry.id,
            tax_lines,
            output=True,
        )
    )
    db.add_all(journal_lines)
    await db.flush()
    return entry


async def post_vendor_invoice_journal(
    db: AsyncSession, user: User, invoice: VendorInvoice
) -> Optional[JournalEntry]:
    """Post inventory debit / accounts-payable credit for an approved vendor invoice."""
    if invoice.tenant_id != user.tenant_id and not user.is_superuser:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Vendor invoice not found")
    if invoice.status != "approved":
        raise ValidationError("Only an approved vendor invoice can be posted")
    total = (invoice.amount or Decimal("0")) + (invoice.tax_amount or Decimal("0"))
    if total <= 0:
        raise ValidationError("Vendor invoice total must be greater than zero")
    tenant_id = invoice.tenant_id
    reference = f"VINV:{invoice.invoice_number}"
    if await _existing_posting(db, tenant_id, reference):
        return None
    await ensure_period_open(db, tenant_id, invoice.issue_date)
    tax_lines = list(
        (
            await db.scalars(
                select(VendorInvoiceTaxLine).where(
                    VendorInvoiceTaxLine.invoice_id == invoice.id
                )
            )
        ).all()
    )
    if not tax_lines and await tenant_has_gst_setup(db, tenant_id):
        raise ValidationError("Classify every vendor invoice line with a GST tax code before approval")
    if tax_lines:
        line_taxable, line_tax = tax_line_totals(tax_lines)
        if line_taxable != invoice.amount or line_tax != invoice.tax_amount:
            raise ValidationError("Vendor invoice totals do not match its saved GST line snapshots")
    goods_receipts = list(
        (
            await db.scalars(
                select(GoodsReceipt)
                .where(
                    GoodsReceipt.purchase_order_id == invoice.purchase_order_id,
                    GoodsReceipt.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).all()
    )
    if not goods_receipts:
        raise ValidationError(
            "Vendor invoice cannot post until its goods receipts have been accrued"
        )
    receipts = list(
        (
            await db.scalars(
                select(GRNAccrual)
                .where(
                    GRNAccrual.goods_receipt_id.in_(
                        [receipt.id for receipt in goods_receipts]
                    )
                )
                .with_for_update()
            )
        ).all()
    )
    if len(receipts) != len(goods_receipts):
        raise ValidationError(
            "A goods receipt predates GRNI posting and requires reconciliation before invoice approval"
        )
    allocations = list(
        (
            await db.scalars(
                select(VendorInvoiceReceiptAllocation)
                .where(
                    VendorInvoiceReceiptAllocation.vendor_invoice_id == invoice.id,
                    VendorInvoiceReceiptAllocation.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).all()
    )
    if allocations:
        receipt_by_id = {receipt.id: receipt for receipt in receipts}
        allocation_ids = [allocation.grn_accrual_id for allocation in allocations]
        if len(set(allocation_ids)) != len(allocation_ids) or any(
            allocation_id not in receipt_by_id for allocation_id in allocation_ids
        ):
            raise ValidationError("Invoice allocations must reference this purchase order's GRN accruals")
        allocation_total = sum(
            (allocation.allocated_amount for allocation in allocations), Decimal("0")
        )
        if allocation_total != (invoice.amount or Decimal("0")):
            raise ValidationError("Invoice allocations must total the invoice taxable amount")
        for allocation in allocations:
            receipt = receipt_by_id[allocation.grn_accrual_id]
            cleared = receipt.cleared_amount or Decimal("0")
            if cleared + allocation.allocated_amount > receipt.accrued_amount:
                raise ConflictError("Invoice allocation exceeds the remaining GRN accrual")
        accrued_amount = allocation_total
    else:
        if any(
            receipt.cleared_by_invoice_id is not None
            or (receipt.cleared_amount or Decimal("0")) > 0
            for receipt in receipts
        ):
            raise ConflictError("Goods receipt accruals are already cleared by another invoice")
        accrued_amount = sum(
            (receipt.accrued_amount for receipt in receipts), Decimal("0")
        )
    if accrued_amount <= 0:
        raise ValidationError("Goods receipt accrual total must be greater than zero")

    inventory = await _require_account(db, tenant_id, INVENTORY, "inventory")
    payable = await _require_account(db, tenant_id, ACCOUNTS_PAYABLE, "accounts payable")
    grni = await _require_account(
        db, tenant_id, GOODS_RECEIVED_NOT_INVOICED, "goods received not invoiced"
    )

    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=tenant_id,
            on_date=invoice.issue_date,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=invoice.issue_date,
        reference=reference,
        memo=f"Vendor invoice {invoice.invoice_number}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="procurement",
        source_document_type="vendor_invoice",
        source_document_id=invoice.id,
        idempotency_key=f"vendor_invoice:{invoice.id}:post",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    recoverable_tax_lines = await _tax_journal_lines(
        db,
        tenant_id,
        entry.id,
        tax_lines,
        output=False,
    )
    recoverable_tax = sum((line.debit for line in recoverable_tax_lines), Decimal("0"))
    inventory_cost = invoice.amount + (invoice.tax_amount - recoverable_tax)
    grni_line = JournalLine(
        tenant_id=tenant_id,
        journal_entry_id=entry.id,
        account_id=grni.id,
        description="Clear goods received not invoiced",
        debit=accrued_amount,
        credit=Decimal("0"),
    )
    lines = [
        grni_line,
        JournalLine(
            tenant_id=tenant_id,
            journal_entry_id=entry.id,
            account_id=payable.id,
            description="Accounts payable",
            debit=Decimal("0"),
            credit=total,
        ),
        *recoverable_tax_lines,
    ]
    variance = inventory_cost - accrued_amount
    if variance > 0:
        lines.append(
            JournalLine(
                tenant_id=tenant_id,
                journal_entry_id=entry.id,
                account_id=inventory.id,
                description="Invoice amount and tax above GRNI accrual",
                debit=variance,
                credit=Decimal("0"),
            )
        )
    elif variance < 0:
        lines.append(
            JournalLine(
                tenant_id=tenant_id,
                journal_entry_id=entry.id,
                account_id=inventory.id,
                description="Invoice amount below GRNI accrual",
                debit=Decimal("0"),
                credit=-variance,
            )
        )
    db.add_all(lines)
    await db.flush()
    if allocations:
        receipt_by_id = {receipt.id: receipt for receipt in receipts}
        for allocation in allocations:
            receipt = receipt_by_id[allocation.grn_accrual_id]
            receipt.cleared_amount = (
                receipt.cleared_amount or Decimal("0")
            ) + allocation.allocated_amount
            if receipt.cleared_amount == receipt.accrued_amount:
                receipt.cleared_by_invoice_id = invoice.id
            allocation.journal_line_id = grni_line.id
    else:
        for receipt in receipts:
            receipt.cleared_amount = receipt.accrued_amount
            receipt.cleared_by_invoice_id = invoice.id
    await db.flush()
    return entry


async def post_goods_receipt_accrual(
    db: AsyncSession,
    user: User,
    receipt: GoodsReceipt,
) -> Optional[JournalEntry]:
    """Accrue received PO value to inventory and the GRNI control account."""
    tenant_id = receipt.tenant_id
    if receipt.journal_entry_id is not None:
        return await db.get(JournalEntry, receipt.journal_entry_id)
    existing_accrual = await db.scalar(
        select(GRNAccrual).where(GRNAccrual.goods_receipt_id == receipt.id)
    )
    if existing_accrual is not None:
        return await db.get(JournalEntry, existing_accrual.journal_entry_id)

    receipt_lines = list(
        (
            await db.execute(
                select(GoodsReceiptLine, POLine.unit_price)
                .join(POLine, POLine.id == GoodsReceiptLine.po_line_id)
                .where(GoodsReceiptLine.grn_id == receipt.id)
            )
        ).all()
    )
    accrued_amount = sum(
        (
            line.quantity_received * unit_price
            for line, unit_price in receipt_lines
        ),
        Decimal("0"),
    ).quantize(Decimal("0.01"))
    if accrued_amount <= 0:
        raise ValidationError("Goods receipt must have a positive received value")
    await ensure_period_open(db, tenant_id, receipt.received_date)
    inventory = await _require_account(db, tenant_id, INVENTORY, "inventory")
    grni = await _require_account(
        db, tenant_id, GOODS_RECEIVED_NOT_INVOICED, "goods received not invoiced"
    )
    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=tenant_id,
            on_date=receipt.received_date,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=receipt.received_date,
        reference=f"GRN:{receipt.grn_number}",
        memo=f"Goods receipt accrual {receipt.grn_number}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="procurement",
        source_document_type="goods_receipt",
        source_document_id=receipt.id,
        idempotency_key=f"goods_receipt:{receipt.id}:grni",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    db.add_all(
        [
            JournalLine(
                tenant_id=tenant_id,
                journal_entry_id=entry.id,
                account_id=inventory.id,
                description="Inventory received",
                debit=accrued_amount,
                credit=Decimal("0"),
            ),
            JournalLine(
                tenant_id=tenant_id,
                journal_entry_id=entry.id,
                account_id=grni.id,
                description="Goods received not invoiced",
                debit=Decimal("0"),
                credit=accrued_amount,
            ),
        ]
    )
    db.add(
        GRNAccrual(
            tenant_id=tenant_id,
            created_by_id=user.id,
            goods_receipt_id=receipt.id,
            journal_entry_id=entry.id,
            accrued_amount=accrued_amount,
        )
    )
    receipt.journal_entry_id = entry.id
    await db.flush()
    return entry


async def post_inventory_adjustment_journal(
    db: AsyncSession,
    user: User,
    stock_move: StockMove,
    *,
    entry_date: date,
) -> JournalEntry:
    """Post the GL impact of a signed inventory count adjustment."""
    if stock_move.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Inventory adjustment belongs to a different tenant")
    if stock_move.movement_type != "adjustment":
        raise ValidationError("Only inventory adjustments can use this posting workflow")
    if stock_move.journal_entry_id is not None:
        entry = await db.get(JournalEntry, stock_move.journal_entry_id)
        if entry is None:
            raise ValidationError("Inventory adjustment has a missing journal link")
        return entry

    reference = f"INVADJ:{stock_move.id}"
    existing = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.tenant_id == stock_move.tenant_id,
            JournalEntry.reference == reference,
            JournalEntry.status == "posted",
        )
    )
    if existing is not None:
        stock_move.journal_entry_id = existing.id
        stock_move.status = "posted"
        await db.flush()
        return existing

    amount = (abs(stock_move.quantity) * stock_move.unit_cost).quantize(Decimal("0.01"))
    if amount <= 0:
        raise ValidationError("Inventory adjustment value must be greater than zero")
    if amount >= Decimal("1000000000000"):
        raise ValidationError("Inventory adjustment value exceeds supported ledger precision")
    await ensure_period_open(db, stock_move.tenant_id, entry_date)
    inventory = await _require_account(db, stock_move.tenant_id, INVENTORY, "inventory")
    adjustment_expense = await _require_account(
        db,
        stock_move.tenant_id,
        INVENTORY_ADJUSTMENT_EXPENSE,
        "inventory adjustment expense",
    )
    if inventory.account_type != "asset":
        raise ValidationError("Inventory ledger account must be an asset account")
    if adjustment_expense.account_type != "expense":
        raise ValidationError("Inventory adjustment account must be an expense account")

    quantity_increase = stock_move.quantity > 0
    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=stock_move.tenant_id,
            on_date=entry_date,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=stock_move.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=reference,
        memo=f"Inventory adjustment: {stock_move.reason}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="inventory",
        source_document_type="stock_adjustment",
        source_document_id=stock_move.id,
        idempotency_key=f"stock_adjustment:{stock_move.id}:post",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    db.add_all(
        [
            JournalLine(
                tenant_id=stock_move.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=inventory.id,
                description="Inventory adjustment",
                debit=amount if quantity_increase else Decimal("0"),
                credit=Decimal("0") if quantity_increase else amount,
            ),
            JournalLine(
                tenant_id=stock_move.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=adjustment_expense.id,
                description="Inventory adjustment offset",
                debit=Decimal("0") if quantity_increase else amount,
                credit=amount if quantity_increase else Decimal("0"),
            ),
        ]
    )
    stock_move.journal_entry_id = entry.id
    stock_move.status = "posted"
    await db.flush()
    return entry


async def submit_finance_approval(
    db: AsyncSession,
    user: User,
    *,
    entity_type: str,
    entity_id: UUID,
    amount: Decimal,
    summary: str,
    tenant_id: Optional[UUID] = None,
) -> FinanceApproval:
    if entity_type not in {"journal_entry", "vendor_payment", "inventory_adjustment"}:
        raise ValidationError("Unsupported accounting approval type")
    if amount <= 0 or amount >= Decimal("1000000000000"):
        raise ValidationError("Approval amount must be positive and within ledger precision")
    approval = FinanceApproval(
        tenant_id=tenant_id or user.tenant_id,
        created_by_id=user.id,
        entity_type=entity_type,
        entity_id=entity_id,
        amount=amount.quantize(Decimal("0.01")),
        summary=summary[:255],
        requested_by_id=user.id,
        status="pending",
    )
    db.add(approval)
    await db.flush()
    return approval


async def post_vendor_payment_journal(
    db: AsyncSession,
    user: User,
    payment: VendorPayment,
) -> JournalEntry:
    if payment.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Vendor payment belongs to a different tenant")
    if payment.status == "posted" and payment.journal_entry_id is not None:
        entry = await db.get(JournalEntry, payment.journal_entry_id)
        if entry is None:
            raise ValidationError("Vendor payment has a missing journal link")
        return entry
    if payment.status != "pending_approval":
        raise ValidationError("Only a pending vendor payment can be approved")

    invoice = await db.scalar(
        select(VendorInvoice)
        .where(
            VendorInvoice.id == payment.vendor_invoice_id,
            VendorInvoice.tenant_id == payment.tenant_id,
        )
        .with_for_update()
    )
    if invoice is None or invoice.status not in {"approved", "partially_paid"}:
        raise ValidationError("Vendor invoice is no longer available for settlement")
    invoice_total = invoice.amount + invoice.tax_amount
    pending_total = await db.scalar(
        select(func.coalesce(func.sum(VendorPayment.amount), 0)).where(
            VendorPayment.vendor_invoice_id == invoice.id,
            VendorPayment.status == "pending_approval",
            VendorPayment.id != payment.id,
        )
    )
    if payment.amount > invoice_total - invoice.paid_amount - Decimal(pending_total or 0):
        raise ConflictError("Approved payments and pending requests exceed the invoice balance")
    await ensure_period_open(db, payment.tenant_id, payment.paid_on)
    if payment.method == "cash":
        settlement_account = await _require_account(db, payment.tenant_id, CASH, "cash")
    else:
        bank_account = await db.scalar(
            select(BankAccount).where(
                BankAccount.id == payment.bank_account_id,
                BankAccount.tenant_id == payment.tenant_id,
                BankAccount.is_active.is_(True),
            )
        )
        if bank_account is None or bank_account.ledger_account_id is None:
            raise ValidationError("Vendor payment bank account is no longer valid")
        settlement_account = await db.scalar(
            select(Account).where(
                Account.id == bank_account.ledger_account_id,
                Account.tenant_id == payment.tenant_id,
                Account.account_type == "asset",
                Account.is_active.is_(True),
            )
        )
        if settlement_account is None:
            raise ValidationError("Vendor payment bank mapping must be an active asset account")
    payable = await _require_account(db, payment.tenant_id, ACCOUNTS_PAYABLE, "accounts payable")
    invoice.paid_amount += payment.amount
    invoice.status = "paid" if invoice.paid_amount == invoice_total else "partially_paid"

    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=payment.tenant_id,
            on_date=payment.paid_on,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=payment.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=payment.paid_on,
        reference=f"VPAY:{payment.id}",
        memo=f"Payment for vendor invoice {invoice.invoice_number}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="finance",
        source_document_type="vendor_payment",
        source_document_id=payment.id,
        idempotency_key=f"vendor_payment:{payment.id}:post",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    db.add_all(
        [
            JournalLine(
                tenant_id=payment.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=payable.id,
                description=f"Accounts payable settled: {invoice.invoice_number}",
                debit=payment.amount,
                credit=Decimal("0"),
            ),
            JournalLine(
                tenant_id=payment.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=settlement_account.id,
                description=f"{payment.method.title()} vendor payment",
                debit=Decimal("0"),
                credit=payment.amount,
            ),
        ]
    )
    payment.status = "posted"
    payment.journal_entry_id = entry.id
    await db.flush()
    return entry


async def post_payroll_journal(
    db: AsyncSession,
    user: User,
    payroll_run,
    *,
    entry_date: date,
    gross: Decimal,
    pf: Decimal,
    esi: Decimal,
    tds: Decimal,
    net: Decimal,
    professional_tax: Decimal = Decimal("0"),
    employer_pf: Decimal = Decimal("0"),
    employer_esi: Decimal = Decimal("0"),
    gratuity: Decimal = Decimal("0"),
    bonus: Decimal = Decimal("0"),
) -> JournalEntry:
    """Accrue payroll expense and employee deductions to their payable accounts."""
    if payroll_run.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Payroll run belongs to a different tenant")
    if payroll_run.journal_entry_id is not None:
        entry = await db.get(JournalEntry, payroll_run.journal_entry_id)
        if entry is None:
            raise ValidationError("Payroll run has a missing journal link")
        return entry
    amounts = {
        "pf": pf,
        "esi": esi,
        "tds": tds,
        "professional_tax": professional_tax,
        "net": net,
    }
    employer_amounts = {
        "employer_pf": employer_pf,
        "employer_esi": employer_esi,
        "gratuity": gratuity,
        "bonus": bonus,
    }
    all_amounts = [gross, *amounts.values(), *employer_amounts.values()]
    if any(
        not amount.is_finite()
        or amount < 0
        or amount >= Decimal("1000000000000")
        or amount != amount.quantize(Decimal("0.01"))
        for amount in all_amounts
    ):
        raise ValidationError("Payroll amounts exceed supported ledger precision")
    if gross <= 0:
        raise ValidationError("Payroll totals must contain positive gross and non-negative payables")
    if sum(amounts.values(), Decimal("0")) != gross:
        raise ValidationError("Payroll gross must equal net pay plus all employee deductions")
    await ensure_period_open(db, payroll_run.tenant_id, entry_date)

    salary_account = await _require_account(
        db, payroll_run.tenant_id, SALARIES_EXPENSE, "salaries expense"
    )
    if salary_account.account_type != "expense":
        raise ValidationError("Salaries account (5200) must be an expense account")
    payable_amounts = {**amounts, **employer_amounts}
    accounts = {}
    for key, (code, label) in PAYROLL_LIABILITIES.items():
        if payable_amounts[key] == 0:
            continue
        account = await _require_account(db, payroll_run.tenant_id, code, label)
        if account.account_type != "liability":
            raise ValidationError(f"Payroll account ({code}) must be a liability account")
        accounts[key] = account

    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=payroll_run.tenant_id,
            on_date=entry_date,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=payroll_run.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=f"PAYROLL:{payroll_run.period}:{payroll_run.id}",
        memo=f"Payroll accrual for {payroll_run.period}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="hr",
        source_document_type="payroll_run",
        source_document_id=payroll_run.id,
        idempotency_key=f"payroll_run:{payroll_run.id}:post",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    lines = [
        JournalLine(
            tenant_id=payroll_run.tenant_id,
            created_by_id=user.id,
            journal_entry_id=entry.id,
            account_id=salary_account.id,
            description=f"Gross salaries for {payroll_run.period}",
            debit=gross,
            credit=Decimal("0"),
        )
    ]
    for key, amount in employer_amounts.items():
        if amount == 0:
            continue
        lines.append(
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=salary_account.id,
                description=f"Employer {key.replace('_', ' ')} expense for {payroll_run.period}",
                debit=amount,
                credit=Decimal("0"),
            )
        )
    for key, amount in payable_amounts.items():
        if amount == 0:
            continue
        lines.append(
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=accounts[key].id,
                description=(
                    "Net salaries payable" if key == "net" else f"{key.replace('_', ' ').title()} payable"
                ),
                debit=Decimal("0"),
                credit=amount,
            )
        )
    db.add_all(lines)
    payroll_run.journal_entry_id = entry.id
    await db.flush()
    return entry


async def post_payroll_payment_journal(
    db: AsyncSession,
    user: User,
    payroll_run,
    *,
    entry_date: date,
    amount: Decimal,
    payment_reference: str,
    source_document_id: UUID | None = None,
    source_document_type: str = "payroll_payment",
    idempotency_key: str | None = None,
    reference: str | None = None,
    memo: str | None = None,
    update_run: bool = True,
) -> JournalEntry:
    if payroll_run.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Payroll run belongs to a different tenant")
    idempotency_key = idempotency_key or f"payroll_run:{payroll_run.id}:pay:{payment_reference}"
    existing = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.tenant_id == payroll_run.tenant_id,
            JournalEntry.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValidationError("Payroll payment amount is invalid")
    await ensure_period_open(db, payroll_run.tenant_id, entry_date)
    net_account = await _require_account(db, payroll_run.tenant_id, "2240", "net salaries payable")
    cash_account = await _require_account(db, payroll_run.tenant_id, CASH, "cash")
    number = await document_number(
        db,
        key="journal_entry",
        prefix="JE",
        tenant_id=payroll_run.tenant_id,
        on_date=entry_date,
        user=user,
    )
    entry = JournalEntry(
        tenant_id=payroll_run.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=reference or f"PAYROLL-PAYMENT:{payroll_run.period}:{payment_reference}",
        memo=memo or f"Payroll payment for {payroll_run.period}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="hr",
        source_document_type=source_document_type,
        source_document_id=source_document_id or payroll_run.id,
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()
    await commit_number(db, number, document_type="JournalEntry", document_id=entry.id, user=user)
    db.add_all(
        [
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=net_account.id,
                description=f"Net salary payment for {payroll_run.period}",
                debit=amount,
                credit=Decimal("0"),
            ),
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=cash_account.id,
                description=f"Net salary bank payment {payment_reference}",
                debit=Decimal("0"),
                credit=amount,
            ),
        ]
    )
    if update_run:
        payroll_run.payment_batch_id = payment_reference
    await db.flush()
    return entry


async def post_payroll_adjustment_journal(
    db: AsyncSession,
    user: User,
    payroll_run,
    payslip,
    *,
    entry_date: date,
    amount: Decimal,
    reason: str,
    idempotency_key: str,
    source_document_id: UUID | None = None,
) -> JournalEntry:
    if payroll_run.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Payroll run belongs to a different tenant")
    existing = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.tenant_id == payroll_run.tenant_id,
            JournalEntry.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing
    if (
        not amount.is_finite()
        or amount == 0
        or abs(amount) >= Decimal("1000000000000")
        or amount != amount.quantize(Decimal("0.01"))
    ):
        raise ValidationError("Payroll adjustment amount is invalid")
    await ensure_period_open(db, payroll_run.tenant_id, entry_date)
    salary_account = await _require_account(
        db, payroll_run.tenant_id, SALARIES_EXPENSE, "salaries expense"
    )
    net_account = await _require_account(db, payroll_run.tenant_id, "2240", "net salaries payable")
    number = await document_number(
        db,
        key="journal_entry",
        prefix="JE",
        tenant_id=payroll_run.tenant_id,
        on_date=entry_date,
        user=user,
    )
    entry = JournalEntry(
        tenant_id=payroll_run.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=f"PAYROLL-ADJUSTMENT:{payroll_run.period}:{payslip.payslip_number}",
        memo=f"Payroll correction for {payroll_run.period}: {reason}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="hr",
        source_document_type="payroll_adjustment",
        source_document_id=source_document_id or payslip.id,
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()
    await commit_number(db, number, document_type="JournalEntry", document_id=entry.id, user=user)
    absolute = abs(amount)
    if amount > 0:
        lines = [
            (salary_account.id, f"Correction expense: {reason}", absolute, Decimal("0")),
            (net_account.id, f"Correction payable: {reason}", Decimal("0"), absolute),
        ]
    else:
        lines = [
            (net_account.id, f"Correction payable reversal: {reason}", absolute, Decimal("0")),
            (salary_account.id, f"Correction expense reversal: {reason}", Decimal("0"), absolute),
        ]
    db.add_all(
        [
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=account_id,
                description=description,
                debit=debit,
                credit=credit,
            )
            for account_id, description, debit, credit in lines
        ]
    )
    await db.flush()
    return entry


def _payslip_journal_amounts(payslip) -> tuple[Decimal, dict[str, Decimal]]:
    employer = payslip.employer_contributions_json or {}
    employee = payslip.employee_deductions_json or {}
    employee_pf = Decimal(payslip.pf or 0)
    employee_esi = Decimal(payslip.esi or 0)
    employee_tds = Decimal(payslip.tds or 0)
    employee_other = Decimal(payslip.other_deductions or 0)
    employer_pf = Decimal(employer.get("employer_pf_eps", 0)) + Decimal(
        employer.get("employer_pf_epf", 0)
    )
    employer_esi = Decimal(employer.get("employer_esi", 0))
    gratuity = Decimal(employer.get("gratuity", 0))
    bonus = Decimal(employer.get("bonus", 0))
    if not employer_pf and employee.get("employer_pf_eps") is not None:
        employer_pf = Decimal(employee.get("employer_pf_eps", 0))
    gross = Decimal(payslip.gross or 0)
    net = Decimal(payslip.net_payable or 0)
    liabilities = {
        "pf": employee_pf,
        "esi": employee_esi,
        "tds": employee_tds,
        "professional_tax": employee_other,
        "net": net,
        "employer_pf": employer_pf,
        "employer_esi": employer_esi,
        "gratuity": gratuity,
        "bonus": bonus,
    }
    return gross, liabilities


async def _payslip_accrual_entry(
    db: AsyncSession,
    user: User,
    payroll_run,
    payslip,
    *,
    entry_date: date,
    idempotency_key: str,
    reference: str,
    memo: str,
    source_document_type: str = "payslip",
    reverse: bool = False,
) -> JournalEntry:
    if payroll_run.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Payroll run belongs to a different tenant")
    existing = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.tenant_id == payroll_run.tenant_id,
            JournalEntry.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing
    gross, liabilities = _payslip_journal_amounts(payslip)
    if gross < 0 or Decimal(payslip.net_payable or 0) < 0 or any(v < 0 for v in liabilities.values()):
        raise ValidationError("Payslip journal amounts must be non-negative")
    await ensure_period_open(db, payroll_run.tenant_id, entry_date)
    salary_account = await _require_account(
        db, payroll_run.tenant_id, SALARIES_EXPENSE, "salaries expense"
    )
    accounts = {}
    for key, amount in liabilities.items():
        if amount == 0:
            continue
        code, label = PAYROLL_LIABILITIES[key]
        accounts[key] = await _require_account(db, payroll_run.tenant_id, code, label)
    number = await document_number(
        db,
        key="journal_entry",
        prefix="JE",
        tenant_id=payroll_run.tenant_id,
        on_date=entry_date,
        user=user,
    )
    entry = JournalEntry(
        tenant_id=payroll_run.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=reference[:120],
        memo=memo,
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="hr",
        source_document_type=source_document_type,
        source_document_id=payslip.id,
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()
    await commit_number(db, number, document_type="JournalEntry", document_id=entry.id, user=user)
    lines = []
    employer_total = sum(
        (
            liabilities[key]
            for key in ("employer_pf", "employer_esi", "gratuity", "bonus")
        ),
        Decimal("0"),
    )
    if not reverse:
        lines.append(
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=salary_account.id,
                description=f"Salary expense {payslip.payslip_number}",
                debit=gross + employer_total,
                credit=Decimal("0"),
            )
        )
        for key, amount in liabilities.items():
            if amount == 0:
                continue
            lines.append(
                JournalLine(
                    tenant_id=payroll_run.tenant_id,
                    created_by_id=user.id,
                    journal_entry_id=entry.id,
                    account_id=accounts[key].id,
                    description=(
                        "Net salaries payable" if key == "net" else f"{key.replace('_', ' ')} payable"
                    ),
                    debit=Decimal("0"),
                    credit=amount,
                )
            )
    else:
        for key, amount in liabilities.items():
            if amount == 0:
                continue
            lines.append(
                JournalLine(
                    tenant_id=payroll_run.tenant_id,
                    created_by_id=user.id,
                    journal_entry_id=entry.id,
                    account_id=accounts[key].id,
                    description=(
                        "Net salaries payable reversal"
                        if key == "net"
                        else f"{key.replace('_', ' ')} payable reversal"
                    ),
                    debit=amount,
                    credit=Decimal("0"),
                )
            )
        lines.append(
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=salary_account.id,
                description=f"Salary expense reversal {payslip.payslip_number}",
                debit=Decimal("0"),
                credit=gross + employer_total,
            )
        )
    db.add_all(lines)
    await db.flush()
    return entry


async def post_payslip_accrual_journal(
    db: AsyncSession, user: User, payroll_run, payslip, *, entry_date: date
) -> JournalEntry:
    return await _payslip_accrual_entry(
        db,
        user,
        payroll_run,
        payslip,
        entry_date=entry_date,
        idempotency_key=f"payslip_accrual:{payslip.id}",
        reference=f"PAYSLIP:{payroll_run.period}:{payslip.payslip_number}",
        memo=f"Payslip accrual for {payroll_run.period} ({payslip.payslip_number})",
    )


async def post_payslip_reversal_journal(
    db: AsyncSession,
    user: User,
    payroll_run,
    payslip,
    *,
    entry_date: date,
    reason: str,
    key_suffix: str,
) -> JournalEntry:
    return await _payslip_accrual_entry(
        db,
        user,
        payroll_run,
        payslip,
        entry_date=entry_date,
        idempotency_key=f"payslip_reversal:{payslip.id}:{key_suffix}",
        reference=f"PAYSLIP-REVERSAL:{payroll_run.period}:{payslip.payslip_number}",
        memo=f"Payslip reversal for {payroll_run.period}: {reason}",
        source_document_type="payslip_reversal",
        reverse=True,
    )


async def reverse_payroll_payment_journal(
    db: AsyncSession,
    user: User,
    payroll_run,
    payslip,
    *,
    entry_date: date,
    amount: Decimal,
    payment_reference: str,
    key_suffix: str,
) -> JournalEntry:
    if payroll_run.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Payroll run belongs to a different tenant")
    idempotency_key = f"payslip_payment_reversal:{payslip.id}:{key_suffix}"
    existing = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.tenant_id == payroll_run.tenant_id,
            JournalEntry.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValidationError("Payment reversal amount is invalid")
    await ensure_period_open(db, payroll_run.tenant_id, entry_date)
    net_account = await _require_account(db, payroll_run.tenant_id, "2240", "net salaries payable")
    cash_account = await _require_account(db, payroll_run.tenant_id, CASH, "cash")
    number = await document_number(
        db,
        key="journal_entry",
        prefix="JE",
        tenant_id=payroll_run.tenant_id,
        on_date=entry_date,
        user=user,
    )
    entry = JournalEntry(
        tenant_id=payroll_run.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=f"PAYROLL-PAYMENT-REVERSAL:{payroll_run.period}:{payslip.payslip_number}",
        memo=f"Payroll payment reversal {payment_reference}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="hr",
        source_document_type="payroll_payment_reversal",
        source_document_id=payroll_run.id,
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()
    await commit_number(db, number, document_type="JournalEntry", document_id=entry.id, user=user)
    db.add_all(
        [
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=cash_account.id,
                description=f"Payroll payment reversal {payment_reference}",
                debit=amount,
                credit=Decimal("0"),
            ),
            JournalLine(
                tenant_id=payroll_run.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=net_account.id,
                description=f"Net salaries payable restoration {payslip.payslip_number}",
                debit=Decimal("0"),
                credit=amount,
            ),
        ]
    )
    await db.flush()
    return entry


async def post_statutory_challan_journal(
    db: AsyncSession,
    user: User,
    challan,
    *,
    entry_date: date,
    liability_account_code: str,
    payment_reference: str,
    liability_components: dict[str, Decimal] | None = None,
) -> JournalEntry:
    if challan.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Statutory challan belongs to a different tenant")
    amount = Decimal(challan.amount or 0)
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValidationError("Challan payment amount is invalid")
    reference = (payment_reference or "").strip()
    if not reference:
        raise ValidationError("Statutory challan payment reference is required")
    idempotency_key = f"statutory_challan:{challan.id}:pay:{reference}"
    existing = await db.scalar(
        select(JournalEntry).where(
            JournalEntry.tenant_id == challan.tenant_id,
            JournalEntry.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing
    await ensure_period_open(db, challan.tenant_id, entry_date)
    liability_lines: list[tuple[Account, Decimal, str]] = []
    if liability_components:
        normalized: dict[str, Decimal] = {}
        for component, value in liability_components.items():
            component_amount = Decimal(value or 0)
            if component_amount < 0 or component_amount != component_amount.quantize(Decimal("0.01")):
                raise ValidationError("Statutory liability component amount is invalid")
            if component_amount == 0:
                continue
            if component not in PAYROLL_LIABILITIES:
                raise ValidationError(f"Unsupported statutory liability component: {component}")
            normalized[component] = normalized.get(component, Decimal("0")) + component_amount
        if sum(normalized.values(), Decimal("0")) != amount:
            raise ValidationError("Statutory liability components must equal the challan amount")
        for component, component_amount in normalized.items():
            code, label = PAYROLL_LIABILITIES[component]
            account = await _require_account(db, challan.tenant_id, code, label)
            if account.account_type != "liability":
                raise ValidationError(f"Statutory account ({code}) must be a liability account")
            liability_lines.append(
                (
                    account,
                    component_amount,
                    f"{component.replace('_', ' ').title()} liability settlement",
                )
            )
    else:
        if liability_account_code not in PAYROLL_LIABILITIES:
            raise ValidationError(
                f"No statutory liability account configured for {challan.rule_type}"
            )
        code, label = PAYROLL_LIABILITIES[liability_account_code]
        liability = await _require_account(db, challan.tenant_id, code, label)
        if liability.account_type != "liability":
            raise ValidationError(f"Statutory account ({code}) must be a liability account")
        liability_lines.append(
            (liability, amount, f"{challan.rule_type.upper()} liability settlement")
        )
    cash = await _require_account(db, challan.tenant_id, CASH, "cash")
    number = await document_number(
        db,
        key="journal_entry",
        prefix="JE",
        tenant_id=challan.tenant_id,
        on_date=entry_date,
        user=user,
    )
    entry = JournalEntry(
        tenant_id=challan.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=entry_date,
        reference=f"STATUTORY-PAYMENT:{challan.rule_type}:{challan.period}:{reference}",
        memo=f"Statutory challan payment {challan.rule_type} {challan.period}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="hr",
        source_document_type="statutory_challan",
        source_document_id=challan.id,
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()
    await commit_number(db, number, document_type="JournalEntry", document_id=entry.id, user=user)
    lines = [
        JournalLine(
            tenant_id=challan.tenant_id,
            created_by_id=user.id,
            journal_entry_id=entry.id,
            account_id=account.id,
            description=description,
            debit=component_amount,
            credit=Decimal("0"),
        )
        for account, component_amount, description in liability_lines
    ]
    lines.append(
        JournalLine(
            tenant_id=challan.tenant_id,
            created_by_id=user.id,
            journal_entry_id=entry.id,
            account_id=cash.id,
            description=f"Statutory challan payment {reference}",
            debit=Decimal("0"),
            credit=amount,
        )
    )
    db.add_all(lines)
    await db.flush()
    return entry


async def create_payment(
    db: AsyncSession,
    user: User,
    invoice: Invoice,
    payload: PaymentCreate,
    *,
    idempotency_key: str,
) -> tuple[Payment, bool]:
    idempotency_key = idempotency_key.strip()
    if len(idempotency_key) < 8 or len(idempotency_key) > 128:
        raise ValidationError("Idempotency-Key must be between 8 and 128 characters")

    existing = await db.scalar(
        select(Payment).where(
            Payment.tenant_id == user.tenant_id,
            Payment.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if not payment_matches_request(existing, invoice.id, payload):
            raise ConflictError("Idempotency-Key was already used for a different payment")
        return existing, False

    if invoice.status not in {"sent", "partially_paid", "overdue"}:
        raise ValidationError("Payments can only be recorded against a posted, unpaid invoice")
    outstanding = invoice.total - invoice.amount_paid
    if payload.amount > outstanding:
        raise ValidationError(f"Payment exceeds outstanding balance of {outstanding}")
    if payload.amount != payload.amount.quantize(Decimal("0.01")):
        raise ValidationError("Payment amount cannot have more than two decimal places")
    if payload.amount >= Decimal("1000000000000"):
        raise ValidationError("Payment amount exceeds the supported precision")
    await ensure_period_open(db, user.tenant_id, payload.paid_on)

    if payload.method == "cash":
        if payload.bank_account_id is not None:
            raise ValidationError("Cash payments cannot be assigned to a bank account")
        settlement_account = await _require_account(
            db, user.tenant_id, CASH, "cash"
        )
    else:
        if payload.bank_account_id is None:
            raise ValidationError("Select the bank account that received this payment")
        bank_account = await db.scalar(
            select(BankAccount).where(
                BankAccount.id == payload.bank_account_id,
                BankAccount.tenant_id == user.tenant_id,
                BankAccount.is_active.is_(True),
            )
        )
        if bank_account is None:
            raise ValidationError("Bank account must be active and belong to this tenant")
        if bank_account.currency != invoice.currency:
            raise ValidationError("Bank account currency must match the invoice currency")
        if bank_account.ledger_account_id is None:
            raise ValidationError("Map the bank account to an active GL account before posting")
        settlement_account = await db.scalar(
            select(Account).where(
                Account.id == bank_account.ledger_account_id,
                Account.tenant_id == user.tenant_id,
                Account.account_type == "asset",
                Account.is_active.is_(True),
            )
        )
        if settlement_account is None:
            raise ValidationError("Bank account GL mapping must be an active asset account")

    payment = Payment(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        invoice_id=invoice.id,
        idempotency_key=idempotency_key,
        bank_account_id=payload.bank_account_id,
        amount=payload.amount,
        method=payload.method,
        paid_on=payload.paid_on,
        reference=payload.reference,
        notes=payload.notes,
    )
    db.add(payment)
    await db.flush()
    invoice.amount_paid = invoice.amount_paid + payload.amount
    invoice.status = "paid" if invoice.amount_paid == invoice.total else "partially_paid"

    ar = await _require_account(db, user.tenant_id, ACCOUNTS_RECEIVABLE, "accounts receivable")
    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=user.tenant_id,
            on_date=payload.paid_on,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=user.tenant_id,
        entry_number=number,
        entry_date=payload.paid_on,
        reference=f"PAY:{payment.id}",
        memo=f"Payment for invoice {invoice.invoice_number}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="finance",
        source_document_type="customer_payment",
        source_document_id=payment.id,
        idempotency_key=f"customer_payment:{payment.id}:post",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    db.add_all(
        [
            JournalLine(
                tenant_id=user.tenant_id,
                journal_entry_id=entry.id,
                account_id=settlement_account.id,
                description=f"{payload.method.title()} payment received",
                debit=payload.amount,
                credit=Decimal("0"),
            ),
            JournalLine(
                tenant_id=user.tenant_id,
                journal_entry_id=entry.id,
                account_id=ar.id,
                description="Accounts receivable settled",
                debit=Decimal("0"),
                credit=payload.amount,
            ),
        ]
    )
    await db.flush()
    payment.journal_entry_id = entry.id
    await db.flush()
    await publish(
        "invoice.paid",
        {
            "invoice_id": str(invoice.id),
            "payment_id": str(payment.id),
            "tenant_id": str(user.tenant_id) if user.tenant_id else None,
            "amount": str(payload.amount),
            "paid_at": payload.paid_on.isoformat() if hasattr(payload.paid_on, "isoformat") else str(payload.paid_on),
            "invoice_status": invoice.status,
        },
    )
    return payment, True


async def create_vendor_payment(
    db: AsyncSession,
    user: User,
    invoice: VendorInvoice,
    payload,
    *,
    idempotency_key: str,
) -> tuple[VendorPayment, bool]:
    idempotency_key = idempotency_key.strip()
    if len(idempotency_key) < 8 or len(idempotency_key) > 128:
        raise ValidationError("Idempotency-Key must be between 8 and 128 characters")

    existing = await db.scalar(
        select(VendorPayment).where(
            VendorPayment.tenant_id == invoice.tenant_id,
            VendorPayment.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if not vendor_payment_matches_request(existing, invoice.id, payload):
            raise ConflictError("Idempotency-Key was already used for a different payment")
        return existing, False

    if invoice.status not in {"approved", "partially_paid"}:
        raise ValidationError("Only approved, unpaid vendor invoices can be settled")
    reference = f"VINV:{invoice.invoice_number}"
    if not await _existing_posting(db, invoice.tenant_id, reference):
        raise ValidationError("Vendor invoice must be posted to accounts payable before settlement")
    invoice_total = invoice.amount + invoice.tax_amount
    pending_total = await db.scalar(
        select(func.coalesce(func.sum(VendorPayment.amount), 0)).where(
            VendorPayment.vendor_invoice_id == invoice.id,
            VendorPayment.status == "pending_approval",
        )
    )
    outstanding = invoice_total - invoice.paid_amount - Decimal(pending_total or 0)
    if payload.amount > outstanding:
        raise ValidationError(f"Payment exceeds outstanding balance of {outstanding}")
    if payload.amount != payload.amount.quantize(Decimal("0.01")):
        raise ValidationError("Payment amount cannot have more than two decimal places")
    if payload.amount >= Decimal("1000000000000"):
        raise ValidationError("Payment amount exceeds the supported precision")

    tenant_id = invoice.tenant_id
    if payload.paid_on < invoice.issue_date:
        raise ValidationError("Payment date cannot be before the vendor invoice date")
    await ensure_period_open(db, tenant_id, payload.paid_on)
    if payload.method == "cash":
        if payload.bank_account_id is not None:
            raise ValidationError("Cash payments cannot be assigned to a bank account")
        settlement_account = await _require_account(db, tenant_id, CASH, "cash")
    else:
        if payload.bank_account_id is None:
            raise ValidationError("Select the bank account used for this payment")
        bank_account = await db.scalar(
            select(BankAccount).where(
                BankAccount.id == payload.bank_account_id,
                BankAccount.tenant_id == tenant_id,
                BankAccount.is_active.is_(True),
            )
        )
        if bank_account is None:
            raise ValidationError("Bank account must be active and belong to this tenant")
        if bank_account.ledger_account_id is None:
            raise ValidationError("Map the bank account to an active GL account before posting")
        settlement_account = await db.scalar(
            select(Account).where(
                Account.id == bank_account.ledger_account_id,
                Account.tenant_id == tenant_id,
                Account.account_type == "asset",
                Account.is_active.is_(True),
            )
        )
        if settlement_account is None:
            raise ValidationError("Bank account GL mapping must be an active asset account")

    payment = VendorPayment(
        tenant_id=tenant_id,
        created_by_id=user.id,
        vendor_invoice_id=invoice.id,
        idempotency_key=idempotency_key,
        bank_account_id=payload.bank_account_id,
        amount=payload.amount,
        method=payload.method,
        paid_on=payload.paid_on,
        reference=payload.reference,
        notes=payload.notes,
        status="pending_approval",
    )
    db.add(payment)
    await db.flush()
    return payment, True


def vendor_payment_matches_request(payment, invoice_id: UUID, payload) -> bool:
    return (
        payment.vendor_invoice_id == invoice_id
        and payment.amount == payload.amount
        and payment.method == payload.method
        and payment.paid_on == payload.paid_on
        and payment.bank_account_id == payload.bank_account_id
        and payment.reference == payload.reference
        and payment.notes == payload.notes
    )


def payment_matches_request(payment: Payment, invoice_id: UUID, payload: PaymentCreate) -> bool:
    return (
        payment.invoice_id == invoice_id
        and payment.amount == payload.amount
        and payment.method == payload.method
        and payment.paid_on == payload.paid_on
        and payment.bank_account_id == payload.bank_account_id
        and payment.reference == payload.reference
        and payment.notes == payload.notes
    )


async def trial_balance(db: AsyncSession, user: User) -> list[TrialBalanceRow]:
    debit_expr = func.coalesce(
        func.sum(case((JournalEntry.status == "posted", JournalLine.debit), else_=0)), 0
    )
    credit_expr = func.coalesce(
        func.sum(case((JournalEntry.status == "posted", JournalLine.credit), else_=0)), 0
    )
    stmt = (
        select(
            Account.id,
            Account.code,
            Account.name,
            Account.account_type,
            debit_expr.label("debit"),
            credit_expr.label("credit"),
        )
        .outerjoin(JournalLine, JournalLine.account_id == Account.id)
        .outerjoin(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
        .where(Account.is_active.is_(True))
        .group_by(Account.id, Account.code, Account.name, Account.account_type)
        .order_by(Account.code)
    )
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(Account.tenant_id == user.tenant_id)
    rows = (await db.execute(stmt)).all()
    result = []
    for row in rows:
        debit = Decimal(str(row.debit or 0))
        credit = Decimal(str(row.credit or 0))
        result.append(
            TrialBalanceRow(
                account_id=row.id,
                code=row.code,
                name=row.name,
                account_type=row.account_type,
                debit=debit,
                credit=credit,
                balance=debit - credit,
            )
        )
    return result


def _aging_buckets(rows: list[tuple[Optional[date], Decimal]], *, today: date) -> list[dict]:
    buckets = [
        ("Not yet due", 0, None),
        ("1-30 days", 1, 30),
        ("31-60 days", 31, 60),
        ("61-90 days", 61, 90),
        ("Over 90 days", 91, None),
    ]
    result = []
    for label, minimum, maximum in buckets:
        matching = []
        for due_date, amount in rows:
            if amount <= 0:
                continue
            if due_date is None:
                days_overdue = 0
            else:
                days_overdue = max(0, (today - due_date).days)
            if minimum == 0:
                include = due_date is None or due_date >= today
            elif maximum is None:
                include = days_overdue >= minimum
            else:
                include = minimum <= days_overdue <= maximum
            if include:
                matching.append(amount)
        result.append({
            "label": label,
            "total": sum(matching, Decimal("0")),
            "count": len(matching),
        })
    return result


async def aging_report(db: AsyncSession, user: User):
    ar_rows = await receivables(db, user)
    ar = [(row.due_date, row.outstanding) for row in ar_rows]

    stmt = select(
        VendorInvoice,
        func.coalesce(func.sum(VendorPayment.amount), 0).label("pending_amount"),
    ).outerjoin(
        VendorPayment,
        (VendorPayment.vendor_invoice_id == VendorInvoice.id)
        & (VendorPayment.status == "pending_approval"),
    ).where(
        VendorInvoice.is_active.is_(True),
        VendorInvoice.status.in_(("approved", "partially_paid")),
    ).group_by(VendorInvoice.id)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(VendorInvoice.tenant_id == user.tenant_id)
    vendor_rows = list((await db.execute(stmt)).all())
    ap = []
    for invoice, pending_amount in vendor_rows:
        outstanding = invoice.amount + invoice.tax_amount - invoice.paid_amount - Decimal(str(pending_amount or 0))
        if outstanding > 0:
            ap.append((invoice.due_date, outstanding))

    return {
        "receivables": _aging_buckets(ar, today=date.today()),
        "payables": _aging_buckets(ap, today=date.today()),
    }


async def accounting_exceptions(db: AsyncSession, user: User) -> dict:
    def scope(stmt, model):
        if not user.is_superuser and user.tenant_id:
            return stmt.where(model.tenant_id == user.tenant_id)
        return stmt

    draft_journals = int(await db.scalar(scope(
        select(func.count()).select_from(JournalEntry).where(JournalEntry.status == "draft"),
        JournalEntry,
    )) or 0)
    pending_approvals = int(await db.scalar(scope(
        select(func.count()).select_from(FinanceApproval).where(FinanceApproval.status == "pending"),
        FinanceApproval,
    )) or 0)
    unmatched_bank_transactions = int(await db.scalar(scope(
        select(func.count()).select_from(BankTransaction).where(
            BankTransaction.reconciled.is_(False),
            BankTransaction.is_active.is_(True),
        ),
        BankTransaction,
    )) or 0)
    open_grni_receipts = int(await db.scalar(scope(
        select(func.count()).select_from(GRNAccrual).where(
            GRNAccrual.accrued_amount - func.coalesce(GRNAccrual.cleared_amount, 0) > 0
        ),
        GRNAccrual,
    )) or 0)

    ar_rows = await receivables(db, user)
    overdue_receivables = sum(1 for row in ar_rows if row.days_overdue > 0)

    ap_stmt = select(VendorInvoice).where(
        VendorInvoice.is_active.is_(True),
        VendorInvoice.status.in_(("approved", "partially_paid")),
        VendorInvoice.due_date.is_not(None),
        VendorInvoice.due_date < date.today(),
    )
    if not user.is_superuser and user.tenant_id:
        ap_stmt = ap_stmt.where(VendorInvoice.tenant_id == user.tenant_id)
    invoices = list((await db.scalars(ap_stmt)).all())
    overdue_payables = 0
    for invoice in invoices:
        pending = await db.scalar(select(func.coalesce(func.sum(VendorPayment.amount), 0)).where(
            VendorPayment.vendor_invoice_id == invoice.id,
            VendorPayment.status == "pending_approval",
        ))
        outstanding = invoice.amount + invoice.tax_amount - invoice.paid_amount - Decimal(str(pending or 0))
        if outstanding > 0:
            overdue_payables += 1

    return {
        "draft_journals": draft_journals,
        "pending_approvals": pending_approvals,
        "overdue_receivables": overdue_receivables,
        "overdue_payables": overdue_payables,
        "unmatched_bank_transactions": unmatched_bank_transactions,
        "open_grni_receipts": open_grni_receipts,
    }


async def receivables(db: AsyncSession, user: User) -> list[ReceivableRow]:
    stmt = select(Invoice).where(
        Invoice.is_active.is_(True),
        Invoice.status.in_(("sent", "partially_paid", "overdue")),
    )
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(Invoice.tenant_id == user.tenant_id)
    invoices = list((await db.scalars(stmt.order_by(Invoice.issue_date))).all())
    today = date.today()
    rows = []
    for invoice in invoices:
        outstanding = invoice.total - invoice.amount_paid
        if outstanding <= 0:
            continue
        days_overdue = 0
        if invoice.due_date and invoice.due_date < today:
            days_overdue = (today - invoice.due_date).days
        rows.append(
            ReceivableRow(
                invoice_id=invoice.id,
                invoice_number=invoice.invoice_number,
                customer_id=invoice.customer_id,
                issue_date=invoice.issue_date,
                due_date=invoice.due_date,
                total=invoice.total,
                amount_paid=invoice.amount_paid,
                outstanding=outstanding,
                days_overdue=days_overdue,
            )
        )
    return rows


async def _asset_gl_account(
    db: AsyncSession,
    tenant_id: UUID,
    account_id: UUID,
    expected_type: str,
    label: str,
) -> Account:
    account = await db.scalar(
        select(Account).where(
            Account.id == account_id,
            Account.tenant_id == tenant_id,
            Account.is_active.is_(True),
            Account.account_type == expected_type,
        )
    )
    if account is None:
        raise ValidationError(
            f"{label} must be an active same-tenant {expected_type} account"
        )
    return account


async def create_fixed_asset(
    db: AsyncSession, user: User, payload: FixedAssetCreate
) -> FixedAsset:
    if user.tenant_id is None:
        raise ValidationError("A tenant is required to manage fixed assets")
    if payload.in_service_date < payload.acquisition_date:
        raise ValidationError("In-service date cannot be before acquisition date")
    if payload.residual_value > payload.cost:
        raise ValidationError("Residual value cannot exceed asset cost")
    for account_id, expected_type, label in (
        (payload.asset_account_id, "asset", "Asset ledger"),
        (
            payload.accumulated_depreciation_account_id,
            "asset",
            "Accumulated depreciation ledger",
        ),
        (
            payload.depreciation_expense_account_id,
            "expense",
            "Depreciation expense ledger",
        ),
    ):
        await _asset_gl_account(
            db, user.tenant_id, account_id, expected_type, label
        )
    asset = FixedAsset(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        asset_tag=payload.asset_tag,
        name=payload.name,
        description=payload.description,
        acquisition_date=payload.acquisition_date,
        in_service_date=payload.in_service_date,
        cost=payload.cost,
        residual_value=payload.residual_value,
        useful_life_months=payload.useful_life_months,
        asset_account_id=payload.asset_account_id,
        accumulated_depreciation_account_id=payload.accumulated_depreciation_account_id,
        depreciation_expense_account_id=payload.depreciation_expense_account_id,
        status="draft",
    )
    db.add(asset)
    await db.flush()
    return asset


async def capitalize_fixed_asset(
    db: AsyncSession,
    user: User,
    asset: FixedAsset,
    credit_account_id: UUID,
) -> JournalEntry:
    if asset.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Fixed asset belongs to a different tenant")
    if asset.acquisition_journal_entry_id is not None:
        entry = await db.get(JournalEntry, asset.acquisition_journal_entry_id)
        if entry is None:
            raise ValidationError("Fixed asset acquisition journal link is missing")
        if asset.acquisition_credit_account_id != credit_account_id:
            raise ConflictError("Asset was already capitalized using a different credit account")
        return entry
    if asset.status != "draft":
        raise ConflictError("Only draft assets can be capitalized")
    await ensure_period_open(db, asset.tenant_id, asset.acquisition_date)
    asset_account = await _asset_gl_account(
        db, asset.tenant_id, asset.asset_account_id, "asset", "Asset ledger"
    )
    credit_account = await db.scalar(
        select(Account).where(
            Account.id == credit_account_id,
            Account.tenant_id == asset.tenant_id,
            Account.is_active.is_(True),
            Account.account_type.in_(("asset", "liability")),
        )
    )
    if credit_account is None:
        raise ValidationError("Acquisition credit must be an active asset or liability account")
    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=asset.tenant_id,
            on_date=asset.acquisition_date,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=asset.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=asset.acquisition_date,
        reference=f"ASSET:{asset.asset_tag}:ACQUISITION",
        memo=f"Capitalization of fixed asset {asset.name}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="finance",
        source_document_type="fixed_asset",
        source_document_id=asset.id,
        idempotency_key=f"fixed_asset:{asset.id}:acquisition",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    db.add_all(
        [
            JournalLine(
                tenant_id=asset.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=asset_account.id,
                description=f"Fixed asset: {asset.asset_tag}",
                debit=asset.cost,
                credit=Decimal("0"),
            ),
            JournalLine(
                tenant_id=asset.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=credit_account.id,
                description=f"Asset acquisition clearing: {asset.asset_tag}",
                debit=Decimal("0"),
                credit=asset.cost,
            ),
        ]
    )
    asset.acquisition_credit_account_id = credit_account.id
    asset.acquisition_journal_entry_id = entry.id
    asset.status = "active"
    await db.flush()
    return entry


async def run_asset_depreciation(
    db: AsyncSession, user: User, period_end: date
) -> dict:
    final_day = calendar.monthrange(period_end.year, period_end.month)[1]
    normalized_end = date(period_end.year, period_end.month, final_day)
    if normalized_end != period_end:
        raise ValidationError("Depreciation period must be the final calendar day of a month")
    if user.tenant_id is None:
        raise ValidationError("A tenant is required to run asset depreciation")
    assets = list(
        (
            await db.scalars(
                select(FixedAsset)
                .where(
                    FixedAsset.tenant_id == user.tenant_id,
                    FixedAsset.status == "active",
                    FixedAsset.acquisition_journal_entry_id.is_not(None),
                    FixedAsset.in_service_date < date(
                        period_end.year, period_end.month, 1
                    ),
                )
                .order_by(FixedAsset.asset_tag)
                .with_for_update()
            )
        ).all()
    )
    result_entries = []
    skipped_count = 0
    for asset in assets:
        existing = await db.scalar(
            select(AssetDepreciation).where(
                AssetDepreciation.tenant_id == user.tenant_id,
                AssetDepreciation.asset_id == asset.id,
                AssetDepreciation.period_end == period_end,
            )
        )
        if existing is not None:
            skipped_count += 1
            continue
        depreciable_value = asset.cost - asset.residual_value
        remaining_value = depreciable_value - asset.accumulated_depreciation
        if remaining_value <= 0:
            skipped_count += 1
            continue
        amount = min(
            (depreciable_value / Decimal(asset.useful_life_months)).quantize(Decimal("0.01")),
            remaining_value,
        )
        if amount <= 0:
            skipped_count += 1
            continue
        await ensure_period_open(db, asset.tenant_id, period_end)
        expense = await _asset_gl_account(
            db,
            asset.tenant_id,
            asset.depreciation_expense_account_id,
            "expense",
            "Depreciation expense ledger",
        )
        accumulated = await _asset_gl_account(
            db,
            asset.tenant_id,
            asset.accumulated_depreciation_account_id,
            "asset",
            "Accumulated depreciation ledger",
        )
        number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=asset.tenant_id,
            on_date=period_end,
            user=user,
        )
        entry = JournalEntry(
            tenant_id=asset.tenant_id,
            created_by_id=user.id,
            entry_number=number,
            entry_date=period_end,
            reference=f"ASSET:{asset.asset_tag}:DEPR:{period_end:%Y%m}",
            memo=f"Straight-line depreciation for {asset.name}",
            status="posted",
            posted_by_id=user.id,
            posted_at=datetime.now(timezone.utc),
            source_module="finance",
            source_document_type="asset_depreciation",
            source_document_id=asset.id,
            idempotency_key=f"asset_depreciation:{asset.id}:{period_end:%Y%m}",
        )
        db.add(entry)
        await db.flush()
        await commit_number(
            db, number, document_type="JournalEntry", document_id=entry.id, user=user
        )
        db.add_all(
            [
                JournalLine(
                    tenant_id=asset.tenant_id,
                    created_by_id=user.id,
                    journal_entry_id=entry.id,
                    account_id=expense.id,
                    description=f"Depreciation expense: {asset.asset_tag}",
                    debit=amount,
                    credit=Decimal("0"),
                ),
                JournalLine(
                    tenant_id=asset.tenant_id,
                    created_by_id=user.id,
                    journal_entry_id=entry.id,
                    account_id=accumulated.id,
                    description=f"Accumulated depreciation: {asset.asset_tag}",
                    debit=Decimal("0"),
                    credit=amount,
                ),
            ]
        )
        depreciation = AssetDepreciation(
            tenant_id=asset.tenant_id,
            created_by_id=user.id,
            asset_id=asset.id,
            period_end=period_end,
            amount=amount,
            journal_entry_id=entry.id,
        )
        db.add(depreciation)
        asset.accumulated_depreciation += amount
        result_entries.append(depreciation)
        await db.flush()
    return {
        "period_end": period_end,
        "created_count": len(result_entries),
        "skipped_count": skipped_count,
        "depreciations": result_entries,
    }


async def dispose_fixed_asset(
    db: AsyncSession,
    user: User,
    asset: FixedAsset,
    *,
    disposed_on: date,
    proceeds: Decimal,
    proceeds_account_id: UUID,
    gain_loss_account_id: UUID,
) -> JournalEntry:
    if asset.tenant_id != user.tenant_id and not user.is_superuser:
        raise ValidationError("Fixed asset belongs to a different tenant")
    if asset.status != "active":
        raise ConflictError("Only active fixed assets can be disposed")
    if asset.acquisition_journal_entry_id is None:
        raise ValidationError("Asset must be capitalized before disposal")
    if proceeds < 0 or proceeds != proceeds.quantize(Decimal("0.01")):
        raise ValidationError("Disposal proceeds must be non-negative with two decimal places")
    await ensure_period_open(db, asset.tenant_id, disposed_on)
    if disposed_on < asset.acquisition_date:
        raise ValidationError("Disposal date cannot be before acquisition")
    proceeds_account = await _asset_gl_account(
        db, asset.tenant_id, proceeds_account_id, "asset", "Proceeds"
    )
    asset_account = await _asset_gl_account(
        db, asset.tenant_id, asset.asset_account_id, "asset", "Asset ledger"
    )
    accumulated_account = await _asset_gl_account(
        db,
        asset.tenant_id,
        asset.accumulated_depreciation_account_id,
        "asset",
        "Accumulated depreciation ledger",
    )
    carrying_value = asset.cost - asset.accumulated_depreciation
    difference = proceeds - carrying_value
    gain_loss_type = "income" if difference > 0 else "expense"
    gain_loss_account = await _asset_gl_account(
        db, asset.tenant_id, gain_loss_account_id, gain_loss_type, "Gain/loss"
    ) if difference != 0 else None
    number = await document_number(
            db,
            key="journal_entry",
            prefix="JE",
            tenant_id=asset.tenant_id,
            on_date=disposed_on,
            user=user,
        )
    entry = JournalEntry(
        tenant_id=asset.tenant_id,
        created_by_id=user.id,
        entry_number=number,
        entry_date=disposed_on,
        reference=f"ASSET:{asset.asset_tag}:DISPOSAL",
        memo=f"Disposal of fixed asset {asset.name}",
        status="posted",
        posted_by_id=user.id,
        posted_at=datetime.now(timezone.utc),
        source_module="finance",
        source_document_type="asset_disposal",
        source_document_id=asset.id,
        idempotency_key=f"fixed_asset:{asset.id}:disposal",
    )
    db.add(entry)
    await db.flush()
    await commit_number(
        db, number, document_type="JournalEntry", document_id=entry.id, user=user
    )
    journal_lines = [
        JournalLine(
            tenant_id=asset.tenant_id,
            created_by_id=user.id,
            journal_entry_id=entry.id,
            account_id=asset_account.id,
            description=f"Remove asset cost: {asset.asset_tag}",
            debit=Decimal("0"),
            credit=asset.cost,
        ),
    ]
    if proceeds > 0:
        journal_lines.append(
            JournalLine(
                tenant_id=asset.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=proceeds_account.id,
                description=f"Disposal proceeds: {asset.asset_tag}",
                debit=proceeds,
                credit=Decimal("0"),
            )
        )
    if asset.accumulated_depreciation > 0:
        journal_lines.append(
            JournalLine(
                tenant_id=asset.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=accumulated_account.id,
                description=f"Remove accumulated depreciation: {asset.asset_tag}",
                debit=asset.accumulated_depreciation,
                credit=Decimal("0"),
            )
        )
    if difference > 0:
        journal_lines.append(
            JournalLine(
                tenant_id=asset.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=gain_loss_account.id,
                description=f"Gain on disposal: {asset.asset_tag}",
                debit=Decimal("0"),
                credit=difference,
            )
        )
    elif difference < 0:
        journal_lines.append(
            JournalLine(
                tenant_id=asset.tenant_id,
                created_by_id=user.id,
                journal_entry_id=entry.id,
                account_id=gain_loss_account.id,
                description=f"Loss on disposal: {asset.asset_tag}",
                debit=-difference,
                credit=Decimal("0"),
            )
        )
    db.add_all(journal_lines)
    asset.status = "disposed"
    asset.disposed_at = disposed_on
    asset.disposal_journal_entry_id = entry.id
    await db.flush()
    return entry

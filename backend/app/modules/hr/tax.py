from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.hr.models import Employee, EmployeeDocument, TaxDeclaration
from app.modules.hr.schemas import (
    TaxDeclarationRejectRequest,
    TaxDeclarationSaveRequest,
    TaxDeclarationVerifyRequest,
)
from app.modules.hr.statutory import money
from app.modules.identity.models import User

FINANCIAL_YEAR_RE = re.compile(r"^\d{4}-\d{2}$")
TAX_REGIMES = {"old", "new", "not_declared"}
DECLARATION_KEYS = {
    "hra_exemption",
    "lta",
    "home_loan_interest",
    "section_80c",
    "80c",
    "80ccd_1b",
    "80ccd_2",
    "80d",
    "80dd",
    "80ddb",
    "80e",
    "80ee",
    "80eea",
    "80eeb",
    "80g",
    "80gg",
    "80tta",
    "80ttb",
    "80u",
    "nps",
    "previous_employer_tds",
    "other_exemptions",
    "other_deductions",
}
PROOF_KEYS = DECLARATION_KEYS - {"previous_employer_tds"}


def normalize_financial_year(financial_year: str) -> str:
    value = (financial_year or "").strip()
    if not FINANCIAL_YEAR_RE.fullmatch(value):
        raise ValidationError("financial_year must use YYYY-YY")
    start, end = value.split("-")
    if int(end) != (int(start) + 1) % 100:
        raise ValidationError("financial_year must represent consecutive assessment years")
    return value


def validate_declaration_json(data: dict[str, Any] | None) -> dict[str, str]:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValidationError("declaration_json must be an object")
    normalized: dict[str, str] = {}
    for key, raw in data.items():
        if raw in (None, ""):
            continue
        lowered = str(key).strip().lower()
        if lowered not in DECLARATION_KEYS:
            raise ValidationError(f"Unsupported tax declaration field: {key}")
        try:
            amount = money(raw)
        except Exception as exc:
            raise ValidationError(f"Tax declaration field {key} must be numeric") from exc
        if amount < 0:
            raise ValidationError(f"Tax declaration field {key} cannot be negative")
        if lowered == "previous_employer_tds" and amount < 0:
            raise ValidationError("previous_employer_tds cannot be negative")
        normalized[lowered] = str(amount)
    return normalized


def _proof_ids(value: Any) -> list[UUID]:
    found: list[UUID] = []
    if value is None:
        return found
    if isinstance(value, str):
        values = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set)):
        values = list(value)
    elif isinstance(value, dict):
        for nested in value.values():
            found.extend(_proof_ids(nested))
        return found
    else:
        raise ValidationError("proof_document_ids must be an object, array, or UUID string")
    for item in values:
        if isinstance(item, dict):
            found.extend(_proof_ids(item))
            continue
        try:
            found.append(UUID(str(item)))
        except (TypeError, ValueError) as exc:
            raise ValidationError("proof_document_ids contains an invalid document UUID") from exc
    return list(dict.fromkeys(found))


def _proofs_required(regime: str, declaration: dict[str, str]) -> bool:
    if regime != "old":
        return False
    return any(
        key in PROOF_KEYS and money(amount) > 0 for key, amount in declaration.items()
    )


async def _validate_proofs(
    db: AsyncSession,
    employee: Employee,
    proof_document_ids: Any,
    *,
    required: bool,
) -> list[UUID]:
    ids = _proof_ids(proof_document_ids)
    if required and not ids:
        raise ValidationError("At least one proof document is required for declared exemptions")
    if not ids:
        return []
    rows = list(
        (
            await db.scalars(
                select(EmployeeDocument.id).where(
                    EmployeeDocument.tenant_id == employee.tenant_id,
                    EmployeeDocument.employee_id == employee.id,
                    EmployeeDocument.id.in_(ids),
                )
            )
        ).all()
    )
    if set(rows) != set(ids):
        raise ValidationError("One or more proof documents do not belong to the employee")
    return ids


def _declaration_reference(db: AsyncSession, employee_id: UUID, financial_year: str):
    return select(TaxDeclaration).where(
        TaxDeclaration.employee_id == employee_id,
        TaxDeclaration.financial_year == financial_year,
    )


async def list_declarations(
    db: AsyncSession, employee: Employee, financial_year: str | None = None
) -> list[TaxDeclaration]:
    stmt = select(TaxDeclaration).where(
        TaxDeclaration.tenant_id == employee.tenant_id,
        TaxDeclaration.employee_id == employee.id,
    )
    if financial_year:
        stmt = stmt.where(TaxDeclaration.financial_year == normalize_financial_year(financial_year))
    return list((await db.scalars(stmt.order_by(TaxDeclaration.financial_year.desc()))).all())


async def get_declaration(
    db: AsyncSession, employee: Employee, financial_year: str
) -> TaxDeclaration | None:
    fy = normalize_financial_year(financial_year)
    return await db.scalar(
        _declaration_reference(db, employee.id, fy).where(
            TaxDeclaration.tenant_id == employee.tenant_id
        )
    )


async def _get_scoped(
    db: AsyncSession, user: User, declaration_id: UUID
) -> TaxDeclaration:
    row = await db.get(TaxDeclaration, declaration_id)
    if row is None or (not user.is_superuser and row.tenant_id != user.tenant_id):
        raise NotFoundError("TaxDeclaration not found")
    return row


async def save_draft(
    db: AsyncSession,
    employee: Employee,
    actor: User,
    financial_year: str,
    payload: TaxDeclarationSaveRequest,
) -> TaxDeclaration:
    fy = normalize_financial_year(financial_year)
    if payload.regime not in TAX_REGIMES:
        raise ValidationError("Unsupported tax regime")
    declaration = validate_declaration_json(payload.declaration_json)
    proofs = await _validate_proofs(
        db,
        employee,
        payload.proof_document_ids,
        required=False,
    )
    row = await get_declaration(db, employee, fy)
    if row is None:
        row = TaxDeclaration(
            tenant_id=employee.tenant_id,
            created_by_id=actor.id,
            employee_id=employee.id,
            financial_year=fy,
            status="draft",
        )
        db.add(row)
    elif row.status == "verified":
        raise ConflictError("Verified tax declarations are immutable")
    elif row.status == "submitted":
        raise ConflictError("Submitted tax declarations must be rejected or reopened before editing")
    row.regime = payload.regime
    row.declaration_json = declaration
    row.proof_document_ids = payload.proof_document_ids or {}
    if proofs and not row.proof_document_ids:
        row.proof_document_ids = {"documents": [str(item) for item in proofs]}
    row.status = "draft"
    row.rejection_reason = None
    row.verification_json = None
    await db.flush()
    return row


async def submit_declaration(
    db: AsyncSession,
    employee: Employee,
    actor: User,
    financial_year: str,
) -> TaxDeclaration:
    fy = normalize_financial_year(financial_year)
    row = await get_declaration(db, employee, fy)
    if row is None:
        raise ValidationError("Save a tax declaration draft before submitting")
    if row.status == "verified":
        return row
    if row.status == "submitted":
        return row
    if row.status not in ("draft", "rejected"):
        raise ConflictError("Only draft or rejected declarations can be submitted")
    regime = (row.regime or "not_declared").lower()
    if regime not in ("old", "new"):
        raise ValidationError("Select old or new tax regime before submitting")
    declaration = validate_declaration_json(row.declaration_json or {})
    await _validate_proofs(
        db,
        employee,
        row.proof_document_ids,
        required=_proofs_required(regime, declaration),
    )
    row.declaration_json = declaration
    row.regime = regime
    row.status = "submitted"
    row.submitted_by_id = actor.id
    row.submitted_at = datetime.now(timezone.utc)
    row.rejection_reason = None
    row.verification_json = None
    row.verified_at = None
    row.verified_by_id = None
    employee.tax_regime = regime
    await db.flush()
    return row


async def verify_declaration(
    db: AsyncSession,
    user: User,
    declaration_id: UUID,
    payload: TaxDeclarationVerifyRequest,
) -> TaxDeclaration:
    row = await _get_scoped(db, user, declaration_id)
    if row.status == "verified":
        return row
    if row.status != "submitted":
        raise ConflictError("Only submitted tax declarations can be verified")
    employee = await db.get(Employee, row.employee_id)
    if employee is None:
        raise ValidationError("Employee not found for tax declaration")
    submitted = validate_declaration_json(row.declaration_json or {})
    approved = (
        validate_declaration_json(payload.verified_declaration_json)
        if payload.verified_declaration_json is not None
        else submitted
    )
    await _validate_proofs(
        db,
        employee,
        row.proof_document_ids,
        required=_proofs_required(row.regime, approved),
    )
    now = datetime.now(timezone.utc)
    row.status = "verified"
    row.verified_at = now
    row.verified_by_id = user.id
    row.rejection_reason = None
    row.verification_json = {
        "approved_declaration_json": approved,
        "submitted_declaration_json": submitted,
        "proof_status": payload.proof_status or {},
        "notes": payload.notes,
        "decided_by_id": str(user.id),
        "decided_at": now.isoformat(),
        "decision": "verified",
    }
    employee.tax_regime = row.regime
    await db.flush()
    return row


async def reject_declaration(
    db: AsyncSession,
    user: User,
    declaration_id: UUID,
    payload: TaxDeclarationRejectRequest,
) -> TaxDeclaration:
    row = await _get_scoped(db, user, declaration_id)
    if row.status != "submitted":
        raise ConflictError("Only submitted tax declarations can be rejected")
    now = datetime.now(timezone.utc)
    row.status = "rejected"
    row.rejection_reason = payload.reason
    row.verified_at = None
    row.verified_by_id = user.id
    row.verification_json = {
        "submitted_declaration_json": validate_declaration_json(row.declaration_json or {}),
        "proof_status": payload.proof_status or {},
        "notes": payload.notes,
        "reason": payload.reason,
        "decided_by_id": str(user.id),
        "decided_at": now.isoformat(),
        "decision": "rejected",
    }
    await db.flush()
    return row


def payroll_declaration(row: TaxDeclaration | None) -> dict[str, Any]:
    if row is None:
        return {}
    verification = row.verification_json or {}
    if row.status == "verified" and isinstance(verification.get("approved_declaration_json"), dict):
        declaration = dict(verification["approved_declaration_json"])
    else:
        declaration = dict(row.declaration_json or {})
    if row.regime in ("old", "new"):
        declaration["regime"] = row.regime
    return declaration

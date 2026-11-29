from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.models import Employee, StatutoryRule, StatutoryRuleSet

ZERO = Decimal("0")

DEFAULT_RULES: dict[str, dict[str, Any]] = {
    "pf": {
        "employee_rate": "0.12",
        "employer_rate": "0.12",
        "wage_ceiling": "25000",
        "epf_share": "0.0833",
        "eps_share": "0.0367",
        "eps_ceiling": "15000",
        "verification": "UNVERIFIED",
    },
    "esi": {
        "employee_rate": "0.0075",
        "employer_rate": "0.0325",
        "wage_ceiling": "21000",
        "daily_wage_exemption": "176",
        "verification": "UNVERIFIED",
    },
    "tds": {
        "new_regime": True,
        "standard_deduction": "75000",
        "rebate_limit": "1200000",
        "rebate_amount": "60000",
        "cess_rate": "0.04",
        "slabs": {
            "new": [
                {"up_to": "400000", "rate": "0"},
                {"up_to": "800000", "rate": "0.05"},
                {"up_to": "1200000", "rate": "0.10"},
                {"up_to": "1600000", "rate": "0.15"},
                {"up_to": "2000000", "rate": "0.20"},
                {"up_to": "2400000", "rate": "0.25"},
                {"up_to": None, "rate": "0.30"},
            ],
            "old": [
                {"up_to": "250000", "rate": "0"},
                {"up_to": "500000", "rate": "0.05"},
                {"up_to": "1000000", "rate": "0.20"},
                {"up_to": None, "rate": "0.30"},
            ],
        },
        "verification": "UNVERIFIED",
    },
    "professional_tax": {"states": {}, "annual_cap": "2500", "verification": "UNVERIFIED"},
    "gratuity": {
        "days_per_year": "15",
        "days_in_month": "26",
        "min_completed_months": 6,
        "verification": "UNVERIFIED",
    },
    "bonus": {"active": False, "min_rate": "0", "max_rate": "0", "verification": "UNVERIFIED"},
    "rounding": {"mode": "half_up", "places": 2},
}


@dataclass
class ResolvedRules:
    rule_set: StatutoryRuleSet | None
    rules: dict[str, dict[str, Any]]
    warnings: list[str] = field(default_factory=list)


@dataclass
class StatutoryComputation:
    earnings: dict[str, Decimal]
    employee_deductions: dict[str, Decimal]
    employer_contributions: dict[str, Decimal]
    gross: Decimal
    total_employee_deductions: Decimal
    net_payable: Decimal
    employer_cost: Decimal
    validation_errors: list[str] = field(default_factory=list)
    rule_snapshot: dict[str, Any] = field(default_factory=dict)


def money(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def quantize(value: Decimal, places: int = 2) -> Decimal:
    quantum = Decimal("1").scaleb(-places)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def financial_year(on_date: date) -> str:
    start_year = on_date.year if on_date.month >= 4 else on_date.year - 1
    return f"{start_year}-{str(start_year + 1)[-2:]}"


async def resolve_rule_set(
    db: AsyncSession,
    tenant_id: Any,
    on_date: date,
    *,
    state_code: str | None = None,
    rule_set_id: Any | None = None,
) -> ResolvedRules:
    rule_set: StatutoryRuleSet | None = None
    if rule_set_id is not None:
        rule_set = await db.scalar(
            select(StatutoryRuleSet).where(
                StatutoryRuleSet.id == rule_set_id,
                StatutoryRuleSet.tenant_id == tenant_id,
            )
        )
        if rule_set is None:
            raise ValueError("Statutory rule set not found")
    else:
        candidates = list(
            (
                await db.scalars(
                    select(StatutoryRuleSet).where(
                        StatutoryRuleSet.tenant_id == tenant_id,
                        StatutoryRuleSet.status == "active",
                        StatutoryRuleSet.effective_from <= on_date,
                    )
                )
            ).all()
        )
        candidates = [
            item
            for item in candidates
            if item.effective_to is None or item.effective_to >= on_date
        ]
        if state_code:
            candidates.sort(
                key=lambda item: (
                    0 if item.state_code == state_code else 1,
                    0 if item.state_code in {"IN", "ALL"} else 1,
                    item.effective_from,
                ),
                reverse=True,
            )
        if candidates:
            rule_set = candidates[0]

    rules = {key: dict(value) for key, value in DEFAULT_RULES.items()}
    warnings: list[str] = []
    if rule_set is None:
        warnings.append("no_active_statutory_rule_set")
    else:
        rows = list(
            (
                await db.scalars(
                    select(StatutoryRule)
                    .where(
                        StatutoryRule.rule_set_id == rule_set.id,
                        StatutoryRule.effective_from <= on_date,
                    )
                    .order_by(StatutoryRule.priority.asc())
                )
            ).all()
        )
        for row in rows:
            if row.effective_to is not None and row.effective_to < on_date:
                continue
            rules.setdefault(row.rule_key, {}).update(row.rule_value_json or {})
    return ResolvedRules(rule_set=rule_set, rules=rules, warnings=warnings)


def _progressive_tax(taxable: Decimal, slabs: list[dict[str, Any]]) -> Decimal:
    tax = ZERO
    floor = ZERO
    for slab in slabs:
        ceiling_value = slab.get("up_to")
        rate = money(slab.get("rate", 0))
        ceiling = money(ceiling_value) if ceiling_value is not None else None
        upper = ceiling if ceiling is not None else taxable
        band = max(ZERO, min(taxable, upper) - floor)
        tax += band * rate
        floor = upper if ceiling is not None else taxable
        if taxable <= upper:
            break
    return tax


def compute_tds(
    gross: Decimal,
    employee: Employee,
    rules: dict[str, Any],
    declaration: dict[str, Any] | None,
) -> tuple[Decimal, list[str]]:
    config = rules.get("tds") or DEFAULT_RULES["tds"]
    regime = (employee.tax_regime or "not_declared").lower()
    errors: list[str] = []
    if regime == "not_declared":
        errors.append("tax_regime_not_declared")
        regime = "new"
    declaration = declaration or {}
    annual_gross = gross * 12
    standard_deduction = money(config.get("standard_deduction", 0)) if regime == "new" else ZERO
    declared = declaration.get("deductions") or {}
    declared_total = sum((money(value) for value in declared.values()), ZERO)
    taxable = max(ZERO, annual_gross - standard_deduction - declared_total)
    slabs = (config.get("slabs") or {}).get(regime) or []
    if not slabs:
        errors.append("missing_tds_slabs")
        return ZERO, errors
    tax = _progressive_tax(taxable, slabs)
    rebate_limit = money(config.get("rebate_limit", 0))
    if regime == "new" and taxable <= rebate_limit:
        tax = min(tax, money(config.get("rebate_amount", 0)))
    age_band = (employee.age_band or "").lower()
    if "senior" in age_band:
        tax = max(ZERO, tax - money(config.get("senior_cess_rebate", 0)))
    previous_tds = money(declaration.get("previous_employer_tds", 0))
    tax = max(ZERO, tax - previous_tds)
    surcharge = ZERO
    for threshold, rate in (("10000000", "0.10"), ("20000000", "0.20"), ("50000000", "0.30")):
        if tax > money(threshold):
            surcharge = money(rate)
    tax = tax * (1 + surcharge)
    tax = tax + tax * money(config.get("cess_rate", 0))
    return quantize(tax / 12), errors


def compute_professional_tax(
    employee: Employee, rules: dict[str, Any]
) -> tuple[Decimal, list[str]]:
    config = rules.get("professional_tax") or DEFAULT_RULES["professional_tax"]
    state = employee.pt_state
    if not state:
        return ZERO, ["missing_professional_tax_state"]
    states = config.get("states") or {}
    state_rules = states.get(state)
    if not state_rules and state != "NA":
        return ZERO, ["missing_professional_tax_config"]
    if state == "NA":
        return ZERO, []
    slabs = state_rules.get("slabs") or []
    monthly_gross = money(employee.salary or 0)
    amount = ZERO
    for slab in slabs:
        upper = slab.get("up_to")
        if upper is None or monthly_gross <= money(upper):
            amount = money(slab.get("amount", 0))
            break
    annual_cap = money(config.get("annual_cap", 2500))
    return quantize(min(amount, annual_cap / 12)), []


def compute_statutory(
    employee: Employee,
    gross: Decimal,
    resolved: ResolvedRules,
    declaration: dict[str, Any] | None = None,
) -> StatutoryComputation:
    rules = resolved.rules
    errors = list(resolved.warnings)
    earnings: dict[str, Decimal] = {"basic": quantize(gross)}
    employee_deductions: dict[str, Decimal] = {}
    employer_contributions: dict[str, Decimal] = {}

    pf_config = rules.get("pf") or DEFAULT_RULES["pf"]
    if employee.pf_eligible:
        pf_wage = min(gross, money(pf_config.get("wage_ceiling", 25000)))
        pf_employee = quantize(pf_wage * money(pf_config.get("employee_rate", "0.12")))
        pf_employer = quantize(pf_wage * money(pf_config.get("employer_rate", "0.12")))
        eps = quantize(
            min(pf_wage, money(pf_config.get("eps_ceiling", 15000)))
            * money(pf_config.get("eps_share", "0.0367"))
        )
        epf = quantize(pf_employer - eps)
        employee_deductions["pf_employee"] = pf_employee
        employer_contributions["employer_pf_eps"] = eps
        employer_contributions["employer_pf_epf"] = epf
        if not employee.uan_number_ciphertext and not employee.pf_number_ciphertext:
            errors.append("missing_pf_identifier")
    else:
        employee_deductions["pf_employee"] = ZERO

    esi_config = rules.get("esi") or DEFAULT_RULES["esi"]
    if employee.esi_eligible and gross <= money(esi_config.get("wage_ceiling", 21000)):
        esi_wage = gross
        employee_share = quantize(esi_wage * money(esi_config.get("employee_rate", "0.0075")))
        employer_share = quantize(esi_wage * money(esi_config.get("employer_rate", "0.0325")))
        daily_average = gross / 26
        if daily_average <= money(esi_config.get("daily_wage_exemption", 176)):
            employee_share = ZERO
        employee_deductions["esi_employee"] = employee_share
        employer_contributions["employer_esi"] = employer_share
        if not employee.esic_number_ciphertext:
            errors.append("missing_esi_identifier")
    else:
        employee_deductions["esi_employee"] = ZERO
        employer_contributions["employer_esi"] = ZERO

    professional_tax, pt_errors = compute_professional_tax(employee, rules)
    errors.extend(pt_errors)
    employee_deductions["professional_tax"] = professional_tax

    tds, tds_errors = compute_tds(gross, employee, rules, declaration)
    errors.extend(tds_errors)
    employee_deductions["tds"] = tds

    gratuity_config = rules.get("gratuity") or DEFAULT_RULES["gratuity"]
    days_in_month = money(gratuity_config.get("days_in_month", 26))
    days_per_year = money(gratuity_config.get("days_per_year", 15))
    if days_in_month > 0:
        employer_contributions["gratuity"] = quantize(
            gross / days_in_month * days_per_year / 12
        )
    else:
        employer_contributions["gratuity"] = ZERO

    bonus_config = rules.get("bonus") or DEFAULT_RULES["bonus"]
    if bonus_config.get("active"):
        bonus_rate = money(bonus_config.get("min_rate", 0))
        employer_contributions["bonus"] = quantize(gross * bonus_rate)
    else:
        employer_contributions["bonus"] = ZERO

    total_deductions = quantize(sum(employee_deductions.values(), ZERO))
    employer_cost = quantize(sum(employer_contributions.values(), ZERO))
    net_payable = quantize(gross - total_deductions)
    if net_payable < 0:
        errors.append("negative_net_pay")
    rule_snapshot = {
        "rule_set_id": str(resolved.rule_set.id) if resolved.rule_set else None,
        "code": resolved.rule_set.code if resolved.rule_set else "DEFAULT-UNVERIFIED",
        "financial_year": (
            resolved.rule_set.financial_year if resolved.rule_set else financial_year(date.today())
        ),
        "rules": rules,
    }
    return StatutoryComputation(
        earnings=earnings,
        employee_deductions=employee_deductions,
        employer_contributions=employer_contributions,
        gross=quantize(gross),
        total_employee_deductions=total_deductions,
        net_payable=net_payable,
        employer_cost=employer_cost,
        validation_errors=errors,
        rule_snapshot=rule_snapshot,
    )

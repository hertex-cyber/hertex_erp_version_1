from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.models import Employee, StatutoryRule, StatutoryRuleSet

ZERO = Decimal("0")

REQUIRED_RULE_KEYS = ("pf", "esi", "tds", "professional_tax", "gratuity", "bonus")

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
        "old_standard_deduction": "50000",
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


def is_verified(config: dict[str, Any] | None) -> bool:
    return str((config or {}).get("verification", "")).upper() == "VERIFIED"


def missing_rule_keys(rules: dict[str, dict[str, Any]]) -> list[str]:
    return [key for key in REQUIRED_RULE_KEYS if key not in rules]


def unverified_rule_keys(rules: dict[str, dict[str, Any]]) -> list[str]:
    return [key for key in REQUIRED_RULE_KEYS if key not in rules or not is_verified(rules.get(key))]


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
        if rule_set.status != "active":
            raise ValueError("Statutory rule set is not active")
        if rule_set.effective_from > on_date or (
            rule_set.effective_to is not None and rule_set.effective_to < on_date
        ):
            raise ValueError("Statutory rule set is not effective on payroll date")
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
            exact = [item for item in candidates if item.state_code == state_code]
            central = [item for item in candidates if item.state_code in {"IN", "ALL"}]
            candidates = exact or central
        if candidates:
            rule_set = max(candidates, key=lambda item: item.effective_from)

    warnings: list[str] = []
    rules: dict[str, dict[str, Any]] = {}
    if rule_set is None:
        warnings.append("no_active_statutory_rule_set")
        return ResolvedRules(rule_set=None, rules=rules, warnings=warnings)
    rows = list(
        (
            await db.scalars(
                select(StatutoryRule)
                .where(
                    StatutoryRule.rule_set_id == rule_set.id,
                    StatutoryRule.status == "active",
                    StatutoryRule.effective_from <= on_date,
                )
                .order_by(StatutoryRule.priority.asc(), StatutoryRule.created_at.asc())
            )
        ).all()
    )
    for row in rows:
        if row.effective_to is not None and row.effective_to < on_date:
            continue
        rules[row.rule_key] = dict(row.rule_value_json or {})
    missing = missing_rule_keys(rules)
    if missing:
        warnings.append(f"missing_active_rules:{','.join(missing)}")
    unverified = unverified_rule_keys(rules)
    if unverified:
        warnings.append(f"unverified_rules:{','.join(unverified)}")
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


def _surcharge(taxable: Decimal, base_tax: Decimal) -> Decimal:
    thresholds = (
        (Decimal("50000000"), Decimal("0.30"), Decimal("0.37")),
        (Decimal("20000000"), Decimal("0.20"), Decimal("0.25")),
        (Decimal("10000000"), Decimal("0.10"), Decimal("0.15")),
    )
    surcharge = ZERO
    for threshold, normal_rate, new_rate in thresholds:
        if taxable > threshold:
            chosen = new_rate if taxable > Decimal("50000000") else normal_rate
            surcharge = base_tax * chosen
            if taxable <= Decimal("50000000"):
                excess = base_tax + surcharge - (taxable - threshold + base_tax)
                if excess > 0:
                    surcharge = max(ZERO, surcharge - excess)
            break
    return surcharge


def _capped_deductions(declaration: dict[str, Any], regime: str) -> Decimal:
    declared = declaration.get("deductions") or {}
    if not isinstance(declared, dict):
        declared = {}
    if regime == "new":
        return ZERO
    caps = {
        "80c": Decimal("150000"),
        "section80c": Decimal("150000"),
        "80ccc": Decimal("150000"),
        "80ccd1b": Decimal("50000"),
        "80ccd1": Decimal("50000"),
        "nps": Decimal("50000"),
        "80d": Decimal("100000"),
        "80e": Decimal("0"),
        "80g": Decimal("0"),
        "80gg": Decimal("60000"),
        "80tta": Decimal("10000"),
        "80ttb": Decimal("50000"),
        "80u": Decimal("125000"),
        "80dd": Decimal("125000"),
        "80ddb": Decimal("100000"),
        "80ee": Decimal("50000"),
        "80eea": Decimal("150000"),
        "80eeb": Decimal("50000"),
        "home_loan_interest": Decimal("200000"),
        "lta": Decimal("0"),
        "other_exemptions": Decimal("0"),
        "other_deductions": Decimal("0"),
    }
    flat_keys = {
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
        "home_loan_interest",
        "lta",
        "other_exemptions",
        "other_deductions",
    }
    for key in flat_keys:
        if key in declaration and key not in declared:
            declared = {**declared, key: declaration[key]}
    total = ZERO
    for key, value in declared.items():
        normalized = str(key).lower().replace("_", "")
        cap = caps.get(normalized)
        amount = max(ZERO, money(value))
        if cap is None:
            continue
        if cap == Decimal("0"):
            total += amount
        else:
            total += min(amount, cap)
    return total


def compute_tds(
    gross: Decimal,
    employee: Employee,
    rules: dict[str, Any],
    declaration: dict[str, Any] | None,
    *,
    months_remaining: int = 12,
    ytd_tds: Decimal = ZERO,
) -> tuple[Decimal, list[str]]:
    config = rules.get("tds")
    errors: list[str] = []
    if not config:
        return ZERO, ["missing_tds_config"]
    if not is_verified(config):
        errors.append("unverified_tds_rule")
    declaration = declaration or {}
    regime = (employee.tax_regime or "not_declared").lower()
    declared_regime = str(declaration.get("regime") or "").lower()
    if declared_regime in ("old", "new"):
        regime = declared_regime
    elif regime not in ("old", "new"):
        errors.append("tax_regime_not_declared")
        regime = "new"
    annual_gross = gross * 12
    if regime == "new":
        standard_deduction = money(config.get("standard_deduction", 0))
        declared_total = ZERO
    else:
        standard_deduction = money(
            config.get("old_standard_deduction", config.get("standard_deduction", 50000))
        )
        declared_total = _capped_deductions(declaration, regime)
        hra = declaration.get("hra_exemption")
        if hra:
            declared_total += max(ZERO, money(hra))
    taxable = max(ZERO, annual_gross - standard_deduction - declared_total)
    slabs = (config.get("slabs") or {}).get(regime) or []
    if not slabs:
        errors.append("missing_tds_slabs")
        return ZERO, errors
    tax = _progressive_tax(taxable, slabs)
    rebate_limit = money(config.get("rebate_limit", 0))
    if regime == "new" and taxable <= rebate_limit:
        tax = max(ZERO, tax - money(config.get("rebate_amount", 0)))
    if regime == "old" and taxable <= Decimal("500000"):
        tax = max(ZERO, tax - Decimal("12500"))
    age_band = (employee.age_band or "").lower()
    if regime == "old":
        if "super" in age_band:
            tax = _progressive_tax(
                taxable,
                [
                    {"up_to": "500000", "rate": "0"},
                    {"up_to": "1000000", "rate": "0.20"},
                    {"up_to": None, "rate": "0.30"},
                ],
            )
        elif "senior" in age_band:
            tax = _progressive_tax(
                taxable,
                [
                    {"up_to": "300000", "rate": "0"},
                    {"up_to": "500000", "rate": "0.05"},
                    {"up_to": "1000000", "rate": "0.20"},
                    {"up_to": None, "rate": "0.30"},
                ],
            )
    surcharge = _surcharge(taxable, tax)
    tax = tax + surcharge
    tax = tax + tax * money(config.get("cess_rate", 0))
    previous_tds = money(declaration.get("previous_employer_tds", 0))
    remaining = max(1, int(months_remaining or 12))
    monthly = max(ZERO, tax - previous_tds - money(ytd_tds)) / Decimal(remaining)
    return quantize(monthly), errors


def compute_professional_tax(
    employee: Employee, gross: Decimal, rules: dict[str, Any], *, ytd_pt: Decimal = ZERO
) -> tuple[Decimal, list[str]]:
    config = rules.get("professional_tax")
    errors: list[str] = []
    if not config:
        return ZERO, ["missing_professional_tax_config"]
    if not is_verified(config):
        errors.append("unverified_professional_tax_rule")
    state = employee.pt_state
    if not state:
        return ZERO, ["missing_professional_tax_state"]
    states = config.get("states") or {}
    if state == "NA":
        return ZERO, errors
    state_rules = states.get(state)
    if not state_rules:
        errors.append("missing_professional_tax_config")
        return ZERO, errors
    slabs = state_rules.get("slabs") or []
    monthly_gross = money(gross)
    amount = ZERO
    for slab in slabs:
        upper = slab.get("up_to")
        if upper is None or monthly_gross <= money(upper):
            amount = money(slab.get("amount", 0))
            break
    annual_cap = money(config.get("annual_cap", 2500))
    cap = max(ZERO, annual_cap - money(ytd_pt))
    return quantize(min(amount, cap / Decimal(12))), errors


def compute_statutory(
    employee: Employee,
    gross: Decimal,
    resolved: ResolvedRules,
    declaration: dict[str, Any] | None = None,
    *,
    months_remaining: int = 12,
    ytd_tds: Decimal = ZERO,
    ytd_pt: Decimal = ZERO,
) -> StatutoryComputation:
    rules = resolved.rules
    errors = list(resolved.warnings)
    earnings: dict[str, Decimal] = {"basic": quantize(gross)}
    employee_deductions: dict[str, Decimal] = {}
    employer_contributions: dict[str, Decimal] = {}

    pf_config = rules.get("pf")
    if not pf_config:
        errors.append("missing_pf_config")
        pf_config = {}
    elif not is_verified(pf_config):
        errors.append("unverified_pf_rule")
    if employee.pf_eligible:
        pf_wage = min(gross, money(pf_config.get("wage_ceiling", 0)))
        pf_employee = quantize(pf_wage * money(pf_config.get("employee_rate", 0)))
        pf_employer = quantize(pf_wage * money(pf_config.get("employer_rate", 0)))
        eps = quantize(
            min(pf_wage, money(pf_config.get("eps_ceiling", 0)))
            * money(pf_config.get("eps_share", 0))
        )
        epf = quantize(pf_employer - eps)
        employee_deductions["pf_employee"] = pf_employee
        employer_contributions["employer_pf_eps"] = eps
        employer_contributions["employer_pf_epf"] = epf
        if not employee.uan_number_ciphertext and not employee.pf_number_ciphertext:
            errors.append("missing_pf_identifier")
    else:
        employee_deductions["pf_employee"] = ZERO

    esi_config = rules.get("esi")
    if not esi_config:
        errors.append("missing_esi_config")
        esi_config = {}
    elif not is_verified(esi_config):
        errors.append("unverified_esi_rule")
    if employee.esi_eligible and gross <= money(esi_config.get("wage_ceiling", 0)):
        esi_wage = gross
        employee_share = quantize(esi_wage * money(esi_config.get("employee_rate", 0)))
        employer_share = quantize(esi_wage * money(esi_config.get("employer_rate", 0)))
        daily_average = gross / 26
        if daily_average <= money(esi_config.get("daily_wage_exemption", 0)):
            employee_share = ZERO
        employee_deductions["esi_employee"] = employee_share
        employer_contributions["employer_esi"] = employer_share
        if not employee.esic_number_ciphertext:
            errors.append("missing_esi_identifier")
    else:
        employee_deductions["esi_employee"] = ZERO
        employer_contributions["employer_esi"] = ZERO

    professional_tax, pt_errors = compute_professional_tax(
        employee, gross, rules, ytd_pt=ytd_pt
    )
    errors.extend(pt_errors)
    employee_deductions["professional_tax"] = professional_tax

    tds, tds_errors = compute_tds(
        gross,
        employee,
        rules,
        declaration,
        months_remaining=months_remaining,
        ytd_tds=ytd_tds,
    )
    errors.extend(tds_errors)
    employee_deductions["tds"] = tds

    gratuity_config = rules.get("gratuity")
    if not gratuity_config:
        errors.append("missing_gratuity_config")
        gratuity_config = {}
    elif not is_verified(gratuity_config):
        errors.append("unverified_gratuity_rule")
    days_in_month = money(gratuity_config.get("days_in_month", 26))
    days_per_year = money(gratuity_config.get("days_per_year", 15))
    if days_in_month > 0:
        employer_contributions["gratuity"] = quantize(
            gross / days_in_month * days_per_year / 12
        )
    else:
        employer_contributions["gratuity"] = ZERO

    bonus_config = rules.get("bonus")
    if not bonus_config:
        errors.append("missing_bonus_config")
        bonus_config = {}
    elif not is_verified(bonus_config):
        errors.append("unverified_bonus_rule")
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
        "code": resolved.rule_set.code if resolved.rule_set else None,
        "financial_year": resolved.rule_set.financial_year if resolved.rule_set else None,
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

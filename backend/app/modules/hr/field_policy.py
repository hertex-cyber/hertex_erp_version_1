from decimal import Decimal
from typing import Any

from app.core.crypto import decrypt, encrypt, mask

ENCRYPTED_EMPLOYEE_FIELDS = ("bank_account", "pan_number", "uan_number", "pf_number", "esic_number")
RESTRICTED_FIELDS = {
    "salary": "hr.employee.salary.read",
    "bank_account": "hr.employee.sensitive.read",
    "pan_number": "hr.employee.sensitive.read",
    "aadhaar_last4": "hr.employee.sensitive.read",
    "uan_number": "hr.employee.sensitive.read",
    "pf_number": "hr.employee.sensitive.read",
    "esic_number": "hr.employee.sensitive.read",
}


def can_view_field(user: Any, field: str) -> bool:
    if user is None:
        return False
    if getattr(user, "is_superuser", False):
        return True
    permission = RESTRICTED_FIELDS.get(field)
    if not permission:
        return True
    has = getattr(user, "has_permission", None)
    if callable(has):
        return bool(has(permission))
    permissions = getattr(user, "permissions", None)
    if isinstance(permissions, dict):
        return permission in permissions
    if permissions is not None:
        return any(getattr(item, "code", None) == permission for item in permissions)
    return False


def _decrypt_employee_value(employee: Any, field: str) -> str | None:
    ciphertext = getattr(employee, f"{field}_ciphertext", None)
    nonce = getattr(employee, f"{field}_nonce", None)
    version = getattr(employee, f"{field}_key_version", None)
    if not ciphertext or nonce is None or version is None:
        return None
    try:
        return decrypt(bytes(ciphertext), bytes(nonce), int(version))
    except Exception:
        return None


def encrypt_employee_write(data: dict[str, Any]) -> dict[str, Any]:
    for field in ENCRYPTED_EMPLOYEE_FIELDS:
        if field not in data:
            continue
        value = data.pop(field)
        if value in (None, ""):
            data[f"{field}_ciphertext"] = None
            data[f"{field}_nonce"] = None
            data[f"{field}_key_version"] = None
            continue
        ciphertext, nonce, version = encrypt(str(value))
        data[f"{field}_ciphertext"] = ciphertext
        data[f"{field}_nonce"] = nonce
        data[f"{field}_key_version"] = version
    return data


def serialize_employee(employee: Any, user: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": employee.id,
        "employee_code": employee.employee_code,
        "first_name": employee.first_name,
        "last_name": employee.last_name,
        "email": employee.email,
        "phone": employee.phone,
        "designation": employee.designation,
        "department_id": employee.department_id,
        "date_of_joining": employee.date_of_joining,
        "date_of_birth": employee.date_of_birth,
        "date_of_exit": employee.date_of_exit,
        "employment_type": employee.employment_type,
        "tax_regime": employee.tax_regime,
        "status": employee.status,
        "is_active": employee.is_active,
        "created_at": employee.created_at,
        "department": employee.department,
        "middle_name": getattr(employee, "middle_name", None),
        "address": getattr(employee, "address", None),
        "gender": getattr(employee, "gender", None),
        "marital_status": getattr(employee, "marital_status", None),
        "blood_group": getattr(employee, "blood_group", None),
        "nationality": getattr(employee, "nationality", None),
        "reporting_manager_id": getattr(employee, "reporting_manager_id", None),
        "position_code": getattr(employee, "position_code", None),
        "grade": getattr(employee, "grade", None),
        "work_location": getattr(employee, "work_location", None),
        "legal_entity": getattr(employee, "legal_entity", None),
        "cost_center_code": getattr(employee, "cost_center_code", None),
        "probation_end_date": getattr(employee, "probation_end_date", None),
        "emergency_contact_name": getattr(employee, "emergency_contact_name", None),
        "emergency_contact_phone": getattr(employee, "emergency_contact_phone", None),
        "confirmation_date": getattr(employee, "confirmation_date", None),
        "notice_period_days": getattr(employee, "notice_period_days", 0),
        "exit_reason": getattr(employee, "exit_reason", None),
        "exit_type": getattr(employee, "exit_type", None),
        "rehire_eligible": getattr(employee, "rehire_eligible", False),
        "user_id": getattr(employee, "user_id", None),
        "pf_eligible": getattr(employee, "pf_eligible", False),
        "esi_eligible": getattr(employee, "esi_eligible", False),
        "pf_state": getattr(employee, "pf_state", None),
        "pt_state": getattr(employee, "pt_state", None),
        "pt_registration_number": getattr(employee, "pt_registration_number", None),
        "version": getattr(employee, "version", None),
    }
    if can_view_field(user, "salary"):
        data["salary"] = employee.salary or Decimal("0")
    else:
        data["salary"] = None
    for field in ENCRYPTED_EMPLOYEE_FIELDS:
        value = _decrypt_employee_value(employee, field)
        if not can_view_field(user, field):
            value = mask(value) if value else None
        data[field] = value
    aadhaar = getattr(employee, "aadhaar_last4", None)
    if not can_view_field(user, "aadhaar_last4"):
        aadhaar = mask(aadhaar) if aadhaar else None
    data["aadhaar_last4"] = aadhaar
    return data

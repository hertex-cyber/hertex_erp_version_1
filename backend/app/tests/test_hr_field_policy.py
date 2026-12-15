"""HR privacy regression tests for field-level masking and encrypted identifiers."""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.core.crypto import encrypt
from app.modules.hr.field_policy import serialize_employee


def _employee():
    ciphertext, nonce, version = encrypt("ABCDE1234F")
    return SimpleNamespace(
        id="employee-id", employee_code="EMP-001", first_name="Test", last_name="User",
        email="test@example.com", phone="9999999999", designation="Engineer",
        department_id=None, date_of_joining=None, date_of_birth=None, date_of_exit=None,
        employment_type="full_time", tax_regime="new", status="active", is_active=True,
        created_at=datetime.now(timezone.utc), department=None, salary=Decimal("50000.00"),
        bank_account_ciphertext=None, bank_account_nonce=None, bank_account_key_version=None,
        pan_number_ciphertext=ciphertext, pan_number_nonce=nonce, pan_number_key_version=version,
        uan_number_ciphertext=None, uan_number_nonce=None, uan_number_key_version=None,
        pf_number_ciphertext=None, pf_number_nonce=None, pf_number_key_version=None,
        esic_number_ciphertext=None, esic_number_nonce=None, esic_number_key_version=None,
        aadhaar_last4="1234",
    )


def test_employee_salary_and_pan_are_masked_without_sensitive_permission():
    employee = _employee()
    user = SimpleNamespace(is_superuser=False, permissions={})
    result = serialize_employee(employee, user)
    assert result["salary"] is None
    assert result["pan_number"] != "ABCDE1234F"
    assert result["aadhaar_last4"] != "1234"


def test_employee_sensitive_fields_are_available_to_superuser():
    employee = _employee()
    user = SimpleNamespace(is_superuser=True, permissions={})
    result = serialize_employee(employee, user)
    assert result["salary"] == Decimal("50000.00")
    assert result["pan_number"] == "ABCDE1234F"
    assert result["aadhaar_last4"] == "1234"

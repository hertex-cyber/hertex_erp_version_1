from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.crm.models import Contact, Lead


@pytest.mark.asyncio
async def test_contact_import_preview_and_commit(client, auth):
    marker = uuid4().hex[:8]
    existing = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={
            "first_name": "Existing",
            "last_name": "Contact",
            "email": f"existing-contact-{marker}@example.com",
            "phone": f"+91 98{marker[:6]} 0002",
        },
    )
    assert existing.status_code == 201, existing.text
    existing_id = existing.json()["id"]

    rows = [
        {
            "first_name": "Imported",
            "last_name": "New",
            "email": f"new-contact-{marker}@example.com",
            "phone": f"+9197{marker[:6]}0001",
            "company": "Aurora Boutique Pvt Ltd",
            "whatsapp_opt_in": "yes",
            "notes": "CSV import",
        },
        {
            "full_name": "Duplicate Existing",
            "email": f"existing-contact-{marker}@example.com",
        },
        {
            "first_name": "Duplicate In File",
            "email": f"new-contact-{marker}@example.com",
        },
        {"first_name": ""},
    ]
    payload = {"filename": "contacts.csv", "rows": rows}
    preview = await client.post(
        "/api/v1/crm/intake/contacts/preview", headers=auth, json=payload
    )
    assert preview.status_code == 201, preview.text
    body = preview.json()
    assert body["row_count"] == 4
    assert body["valid_count"] == 1
    assert body["duplicate_count"] == 2
    assert body["invalid_count"] == 1
    assert [row["status"] for row in body["rows"]] == [
        "valid",
        "duplicate",
        "duplicate",
        "invalid",
    ]
    assert body["rows"][1]["duplicate_contact_id"] == existing_id

    imported = await client.post(
        "/api/v1/crm/intake/contacts/import", headers=auth, json=payload
    )
    assert imported.status_code == 200, imported.text
    result = imported.json()
    assert result["created_count"] == 1
    assert result["duplicate_count"] == 2
    assert result["invalid_count"] == 1

    async with AsyncSessionLocal() as db:
        contact = await db.scalar(
            select(Contact).where(Contact.email == f"new-contact-{marker}@example.com")
        )
        assert contact is not None
        assert contact.first_name == "Imported"
        assert contact.last_name == "New"
        assert contact.company_id is not None
        assert contact.whatsapp_opt_in is True
        assert contact.dedupe_key == f"email:new-contact-{marker}@example.com"


@pytest.mark.asyncio
async def test_manual_duplicate_validation_across_leads_and_contacts(client, auth):
    marker = uuid4().hex[:8]
    email = f"guard-{marker}@example.com"
    contact = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={"first_name": "Guard", "email": email},
    )
    assert contact.status_code == 201, contact.text

    duplicate_contact = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={"first_name": "Guard Copy", "email": email},
    )
    assert duplicate_contact.status_code == 409, duplicate_contact.text

    lead_vs_contact = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": "Guard Lead", "email": email},
    )
    assert lead_vs_contact.status_code == 409, lead_vs_contact.text

    lead_email = f"lead-guard-{marker}@example.com"
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": "Guard Lead", "email": lead_email},
    )
    assert lead.status_code == 201, lead.text

    contact_vs_lead = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={"first_name": "Guard Contact", "email": lead_email},
    )
    assert contact_vs_lead.status_code == 409, contact_vs_lead.text


@pytest.mark.asyncio
async def test_lead_import_skips_existing_contact(client, auth):
    marker = uuid4().hex[:8]
    email = f"lead-cross-{marker}@example.com"
    contact = await client.post(
        "/api/v1/crm/contacts",
        headers=auth,
        json={"first_name": "Cross", "email": email},
    )
    assert contact.status_code == 201, contact.text
    contact_id = contact.json()["id"]

    payload = {
        "filename": "leads-cross.csv",
        "idempotency_key": f"cross-{uuid4().hex}",
        "rows": [{"name": "Cross Lead", "email": email}],
    }
    preview = await client.post(
        "/api/v1/crm/intake/import/preview", headers=auth, json=payload
    )
    assert preview.status_code == 201, preview.text
    body = preview.json()
    assert body["valid_count"] == 0
    assert body["duplicate_count"] == 1
    assert body["rows"][0]["status"] == "duplicate"
    assert body["rows"][0]["duplicate_entity"] == "contact"
    assert body["rows"][0]["duplicate_contact_id"] == contact_id

    committed = await client.post(
        "/api/v1/crm/intake/import/commit",
        headers=auth,
        json={"batch_id": body["batch_id"]},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["committed_count"] == 0
    async with AsyncSessionLocal() as db:
        from app.modules.crm.models import Lead

        lead = await db.scalar(select(Lead).where(Lead.email == email))
        assert lead is None


@pytest.mark.asyncio
async def test_contact_import_skips_existing_lead(client, auth):
    marker = uuid4().hex[:8]
    email = f"contact-cross-{marker}@example.com"
    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={"name": "Cross Lead", "email": email},
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    preview = await client.post(
        "/api/v1/crm/intake/contacts/preview",
        headers=auth,
        json={"filename": "contacts-cross.csv", "rows": [{"first_name": "Cross", "email": email}]},
    )
    assert preview.status_code == 201, preview.text
    body = preview.json()
    assert body["valid_count"] == 0
    assert body["duplicate_count"] == 1
    assert body["rows"][0]["duplicate_entity"] == "lead"
    assert body["rows"][0]["duplicate_lead_id"] == lead_id

    imported = await client.post(
        "/api/v1/crm/intake/contacts/import",
        headers=auth,
        json={"filename": "contacts-cross.csv", "rows": [{"first_name": "Cross", "email": email}]},
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["created_count"] == 0
    async with AsyncSessionLocal() as db:
        contact = await db.scalar(select(Contact).where(Contact.email == email))
        assert contact is None


@pytest.mark.asyncio
async def test_lead_conversion_reuses_existing_contact_and_company(client, auth):
    marker = uuid4().hex[:8]
    company_name = f"Reuse Co {marker}"
    email = f"reuse-{marker}@example.com"
    phone = f"+9196{marker[:6]}0003"
    company = await client.post(
        "/api/v1/crm/companies",
        headers=auth,
        json={"name": company_name},
    )
    assert company.status_code == 201, company.text
    company_id = company.json()["id"]

    lead = await client.post(
        "/api/v1/crm/leads",
        headers=auth,
        json={
            "name": "Reuse Lead",
            "company_name": company_name,
            "email": email,
            "phone": phone,
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    async with AsyncSessionLocal() as db:
        lead_row = await db.scalar(select(Lead).where(Lead.id == UUID(lead_id)))
        assert lead_row is not None
        existing_contact = Contact(
            tenant_id=lead_row.tenant_id,
            created_by_id=lead_row.created_by_id,
            company_id=UUID(company_id),
            first_name="Reuse",
            last_name="Contact",
            email=email,
            phone=phone,
            dedupe_key=f"email:{email}",
        )
        db.add(existing_contact)
        await db.commit()
        await db.refresh(existing_contact)
        existing_contact_id = str(existing_contact.id)

    converted = await client.post(
        f"/api/v1/crm/leads/{lead_id}/convert",
        headers=auth,
        json={"deal_name": "Reuse opportunity"},
    )
    assert converted.status_code == 200, converted.text
    result = converted.json()
    assert result["contact_id"] == existing_contact_id
    assert result["company_id"] == company_id
    async with AsyncSessionLocal() as db:
        contacts = (
            await db.scalars(select(Contact).where(Contact.email == email))
        ).all()
        assert len(contacts) == 1

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import JSON, Column, MetaData, Table, text
from sqlalchemy.dialects import sqlite

from app.db.schema_sync import _default_sql, repair_json_list_defaults
from app.db.session import engine
from app.modules.identity.schemas import RoleRead, UserRead


def test_default_sql_uses_list_literal_for_list_json_defaults():
    conn = SimpleNamespace(dialect=sqlite.dialect())
    table = Table(
        "sample",
        MetaData(),
        Column("items", JSON, nullable=False, default=list),
        Column("payload", JSON, nullable=False, default=dict),
    )
    assert _default_sql(conn, table.c["items"]) == "'[]'"
    assert _default_sql(conn, table.c["payload"]) == "'{}'"


def test_read_schemas_coerce_legacy_dict_menu_keys():
    role = RoleRead.model_validate(
        {
            "id": uuid4(),
            "name": "Legacy Role",
            "slug": "legacy-role",
            "description": "",
            "is_system": False,
            "menu_keys": {},
        }
    )
    assert role.menu_keys == []

    user = UserRead.model_validate(
        {
            "id": uuid4(),
            "email": "legacy@example.com",
            "full_name": "Legacy User",
            "is_active": True,
            "is_superuser": False,
            "is_verified": True,
            "created_at": "2026-01-01T00:00:00Z",
            "menu_keys": {},
        }
    )
    assert user.menu_keys == []


@pytest.mark.anyio
async def test_schema_sync_repairs_legacy_json_list_defaults(client):
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET menu_keys = '{}' WHERE email = 'admin@hertex.dev'")
        )
        repaired = await conn.run_sync(repair_json_list_defaults)
    assert "users.menu_keys:1" in repaired

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@hertex.dev", "password": "Admin@12345"},
    )
    assert response.status_code == 200
    assert response.json()["user"]["menu_keys"] == []

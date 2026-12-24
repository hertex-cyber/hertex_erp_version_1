from sqlalchemy import select

from app.db.seed import sync_rbac
from app.db.session import AsyncSessionLocal
from app.modules.identity.models import Permission, Role


async def test_rbac_sync_restores_builtin_role_permissions_without_seeding_demo():
    async with AsyncSessionLocal() as db:
        role = await db.scalar(
            select(Role).where(Role.slug == "tenant_admin", Role.tenant_id.is_(None))
        )
        permission = await db.scalar(
            select(Permission).where(Permission.code == "ai_calling.setting.read")
        )
        assert role is not None and permission is not None
        original_ids = {item.id for item in role.permissions}
        assert permission.id in original_ids
        role.permissions = [item for item in role.permissions if item.id != permission.id]
        await db.commit()

    async with AsyncSessionLocal() as db:
        role = await db.scalar(
            select(Role).where(Role.slug == "tenant_admin", Role.tenant_id.is_(None))
        )
        assert role is not None
        assert permission.id not in {item.id for item in role.permissions}

    summary = await sync_rbac()
    assert summary["tenant_admin_permissions"] == len(original_ids)

    async with AsyncSessionLocal() as db:
        role = await db.scalar(
            select(Role).where(Role.slug == "tenant_admin", Role.tenant_id.is_(None))
        )
        assert role is not None
        assert original_ids <= {item.id for item in role.permissions}

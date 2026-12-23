"""Prepare the database before the server process starts."""

import asyncio
import logging

from sqlalchemy import inspect

from app.core.config import settings

logger = logging.getLogger("hertex.db.prepare")


def _run_alembic_upgrade() -> None:
    from pathlib import Path

    from alembic.config import Config

    from alembic import command

    backend_dir = Path(__file__).resolve().parents[2]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    command.upgrade(config, "head")


async def prepare_database() -> None:
    from app.db.session import engine

    try:
        async with engine.connect() as conn:
            tables = await conn.run_sync(lambda connection: inspect(connection).get_table_names())
        app_tables = [table for table in tables if table != "alembic_version"]
        if app_tables:
            if settings.AUTO_CREATE_TABLES or settings.ENVIRONMENT == "development":
                logger.info(
                    "database.schema.deferred_to_app tables=%s",
                    len(app_tables),
                )
                return
            await asyncio.to_thread(_run_alembic_upgrade)
            logger.info("database.migrations.complete")
            return
        await asyncio.to_thread(_run_alembic_upgrade)
        logger.info("database.migrations.complete")
    finally:
        await engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(prepare_database())


if __name__ == "__main__":
    main()

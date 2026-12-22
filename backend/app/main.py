import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.middleware import CorrelationIdMiddleware, SecurityHeadersMiddleware
from app.db.schema_sync import sync_schema
from app.db.session import engine

logger = logging.getLogger("hertex")


def _stamp_alembic_head() -> None:
    from alembic.config import Config

    from alembic import command

    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    config.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))
    command.stamp(config, "head")


async def bootstrap_database() -> None:
    sync_existing_schema = settings.AUTO_CREATE_TABLES or settings.ENVIRONMENT == "development"
    if sync_existing_schema:
        async with engine.begin() as conn:
            added = await conn.run_sync(sync_schema)
        logger.info("database.tables.ready added_columns=%s", len(added))
        if settings.ENVIRONMENT != "test":
            try:
                await asyncio.to_thread(_stamp_alembic_head)
            except Exception:
                logger.exception("database.alembic_stamp_failed")
    if settings.AUTO_SEED:
        from app.db.seed import seed_all

        await seed_all()
        logger.info("database.seed.complete")


@asynccontextmanager
async def lifespan(_: FastAPI):
    import app.core.subscribers  # noqa: F401

    await bootstrap_database()
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        openapi_url=f"{settings.API_V1_STR}/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(CorrelationIdMiddleware)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_V1_STR)

    @app.get("/health", tags=["System"])
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": settings.PROJECT_NAME,
            "version": settings.VERSION,
            "environment": settings.ENVIRONMENT,
        }

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {"service": settings.PROJECT_NAME, "docs": "/docs", "health": "/health"}

    return CORSMiddleware(
        app=app,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


app = create_app()

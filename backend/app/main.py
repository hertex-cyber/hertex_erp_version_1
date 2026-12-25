import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.middleware import CorrelationIdMiddleware, SecurityHeadersMiddleware
from app.db.schema_sync import stamp_alembic_head, sync_schema
from app.db.session import engine

logger = logging.getLogger("hertex")


async def _repair_schema_background() -> None:
    try:
        async with engine.connect() as raw_conn:
            conn = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
            added = await conn.run_sync(sync_schema)
        logger.info("database.tables.ready added_columns=%s", len(added))
        if settings.ENVIRONMENT != "test":
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(stamp_alembic_head)
            except Exception:
                logger.exception("database.alembic_stamp_failed")
    except Exception:
        logger.exception("database.schema_repair_failed")


async def bootstrap_database() -> None:
    sync_existing_schema = settings.AUTO_CREATE_TABLES or settings.ENVIRONMENT == "development"
    if sync_existing_schema:
        asyncio.create_task(_repair_schema_background())
    if settings.AUTO_SEED:
        from app.db.seed import seed_all

        await seed_all()
        logger.info("database.seed.complete")
    elif settings.RBAC_SYNC_ON_STARTUP:
        from app.db.seed import sync_rbac

        summary = await sync_rbac()
        logger.info(
            "database.rbac.synced permissions=%s roles=%s tenant_admin_permissions=%s",
            summary["permissions"],
            summary["roles"],
            summary["tenant_admin_permissions"],
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    import app.core.subscribers  # noqa: F401

    await bootstrap_database()
    worker_task: asyncio.Task[None] | None = None
    if settings.AI_CALLING_WORKER_IN_APP:
        from app.modules.ai_calling.worker_runtime import run_worker_loop

        worker_task = asyncio.create_task(
            run_worker_loop(settings.AI_CALLING_WORKER_POLL_SECONDS)
        )
    try:
        yield
    finally:
        if worker_task is not None:
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task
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
            "build": "schema-sync-5",
        }

    @app.get("/health/ready", tags=["System"])
    async def readiness():
        checks = {"database": "ok", "redis": "unavailable"}
        status_code = 200
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:
            logger.exception("health.readiness.database_failed")
            checks["database"] = "error"
            status_code = 503
        try:
            from redis.asyncio import from_url as redis_from_url

            redis_client = redis_from_url(
                settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1
            )
            try:
                await redis_client.ping()
                checks["redis"] = "ok"
            finally:
                await redis_client.aclose()
        except Exception:
            logger.warning("health.readiness.redis_unavailable")
            if settings.READINESS_REQUIRE_REDIS:
                checks["redis"] = "error"
                status_code = 503
            else:
                checks["redis"] = "unavailable"
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "ok" if status_code == 200 else "unavailable",
                "service": settings.PROJECT_NAME,
                "version": settings.VERSION,
                "environment": settings.ENVIRONMENT,
                "checks": checks,
            },
        )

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

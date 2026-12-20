import logging
import re
import time

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.correlation import (
    get_correlation_id,
    new_correlation_id,
    reset_correlation_id,
    set_correlation_id,
)

request_logger = logging.getLogger("hertex.request")
CORRELATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _incoming_correlation_id(scope: Scope) -> str | None:
    headers = Headers(scope=scope)
    candidate = headers.get("x-correlation-id") or headers.get("x-request-id")
    if candidate and CORRELATION_ID_PATTERN.fullmatch(candidate):
        return candidate
    return None


class CorrelationIdMiddleware:
    """Assigns a correlation ID per request and echoes it on the response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        correlation_id = _incoming_correlation_id(scope) or new_correlation_id()
        token = set_correlation_id(correlation_id)
        started = time.perf_counter()
        status_code: int | None = None

        async def send_with_correlation(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Correlation-ID"] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_correlation)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            request_logger.info(
                "http.request method=%s path=%s status=%s duration_ms=%s",
                scope.get("method"),
                scope.get("path"),
                status_code,
                duration_ms,
                extra={
                    "correlation_id": correlation_id,
                    "http_method": scope.get("method"),
                    "http_path": scope.get("path"),
                    "http_status": status_code,
                    "duration_ms": duration_ms,
                },
            )
            reset_correlation_id(token)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
                if not settings.cookie_secure:
                    headers["Cache-Control"] = "no-store"
                else:
                    headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def current_correlation_id() -> str | None:
    return get_correlation_id()

import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any, Optional
from uuid import uuid4

from app.modules.ai_calling.provider_contract import (
    CallingProvider,
    ProviderCallRequest,
    ProviderCallResult,
    ProviderError,
    ProviderStatusResult,
    ProviderTerminationResult,
    ProviderWebhookEvent,
)

SANDBOX_STATES = {
    "queued",
    "dispatching",
    "ringing",
    "in_progress",
    "completed",
    "failed",
    "busy",
    "no_answer",
    "cancelled",
}


class SandboxProvider(CallingProvider):
    """Local/sandbox provider for tests and integration development."""

    name = "sandbox"
    label = "Sandbox Telephony"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        self.credentials = credentials
        self.config = config
        self.webhook_secret = str(credentials.get("webhook_secret") or "")

    async def validate_credentials(
        self, credentials: dict[str, Any], config: dict[str, Any]
    ) -> dict[str, Any]:
        secret = str(credentials.get("webhook_secret") or "")
        if len(secret) < 8:
            raise ProviderError(
                "Sandbox webhook_secret must be at least 8 characters",
                code="provider_config_incomplete",
                transient=False,
            )
        return {"mode": "sandbox"}

    async def initiate_call(self, request: ProviderCallRequest) -> ProviderCallResult:
        provider_call_id = f"sbx_{uuid4().hex}"
        return ProviderCallResult(
            provider_call_id=provider_call_id,
            status="ringing",
            raw={"sandbox": True, "reference": request.reference},
        )

    async def get_call_status(self, provider_call_id: str) -> ProviderStatusResult:
        if not provider_call_id.startswith("sbx_"):
            raise ProviderError(
                "Unknown sandbox call id",
                code="provider_call_not_found",
                transient=False,
            )
        return ProviderStatusResult(
            provider_call_id=provider_call_id, status="ringing", duration_seconds=0
        )

    async def terminate_call(
        self, provider_call_id: str
    ) -> ProviderTerminationResult:
        return ProviderTerminationResult(
            provider_call_id=provider_call_id, status="cancelled"
        )

    def parse_webhook(
        self,
        *,
        body: bytes,
        headers: Mapping[str, str],
        url: str,
        form: Optional[Mapping[str, str]] = None,
    ) -> ProviderWebhookEvent:
        if not self.webhook_secret:
            raise ProviderError(
                "Sandbox webhook secret is not configured",
                code="provider_config_incomplete",
                transient=False,
            )
        normalized_headers = {key.lower(): value for key, value in headers.items()}
        provided = normalized_headers.get("x-sandbox-signature", "")
        if provided.startswith("sha256="):
            provided = provided[7:]
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        if not provided or not hmac.compare_digest(provided, expected):
            raise ProviderError(
                "Invalid sandbox webhook signature",
                code="webhook_signature_invalid",
                transient=False,
            )
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderError(
                "Invalid sandbox webhook payload",
                code="webhook_invalid",
                transient=False,
            ) from exc
        provider_call_id = str(data.get("provider_call_id") or "")
        status = str(data.get("status") or "").lower()
        if not provider_call_id or status not in SANDBOX_STATES:
            raise ProviderError(
                "Sandbox webhook requires provider_call_id and a valid status",
                code="webhook_invalid",
                transient=False,
            )
        event_key = str(
            data.get("event_key")
            or f"sandbox:{provider_call_id}:{status}:{data.get('sequence', 0)}"
        )
        return ProviderWebhookEvent(
            provider_call_id=provider_call_id,
            status=status,
            event_key=event_key,
            raw=data,
        )


def build_sandbox_provider(
    credentials: dict[str, Any], config: dict[str, Any]
) -> SandboxProvider:
    return SandboxProvider(credentials, config)

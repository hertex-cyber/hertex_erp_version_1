import base64
import hashlib
import hmac
from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

from app.core.config import settings
from app.modules.ai_calling.provider_contract import (
    CallingProvider,
    ProviderCallRequest,
    ProviderCallResult,
    ProviderError,
    ProviderStatusResult,
    ProviderTerminationResult,
    ProviderWebhookEvent,
)

TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"
STATUS_MAP = {
    "queued": "queued",
    "initiated": "dispatching",
    "ringing": "ringing",
    "in-progress": "in_progress",
    "completed": "completed",
    "busy": "busy",
    "no-answer": "no_answer",
    "failed": "failed",
    "canceled": "cancelled",
    "cancelled": "cancelled",
}


class TwilioProvider(CallingProvider):
    """Production Twilio Programmable Voice adapter using signed status callbacks."""

    name = "twilio"
    label = "Twilio Programmable Voice"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        self.credentials = credentials
        self.config = config
        self.account_sid = str(credentials.get("account_sid") or "").strip()
        self.auth_token = str(credentials.get("auth_token") or "").strip()
        self.from_number = str(config.get("from_number") or "").strip() or None
        self.api_base = str(config.get("api_base") or TWILIO_API_BASE).rstrip("/")
        self.timeout = float(config.get("http_timeout_seconds") or 15.0)

    def _require_auth(self) -> None:
        if not self.account_sid or not self.auth_token:
            raise ProviderError(
                "Twilio account_sid and auth_token are required",
                code="provider_config_incomplete",
                transient=False,
            )

    def _url(self, path: str) -> str:
        return f"{self.api_base}/Accounts/{self.account_sid}/{path.lstrip('/')}"

    async def _request(
        self, method: str, url: str, **kwargs: Any
    ) -> dict[str, Any]:
        self._require_auth()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(
                    method, url, auth=(self.account_sid, self.auth_token), **kwargs
                )
        except httpx.HTTPError as exc:
            raise ProviderError(
                "Twilio request failed due to a network error",
                code="provider_network_error",
                transient=True,
            ) from exc
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.is_success:
            return payload if isinstance(payload, dict) else {}
        transient = response.status_code == 429 or response.status_code >= 500
        if response.status_code in {401, 403}:
            code = "provider_auth_failed"
            message = "Twilio credentials were rejected"
        elif transient:
            code = "provider_unavailable"
            message = "Twilio is temporarily unavailable"
        else:
            code = "provider_request_rejected"
            message = str(payload.get("message") or "Twilio rejected the request")[:500]
        raise ProviderError(
            message,
            code=code,
            transient=transient,
            status_code=response.status_code,
        )

    @staticmethod
    def _map_status(value: str) -> str:
        status = STATUS_MAP.get((value or "").strip().lower())
        if status is None:
            raise ProviderError(
                f"Unsupported Twilio call status: {value}",
                code="provider_invalid_status",
                transient=False,
            )
        return status

    async def validate_credentials(
        self, credentials: dict[str, Any], config: dict[str, Any]
    ) -> dict[str, Any]:
        self._require_auth()
        data = await self._request("GET", self._url(".json"))
        if data.get("status") not in {None, "active"}:
            raise ProviderError(
                "Twilio account is not active",
                code="provider_account_inactive",
                transient=False,
            )
        return {"account_status": data.get("status", "active")}

    async def initiate_call(self, request: ProviderCallRequest) -> ProviderCallResult:
        self._require_auth()
        from_number = request.from_number or self.from_number
        if not from_number:
            raise ProviderError(
                "A Twilio from_number is required",
                code="provider_config_incomplete",
                transient=False,
            )
        voice_url = str(
            request.metadata.get("voice_url") or self.config.get("voice_url") or ""
        ).strip()
        if not voice_url:
            raise ProviderError(
                "Twilio voice_url is required to initiate calls",
                code="provider_config_incomplete",
                transient=False,
            )
        form: list[tuple[str, str]] = [
            ("To", request.to_number),
            ("From", from_number),
            ("Url", voice_url),
            ("Timeout", str(int(self.config.get("ring_timeout_seconds") or 30))),
        ]
        if request.callback_url:
            form.append(("StatusCallback", request.callback_url))
            for event in ("initiated", "ringing", "answered", "completed"):
                form.append(("StatusCallbackEvent", event))
        data = await self._request(
            "POST",
            self._url("Calls.json"),
            content=urlencode(form),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        sid = data.get("sid")
        if not sid:
            raise ProviderError(
                "Twilio did not return a call SID",
                code="provider_invalid_response",
                transient=True,
            )
        return ProviderCallResult(
            provider_call_id=str(sid),
            status=self._map_status(str(data.get("status") or "queued")),
            raw=data,
        )

    async def get_call_status(self, provider_call_id: str) -> ProviderStatusResult:
        data = await self._request("GET", self._url(f"Calls/{provider_call_id}.json"))
        return ProviderStatusResult(
            provider_call_id=provider_call_id,
            status=self._map_status(str(data.get("status") or "queued")),
            duration_seconds=int(data.get("duration") or 0),
            raw=data,
        )

    async def terminate_call(
        self, provider_call_id: str
    ) -> ProviderTerminationResult:
        data = await self._request(
            "POST",
            self._url(f"Calls/{provider_call_id}.json"),
            content=urlencode({"Status": "canceled"}),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        return ProviderTerminationResult(
            provider_call_id=provider_call_id,
            status=self._map_status(str(data.get("status") or "canceled")),
            raw=data,
        )

    @staticmethod
    def _signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
        payload = url + "".join(f"{key}{params[key]}" for key in sorted(params))
        digest = hmac.new(
            auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1
        ).digest()
        return base64.b64encode(digest).decode("ascii")

    def parse_webhook(
        self,
        *,
        body: bytes,
        headers: Mapping[str, str],
        url: str,
        form: Optional[Mapping[str, str]] = None,
    ) -> ProviderWebhookEvent:
        self._require_auth()
        params = dict(form or {})
        normalized_headers = {key.lower(): value for key, value in headers.items()}
        provided = normalized_headers.get("x-twilio-signature", "")
        expected = self._signature(self.auth_token, url, params)
        if not provided or not hmac.compare_digest(provided, expected):
            raise ProviderError(
                "Invalid Twilio webhook signature",
                code="webhook_signature_invalid",
                transient=False,
            )
        provider_call_id = params.get("CallSid") or ""
        if not provider_call_id:
            raise ProviderError(
                "Twilio callback is missing CallSid",
                code="webhook_invalid",
                transient=False,
            )
        raw_status = params.get("CallStatus") or ""
        status = self._map_status(raw_status)
        return ProviderWebhookEvent(
            provider_call_id=provider_call_id,
            status=status,
            event_key=f"twilio:{provider_call_id}:{raw_status}",
            raw=params,
        )


def build_twilio_provider(
    credentials: dict[str, Any], config: dict[str, Any]
) -> TwilioProvider:
    merged_config = {
        "http_timeout_seconds": settings.INTEGRATION_HTTP_TIMEOUT_SECONDS,
        **config,
    }
    return TwilioProvider(credentials, merged_config)

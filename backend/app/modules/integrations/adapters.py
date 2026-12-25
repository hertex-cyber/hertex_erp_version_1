"""Outbound channel adapters used by the Engage bridge."""

import logging
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger("hertex.engage_bridge")


@dataclass(slots=True)
class DeliveryResult:
    status: str
    external_id: Optional[str] = None
    detail: str = ""
    error_code: Optional[str] = None
    retryable: bool = False
    retry_after_seconds: Optional[int] = None


class WhatsAppCloudAdapter:
    """Meta WhatsApp Cloud API adapter with explicit tenant credentials."""

    channel = "whatsapp"

    def __init__(
        self,
        *,
        token: str | None = None,
        phone_number_id: str | None = None,
        api_base: str | None = None,
        api_version: str | None = None,
        simulated: bool | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.token = token or settings.WHATSAPP_TOKEN
        self.phone_number_id = phone_number_id or settings.WHATSAPP_PHONE_NUMBER_ID
        self.api_base = (api_base or settings.WHATSAPP_API_BASE).rstrip("/")
        self.api_version = api_version or settings.WHATSAPP_API_VERSION
        self.simulated = settings.WHATSAPP_SIMULATED if simulated is None else simulated
        self.last_error_code: str | None = None
        self.last_retryable: bool = False
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.token and self.phone_number_id)

    def _template_payload(
        self,
        to: str,
        *,
        name: str,
        language: str = "en",
        components: Optional[list[dict[str, Any]]] = None,
        body: str = "",
    ) -> dict[str, Any]:
        if components is None:
            components = (
                [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": body}],
                    }
                ]
                if body
                else []
            )
        template: dict[str, Any] = {
            "name": name,
            "language": {"code": language},
        }
        if components:
            template["components"] = components
        return {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": template,
        }

    def _payload(
        self,
        to: str,
        body: str,
        template: str | None,
        *,
        language: str = "en",
        components: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        if template:
            return self._template_payload(
                to,
                name=template,
                language=language,
                components=components,
                body=body,
            )
        return {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": body},
        }

    async def _post(self, payload: dict[str, Any]) -> DeliveryResult:
        if self.simulated:
            return DeliveryResult(
                status="simulated",
                detail="WhatsApp simulated mode is enabled; message was not sent",
            )
        if not self.configured:
            return DeliveryResult(
                status="simulated",
                detail="WhatsApp credentials are not configured; message was not sent",
            )
        url = f"{self.api_base}/{self.api_version}/{self.phone_number_id}/messages"
        headers = {"Authorization": f"Bearer {self.token}"}
        try:
            async with httpx.AsyncClient(timeout=15, transport=self._transport) as client:
                response = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            logger.warning("WhatsApp send failed: %s", exc)
            self.last_retryable = True
            return DeliveryResult(
                status="failed",
                detail=f"Network error: {exc}",
                error_code="network_error",
                retryable=True,
            )

        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.is_success:
            provider_id = (data.get("messages") or [{}])[0].get("id")
            return DeliveryResult(
                status="sent",
                external_id=provider_id,
                detail="Delivered to WhatsApp Cloud API",
            )
        error = data.get("error") or {}
        detail = error.get("message") or f"HTTP {response.status_code}"
        error_code = str(
            error.get("code") or error.get("error_subcode") or f"http_{response.status_code}"
        )
        retryable = response.status_code == 429 or response.status_code >= 500
        retry_after = None
        retry_after_raw = response.headers.get("retry-after")
        if retry_after_raw:
            try:
                retry_after = max(0, int(float(retry_after_raw)))
            except (TypeError, ValueError):
                retry_after = None
        self.last_error_code = error_code
        self.last_retryable = retryable
        logger.warning("WhatsApp send rejected: %s (%s)", detail, error_code)
        return DeliveryResult(
            status="failed",
            detail=detail,
            error_code=error_code,
            retryable=retryable,
            retry_after_seconds=retry_after,
        )

    async def send(
        self,
        *,
        to: str,
        body: str = "",
        template: str | None = None,
        language: str = "en",
        components: Optional[list[dict[str, Any]]] = None,
    ) -> DeliveryResult:
        return await self._post(
            self._payload(
                to, body, template, language=language, components=components
            )
        )

    async def send_template(
        self,
        *,
        to: str,
        name: str,
        language: str = "en",
        components: Optional[list[dict[str, Any]]] = None,
    ) -> DeliveryResult:
        return await self._post(
            self._template_payload(
                to, name=name, language=language, components=components
            )
        )

    async def graph_request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if not self.token:
            raise RuntimeError("WhatsApp access token is not configured")
        url = f"{self.api_base}/{self.api_version}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx.AsyncClient(timeout=20, transport=self._transport) as client:
            response = await client.request(
                method.upper(), url, headers=headers, params=params, json=json_body
            )
        try:
            data = response.json()
        except ValueError:
            data = {}
        if not response.is_success or (isinstance(data, dict) and data.get("error")):
            error = data.get("error") if isinstance(data, dict) else {}
            detail = (error or {}).get("message") or f"Meta Graph API HTTP {response.status_code}"
            raise RuntimeError(str(detail))
        if not isinstance(data, dict):
            return {}
        return data


class MetaLeadAdapter:
    channel = "meta_lead_ads"

    def __init__(self, *, token: str | None = None) -> None:
        self.token = token or settings.META_ACCESS_TOKEN or settings.WHATSAPP_TOKEN
        self.api_base = "https://graph.facebook.com"
        self.api_version = settings.META_GRAPH_API_VERSION

    @property
    def configured(self) -> bool:
        return bool(self.token)

    async def fetch(self, leadgen_id: str) -> dict[str, Any] | None:
        if not self.configured:
            return None
        url = f"{self.api_base}/{self.api_version}/{leadgen_id}"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get(
                    url,
                    headers={"Authorization": f"Bearer {self.token}"},
                    params={"fields": "field_data,created_time"},
                )
        except httpx.HTTPError as exc:
            logger.warning("Meta lead fetch failed: %s", exc)
            return None
        try:
            data = response.json()
        except ValueError:
            return None
        return data if response.is_success and isinstance(data, dict) else None

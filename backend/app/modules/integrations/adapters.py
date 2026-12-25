"""Outbound channel adapters used by the Engage bridge."""

import logging
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger("hertex.engage_bridge")

WHATSAPP_MESSAGE_TYPES = {"text", "buttons", "carousel", "catalogue"}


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

    @staticmethod
    def _text_payload(to: str, body: str) -> dict[str, Any]:
        return {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": body},
        }

    @staticmethod
    def _template_payload(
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
        return self._text_payload(to, body)

    @staticmethod
    def _reply_buttons(buttons: list[Any]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for index, button in enumerate(buttons[:3]):
            if isinstance(button, dict):
                button_id = str(button.get("id") or f"option_{index + 1}")
                title = str(button.get("title") or button_id)
            else:
                button_id = f"option_{index + 1}"
                title = str(button)
            result.append(
                {
                    "type": "reply",
                    "reply": {"id": button_id[:200], "title": title[:20]},
                }
            )
        return result

    @staticmethod
    def _interactive_payload(
        to: str,
        body: str,
        *,
        buttons: list[Any] | None = None,
        sections: list[Any] | None = None,
        button_label: str = "Choose an option",
        image_url: str | None = None,
    ) -> dict[str, Any]:
        if sections:
            interactive: dict[str, Any] = {
                "type": "list",
                "body": {"text": body},
                "action": {
                    "button": button_label[:20],
                    "sections": sections,
                },
            }
        else:
            interactive = {
                "type": "button",
                "body": {"text": body},
                "action": {"buttons": WhatsAppCloudAdapter._reply_buttons(buttons or [])},
            }
        if image_url:
            interactive["header"] = {"type": "image", "image": {"link": image_url}}
        return {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "interactive",
            "interactive": interactive,
        }

    @staticmethod
    def build_payloads(
        to: str, body: str, template: str | None, message: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        """Translate a flow block into one or more WhatsApp Cloud API payloads."""
        if template:
            return [WhatsAppCloudAdapter._template_payload(to, name=template, body=body)]
        spec = message or {}
        message_type = str(spec.get("type") or "text").lower()
        if message_type == "buttons":
            buttons = spec.get("buttons") or []
            if buttons:
                return [
                    WhatsAppCloudAdapter._interactive_payload(
                        to,
                        str(spec.get("body") or body),
                        buttons=buttons,
                        image_url=spec.get("image_url"),
                    )
                ]
        elif message_type == "carousel":
            cards = [card for card in (spec.get("cards") or []) if isinstance(card, dict)]
            if cards:
                payloads: list[dict[str, Any]] = []
                for index, card in enumerate(cards):
                    button = card.get("button") or {
                        "id": f"card_{index + 1}",
                        "title": "View",
                    }
                    payloads.append(
                        WhatsAppCloudAdapter._interactive_payload(
                            to,
                            str(card.get("body") or card.get("title") or body),
                            buttons=[button],
                            image_url=card.get("image_url"),
                        )
                    )
                return payloads
        elif message_type == "catalogue":
            products = spec.get("products") or []
            rows: list[dict[str, Any]] = []
            for index, product in enumerate(products):
                if isinstance(product, dict):
                    rows.append(
                        {
                            "id": str(product.get("id") or product.get("sku") or f"product_{index + 1}")[:200],
                            "title": str(product.get("title") or product.get("name") or f"Product {index + 1}")[:24],
                        }
                    )
                else:
                    rows.append({"id": str(product)[:200], "title": str(product)[:24]})
            catalog_id = str(spec.get("catalog_id") or "").strip()
            if catalog_id and len(rows) == 1 and not spec.get("sections"):
                return [
                    {
                        "messaging_product": "whatsapp",
                        "to": to,
                        "type": "product",
                        "product": {
                            "product_catalog_id": catalog_id,
                            "body": str(spec.get("body") or body),
                            "product_retailer_id": rows[0]["id"],
                        },
                    }
                ]
            sections = spec.get("sections") or ([{"title": "Products", "rows": rows}] if rows else [])
            if sections:
                return [
                    WhatsAppCloudAdapter._interactive_payload(
                        to,
                        str(spec.get("body") or body),
                        sections=sections,
                        button_label=str(spec.get("button_label") or "View products"),
                    )
                ]
        return [WhatsAppCloudAdapter._text_payload(to, body)]

    async def _post_payload(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> DeliveryResult:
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
        return await self._post_payload(url, headers, payload)

    async def send(
        self,
        *,
        to: str,
        body: str = "",
        template: str | None = None,
        language: str = "en",
        components: Optional[list[dict[str, Any]]] = None,
        message: dict[str, Any] | None = None,
    ) -> DeliveryResult:
        if message is not None:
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
            payloads = self.build_payloads(to, body, template, message)
            results = [await self._post_payload(url, headers, payload) for payload in payloads]
            if all(result.status == "sent" for result in results):
                return DeliveryResult(
                    status="sent",
                    external_id=",".join(str(result.external_id) for result in results if result.external_id),
                    detail=f"Delivered {len(results)} WhatsApp message(s)",
                )
            failures = [result.detail for result in results if result.status != "sent"]
            return DeliveryResult(status="failed", detail="; ".join(failures) or "WhatsApp send failed")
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

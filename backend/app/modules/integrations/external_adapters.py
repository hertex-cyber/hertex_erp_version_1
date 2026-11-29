from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.core.exceptions import ValidationError

DEGRADED_SIMULATED = "degraded_simulated"
SIMULATED = "simulated"
CONNECTED = "connected"

ZOHO_DATA_CENTERS: dict[str, tuple[str, str]] = {
    "com": ("accounts.zoho.com", "www.zohoapis.com"),
    "us": ("accounts.zoho.com", "www.zohoapis.com"),
    "eu": ("accounts.zoho.eu", "www.zohoapis.eu"),
    "in": ("accounts.zoho.in", "www.zohoapis.in"),
    "au": ("accounts.zoho.com.au", "www.zohoapis.com.au"),
    "com.au": ("accounts.zoho.com.au", "www.zohoapis.com.au"),
    "jp": ("accounts.zoho.jp", "www.zohoapis.jp"),
    "ca": ("accounts.zohocloud.ca", "www.zohoapis.ca"),
    "cn": ("accounts.zoho.com.cn", "www.zohoapis.com.cn"),
    "com.cn": ("accounts.zoho.com.cn", "www.zohoapis.com.cn"),
    "sa": ("accounts.zoho.sa", "www.zohoapis.sa"),
}

ZOHO_OPERATIONS: dict[str, dict[str, tuple[str, str, str]]] = {
    "zoho_books": {
        "contacts": ("/contacts", "contacts", "contact_id"),
        "invoices": ("/invoices", "invoices", "invoice_id"),
    },
    "zoho_inventory": {
        "items": ("/items", "items", "item_id"),
        "sales_orders": ("/salesorders", "salesorders", "salesorder_id"),
    },
}

SAP_OPERATIONS: dict[str, tuple[str, str]] = {
    "business_partners": (
        "/sap/opu/odata/SAP/API_BUSINESS_PARTNER/A_BusinessPartner",
        "BusinessPartner",
    ),
    "accounting_documents": (
        "/sap/opu/odata/SAP/API_ACCOUNTING_DOCUMENT_SRV/A_AccountingDocument",
        "AccountingDocument",
    ),
    "billing_documents": (
        "/sap/opu/odata/SAP/API_BILLING_DOCUMENT_SRV/A_BillingDocument",
        "BillingDocument",
    ),
}


@dataclass(slots=True)
class ConnectionResult:
    provider: str
    status: str
    is_configured: bool
    detail: str
    checked_fields: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ExternalRecord:
    external_id: str
    payload: dict[str, Any]


class ExternalAdapter:
    def __init__(
        self,
        *,
        provider: str,
        required_fields: tuple[str, ...],
        credentials: Mapping[str, str],
    ) -> None:
        self.provider = provider
        self.required_fields = tuple(required_fields)
        self._credentials = dict(credentials)

    @property
    def missing_fields(self) -> list[str]:
        return [name for name in self.required_fields if not self._credentials.get(name)]

    @property
    def is_configured(self) -> bool:
        return not self.missing_fields

    @property
    def live_calls_enabled(self) -> bool:
        return settings.INTEGRATION_LIVE_CALLS_ENABLED

    async def test_connection(self) -> ConnectionResult:
        checked = list(self.required_fields)
        if not self.is_configured:
            missing = ", ".join(self.missing_fields)
            return ConnectionResult(
                provider=self.provider,
                status=DEGRADED_SIMULATED,
                is_configured=False,
                detail=(
                    f"{self.provider} credentials are not configured ({missing}); "
                    "simulated check only, no external call made"
                ),
                checked_fields=checked,
            )
        return ConnectionResult(
            provider=self.provider,
            status=SIMULATED,
            is_configured=True,
            detail=(
                f"{self.provider} credentials are present; simulated check only, "
                "no external call made"
            ),
            checked_fields=checked,
        )

    async def __aenter__(self) -> ExternalAdapter:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        return None

    async def fetch_records(self, operation: str, max_records: int = 100) -> list[ExternalRecord]:
        return []


class LiveHttpAdapter(ExternalAdapter):
    _token_cache: dict[tuple[str, str], tuple[str, float]] = {}

    def __init__(
        self,
        *,
        provider: str,
        required_fields: tuple[str, ...],
        credentials: Mapping[str, str],
    ) -> None:
        super().__init__(
            provider=provider,
            required_fields=required_fields,
            credentials=credentials,
        )
        self._client = httpx.AsyncClient(
            timeout=settings.INTEGRATION_HTTP_TIMEOUT_SECONDS,
            follow_redirects=False,
        )

    async def __aenter__(self) -> LiveHttpAdapter:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self._client.aclose()

    def _cache_key(self, token_url: str) -> tuple[str, str]:
        fingerprint_values = {
            name: self._credentials[name]
            for name in (
                "client_id",
                "client_secret",
                "refresh_token",
                "username",
                "password",
            )
            if name in self._credentials
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_values, sort_keys=True).encode()
        ).hexdigest()
        return token_url, fingerprint

    def _cached_token(self, token_url: str) -> str | None:
        cached = self._token_cache.get(self._cache_key(token_url))
        if cached is None:
            return None
        token, expires_at = cached
        if expires_at <= time.monotonic():
            self._token_cache.pop(self._cache_key(token_url), None)
            return None
        return token

    def _store_token(self, token_url: str, token: str, expires_in: int) -> None:
        lifetime = max(60, min(expires_in, 86400))
        self._token_cache[self._cache_key(token_url)] = (
            token,
            time.monotonic() + max(30, lifetime - 30),
        )

    @staticmethod
    def _public_https_url(url: str, field: str) -> str:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").strip("[]").lower()
        if parsed.scheme != "https" or not hostname:
            raise ValidationError(
                f"SAP {field} must be an https URL with a hostname",
                code="integrations.enterprise.invalid_configuration",
            )
        if parsed.username or parsed.password:
            raise ValidationError(
                f"SAP {field} must not include credentials",
                code="integrations.enterprise.invalid_configuration",
            )
        if (
            hostname == "localhost"
            or hostname.endswith(".localhost")
            or hostname.endswith(".local")
            or hostname.endswith(".internal")
        ):
            raise ValidationError(
                f"SAP {field} must use a public hostname",
                code="integrations.enterprise.invalid_configuration",
            )
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            return url
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ValidationError(
                f"SAP {field} must use a public hostname",
                code="integrations.enterprise.invalid_configuration",
            )
        return url

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        auth: tuple[str, str] | None = None,
    ) -> httpx.Response:
        attempts = max(1, settings.INTEGRATION_HTTP_MAX_RETRIES)
        last_error = "unknown error"
        for attempt in range(attempts):
            try:
                response = await self._client.request(
                    method,
                    url,
                    headers=dict(headers or {}),
                    params=dict(params or {}),
                    data=dict(data or {}),
                    auth=auth,
                )
            except httpx.HTTPError as exc:
                last_error = str(exc)
                if attempt + 1 < attempts:
                    await asyncio.sleep(min(2**attempt, 30))
                    continue
                raise ValidationError(
                    f"{self.provider} provider request failed: {last_error}",
                    code="integrations.enterprise.provider_error",
                ) from exc
            if response.status_code in {429, 500, 502, 503, 504} and attempt + 1 < attempts:
                retry_after = response.headers.get("retry-after", "")
                try:
                    delay = float(retry_after)
                except ValueError:
                    delay = float(2**attempt)
                await asyncio.sleep(min(max(delay, 1), 30))
                continue
            return response
        raise ValidationError(
            f"{self.provider} provider request failed: {last_error}",
            code="integrations.enterprise.provider_error",
        )

    @staticmethod
    def _raise_provider_error(provider: str, response: httpx.Response) -> None:
        raise ValidationError(
            f"{provider} provider returned HTTP {response.status_code}",
            code="integrations.enterprise.provider_error",
        )

    @staticmethod
    def _first_value(payload: Mapping[str, Any], keys: tuple[str, ...]) -> str:
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return str(value)
        return ""

    @staticmethod
    def _simulated_result(provider: str, fields: list[str], detail: str) -> ConnectionResult:
        return ConnectionResult(
            provider=provider,
            status=SIMULATED,
            is_configured=True,
            detail=detail,
            checked_fields=fields,
        )


class ZohoAdapter(LiveHttpAdapter):
    def __init__(
        self,
        *,
        provider: str,
        required_fields: tuple[str, ...],
        credentials: Mapping[str, str],
    ) -> None:
        super().__init__(
            provider=provider,
            required_fields=required_fields,
            credentials=credentials,
        )
        data_center = (self._credentials.get("data_center") or "com").strip().lower()
        accounts_host, api_host = ZOHO_DATA_CENTERS.get(data_center, ZOHO_DATA_CENTERS["com"])
        self._accounts_host = accounts_host
        self._api_host = api_host
        self._product = "books" if provider == "zoho_books" else "inventory"
        self._version = "v3" if provider == "zoho_books" else "v1"
        self._token_url = f"https://{accounts_host}/oauth/v2/token"
        self._api_base = f"https://{api_host}/{self._product}/{self._version}"

    async def _access_token(self, *, force: bool = False) -> str:
        cached = None if force else self._cached_token(self._token_url)
        if cached:
            return cached
        response = await self._request(
            "POST",
            self._token_url,
            data={
                "grant_type": "refresh_token",
                "client_id": self._credentials.get("client_id", ""),
                "client_secret": self._credentials.get("client_secret", ""),
                "refresh_token": self._credentials.get("refresh_token", ""),
            },
        )
        if response.status_code >= 400:
            self._raise_provider_error(self.provider, response)
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise ValidationError(
                f"{self.provider} token response did not include an access token",
                code="integrations.enterprise.provider_error",
            )
        self._store_token(self._token_url, str(token), int(payload.get("expires_in", 3600)))
        return str(token)

    async def _api_get(
        self, path: str, params: Mapping[str, Any] | None = None, *, refresh: bool = False
    ) -> dict[str, Any]:
        token = await self._access_token(force=refresh)
        response = await self._request(
            "GET",
            f"{self._api_base}{path}",
            headers={"Authorization": f"Zoho-oauthtoken {token}", "Accept": "application/json"},
            params=params or {},
        )
        if response.status_code == 401 and not refresh:
            return await self._api_get(path, params, refresh=True)
        if response.status_code >= 400:
            self._raise_provider_error(self.provider, response)
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValidationError(
                f"{self.provider} returned an unexpected response shape",
                code="integrations.enterprise.provider_error",
            )
        return payload

    async def test_connection(self) -> ConnectionResult:
        checked = list(self.required_fields)
        if not self.is_configured:
            missing = ", ".join(self.missing_fields)
            return ConnectionResult(
                provider=self.provider,
                status=DEGRADED_SIMULATED,
                is_configured=False,
                detail=(
                    f"{self.provider} credentials are not configured ({missing}); "
                    "simulated check only, no external call made"
                ),
                checked_fields=checked,
            )
        if not self.live_calls_enabled:
            return self._simulated_result(
                self.provider,
                checked,
                f"{self.provider} credentials are present; live calls are disabled",
            )
        await self._api_get("/organizations")
        return ConnectionResult(
            provider=self.provider,
            status=CONNECTED,
            is_configured=True,
            detail=f"{self.provider} OAuth token and organisation read succeeded",
            checked_fields=checked,
        )

    async def fetch_records(self, operation: str, max_records: int = 100) -> list[ExternalRecord]:
        operations = ZOHO_OPERATIONS.get(self.provider, {})
        mapping = operations.get(operation)
        if mapping is None:
            raise ValidationError(
                f"Unsupported {self.provider} sync operation '{operation}'",
                code="integrations.enterprise.unsupported_operation",
            )
        path, collection_key, id_key = mapping
        if not self.live_calls_enabled:
            return [
                ExternalRecord(
                    external_id=f"simulated:{self.provider}:{operation}:1",
                    payload={
                        "simulated": True,
                        "provider": self.provider,
                        "operation": operation,
                    },
                )
            ]
        payload = await self._api_get(
            path,
            {
                "organization_id": self._credentials.get("organization_id", ""),
                "per_page": max_records,
                "page": 1,
            },
        )
        rows = payload.get(collection_key)
        if not isinstance(rows, list):
            return []
        records: list[ExternalRecord] = []
        for row in rows[:max_records]:
            if not isinstance(row, dict):
                continue
            external_id = self._first_value(
                row, (id_key, "id", "invoice_id", "contact_id", "item_id", "salesorder_id")
            )
            if not external_id:
                continue
            records.append(ExternalRecord(external_id=external_id, payload=row))
        return records


class SapAdapter(LiveHttpAdapter):
    def __init__(
        self,
        *,
        provider: str,
        required_fields: tuple[str, ...],
        credentials: Mapping[str, str],
    ) -> None:
        super().__init__(
            provider=provider,
            required_fields=required_fields,
            credentials=credentials,
        )
        self._base_url = (self._credentials.get("base_url") or "").strip().rstrip("/")
        self._token_url = (self._credentials.get("token_url") or "").strip()
        if self._base_url:
            self._base_url = self._public_https_url(self._base_url, "base_url")
        if self._token_url:
            self._token_url = self._public_https_url(self._token_url, "token_url")
        elif self._base_url:
            self._token_url = f"{self._base_url}/oauth/token"

    async def _access_token(self, *, force: bool = False) -> str:
        if not self._base_url or not self._token_url:
            raise ValidationError(
                "SAP base_url and token_url must be configured before live calls",
                code="integrations.enterprise.invalid_configuration",
            )
        cached = None if force else self._cached_token(self._token_url)
        if cached:
            return cached
        response = await self._request(
            "POST",
            self._token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials"},
            auth=(self._credentials.get("client_id", ""), self._credentials.get("client_secret", "")),
        )
        if response.status_code >= 400:
            self._raise_provider_error(self.provider, response)
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise ValidationError(
                "SAP token response did not include an access token",
                code="integrations.enterprise.provider_error",
            )
        self._store_token(self._token_url, str(token), int(payload.get("expires_in", 1800)))
        return str(token)

    async def _headers(self, *, csrf: bool = False) -> dict[str, str]:
        token = await self._access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if csrf:
            response = await self._request(
                "GET",
                f"{self._base_url}/sap/opu/odata/SAP/API_BUSINESS_PARTNER/",
                headers={**headers, "X-CSRF-Token": "Fetch"},
            )
            csrf_token = response.headers.get("x-csrf-token")
            if csrf_token:
                headers["X-CSRF-Token"] = csrf_token
        return headers

    async def _api_get(self, path: str, params: Mapping[str, Any]) -> dict[str, Any]:
        headers = await self._headers()
        response = await self._request("GET", f"{self._base_url}{path}", headers=headers, params=params)
        if response.status_code >= 400:
            self._raise_provider_error(self.provider, response)
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValidationError(
                "SAP returned an unexpected response shape",
                code="integrations.enterprise.provider_error",
            )
        return payload

    async def test_connection(self) -> ConnectionResult:
        checked = list(self.required_fields)
        if not self.is_configured:
            missing = ", ".join(self.missing_fields)
            return ConnectionResult(
                provider=self.provider,
                status=DEGRADED_SIMULATED,
                is_configured=False,
                detail=(
                    f"{self.provider} credentials are not configured ({missing}); "
                    "simulated check only, no external call made"
                ),
                checked_fields=checked,
            )
        if not self.live_calls_enabled:
            return self._simulated_result(
                self.provider,
                checked,
                f"{self.provider} credentials are present; live calls are disabled",
            )
        headers = await self._headers(csrf=True)
        response = await self._request(
            "GET",
            f"{self._base_url}/sap/opu/odata/SAP/API_BUSINESS_PARTNER/$metadata",
            headers={**headers, "Accept": "application/xml"},
        )
        if response.status_code >= 400:
            self._raise_provider_error(self.provider, response)
        return ConnectionResult(
            provider=self.provider,
            status=CONNECTED,
            is_configured=True,
            detail="SAP OAuth token, CSRF token and OData metadata read succeeded",
            checked_fields=checked,
        )

    @staticmethod
    def _records_from_payload(payload: Mapping[str, Any], id_key: str) -> list[dict[str, Any]]:
        wrapper = payload.get("d", payload)
        if isinstance(wrapper, list):
            rows = wrapper
        elif isinstance(wrapper, dict):
            results = wrapper.get("results", [])
            if isinstance(results, dict):
                results = results.get("results", [])
            rows = results if isinstance(results, list) else []
        else:
            rows = []
        return [row for row in rows if isinstance(row, dict) and row.get(id_key)]

    async def fetch_records(self, operation: str, max_records: int = 100) -> list[ExternalRecord]:
        mapping = SAP_OPERATIONS.get(operation)
        if mapping is None:
            raise ValidationError(
                f"Unsupported {self.provider} sync operation '{operation}'",
                code="integrations.enterprise.unsupported_operation",
            )
        path, id_key = mapping
        if not self.live_calls_enabled:
            return [
                ExternalRecord(
                    external_id=f"simulated:{self.provider}:{operation}:1",
                    payload={
                        "simulated": True,
                        "provider": self.provider,
                        "operation": operation,
                    },
                )
            ]
        payload = await self._api_get(path, {"$format": "json", "$top": max_records})
        records: list[ExternalRecord] = []
        for row in self._records_from_payload(payload, id_key)[:max_records]:
            records.append(ExternalRecord(external_id=str(row[id_key]), payload=row))
        return records


class GstPortalAdapter(ExternalAdapter):
    pass


class EInvoicePortalAdapter(ExternalAdapter):
    pass


class BankFeedAdapter(ExternalAdapter):
    pass


class PaymentGatewayAdapter(ExternalAdapter):
    pass


class OcrAdapter(ExternalAdapter):
    pass


_ADAPTERS: dict[str, type[ExternalAdapter]] = {
    "gst_portal": GstPortalAdapter,
    "e_invoice_portal": EInvoicePortalAdapter,
    "bank_feed": BankFeedAdapter,
    "payment_gateway": PaymentGatewayAdapter,
    "ocr": OcrAdapter,
    "zoho_books": ZohoAdapter,
    "zoho_inventory": ZohoAdapter,
    "sap_s4hana": SapAdapter,
}


def build_adapter(
    *,
    provider: str,
    required_fields: tuple[str, ...],
    credentials: Mapping[str, str],
) -> ExternalAdapter:
    adapter_class = _ADAPTERS.get(provider, ExternalAdapter)
    return adapter_class(
        provider=provider,
        required_fields=required_fields,
        credentials=credentials,
    )

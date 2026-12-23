from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


class ProviderError(Exception):
    """Normalized provider error with a retryability signal."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        transient: bool = False,
        status_code: Optional[int] = None,
    ) -> None:
        self.message = message
        self.code = code
        self.transient = transient
        self.status_code = status_code
        super().__init__(message)


@dataclass(slots=True)
class ProviderCallRequest:
    call_id: str
    to_number: str
    from_number: Optional[str]
    reference: str
    callback_url: Optional[str] = None
    timeout_seconds: int = 180
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderCallResult:
    provider_call_id: str
    status: str
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderStatusResult:
    provider_call_id: str
    status: str
    duration_seconds: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderTerminationResult:
    provider_call_id: str
    status: str = "cancelled"
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderWebhookEvent:
    provider_call_id: str
    status: str
    event_key: str
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    raw: dict[str, Any] = field(default_factory=dict)


class CallingProvider(ABC):
    name: str
    label: str

    @abstractmethod
    async def validate_credentials(
        self, credentials: dict[str, Any], config: dict[str, Any]
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def initiate_call(
        self, request: ProviderCallRequest
    ) -> ProviderCallResult:
        raise NotImplementedError

    @abstractmethod
    async def get_call_status(self, provider_call_id: str) -> ProviderStatusResult:
        raise NotImplementedError

    @abstractmethod
    async def terminate_call(
        self, provider_call_id: str
    ) -> ProviderTerminationResult:
        raise NotImplementedError

    @abstractmethod
    def parse_webhook(
        self,
        *,
        body: bytes,
        headers: Mapping[str, str],
        url: str,
        form: Optional[Mapping[str, str]] = None,
    ) -> ProviderWebhookEvent:
        raise NotImplementedError

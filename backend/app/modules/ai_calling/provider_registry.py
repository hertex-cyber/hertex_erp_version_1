from typing import Any

from app.core.config import settings
from app.core.exceptions import ValidationError
from app.modules.ai_calling.provider_contract import CallingProvider
from app.modules.ai_calling.providers_sandbox import build_sandbox_provider
from app.modules.ai_calling.providers_twilio import build_twilio_provider


def _builders() -> dict[str, tuple[str, Any]]:
    builders: dict[str, tuple[str, Any]] = {
        "twilio": ("Twilio Programmable Voice", build_twilio_provider),
    }
    if settings.ENVIRONMENT != "production":
        builders["sandbox"] = ("Sandbox Telephony", build_sandbox_provider)
    return builders


def available_providers() -> list[dict[str, str]]:
    return [
        {"name": name, "label": label}
        for name, (label, _) in sorted(_builders().items())
    ]


def is_provider_available(name: str) -> bool:
    return name in _builders()


def get_provider(
    name: str, credentials: dict[str, Any], config: dict[str, Any]
) -> CallingProvider:
    entry = _builders().get(name)
    if entry is None:
        raise ValidationError(f"Telephony provider '{name}' is not available")
    _, builder = entry
    return builder(credentials, config)

import pytest

from app.core.config import Settings


def production_settings(**overrides) -> Settings:
    values = {
        "ENVIRONMENT": "production",
        "JWT_SECRET": "j" * 48,
        "SETTINGS_ENCRYPTION_KEY": "11" * 32,
        "SETTINGS_ENCRYPTION_KEY_VERSION": 3,
    }
    values.update(overrides)
    return Settings(**values)


def test_production_security_accepts_strong_current_key():
    production_settings().validate_production_security()


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"JWT_SECRET": "change-me-to-a-long-random-string"}, "JWT_SECRET"),
        ({"JWT_SECRET": "short"}, "JWT_SECRET"),
        ({"SETTINGS_ENCRYPTION_KEY": ""}, "SETTINGS_ENCRYPTION_KEY"),
        ({"SETTINGS_ENCRYPTION_KEY": "weak-key"}, "SETTINGS_ENCRYPTION_KEY"),
        ({"SETTINGS_ENCRYPTION_KEY_VERSION": 0}, "VERSION"),
        (
            {
                "SETTINGS_ENCRYPTION_KEY_PREVIOUS": "22" * 32,
                "SETTINGS_ENCRYPTION_KEY_VERSION_PREVIOUS": 3,
            },
            "Previous",
        ),
        (
            {
                "SETTINGS_ENCRYPTION_KEY_RING": '{"3": "' + "22" * 32 + '"}',
            },
            "unique",
        ),
        (
            {
                "SETTINGS_ENCRYPTION_KEY_RING": '{"4": "weak"}',
            },
            "contain 32 bytes",
        ),
    ],
)
def test_production_security_rejects_unsafe_key_configuration(overrides, message):
    with pytest.raises(ValueError, match=message):
        production_settings(**overrides).validate_production_security()


def test_non_production_keeps_local_development_defaults():
    Settings(ENVIRONMENT="test").validate_production_security()

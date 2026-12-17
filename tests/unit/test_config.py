import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    for name in (
        "APP_NAME",
        "APP_VERSION",
        "APP_ENV",
        "DATABASE_URL",
        "ADMIN_API_KEY",
        "REQUEST_TIMEOUT_SECONDS",
        "GEMINI_TIMEOUT_SECONDS",
        "COMPLETION_DEADLINE_SECONDS",
        "DEFAULT_REQUESTS_PER_MINUTE",
    ):
        monkeypatch.delenv(name, raising=False)
    yield
    get_settings.cache_clear()


def test_default_settings_load() -> None:
    settings = get_settings()

    assert settings.app_name == "ModelSwitch"
    assert settings.app_version == "0.1.0"
    assert settings.app_env == "development"
    assert settings.database_url == "sqlite+aiosqlite:///./modelswitch.db"
    assert settings.admin_api_key is None
    assert settings.request_timeout_seconds == 30.0
    assert settings.gemini_timeout_seconds == 120.0
    assert settings.completion_deadline_seconds == 150.0
    assert settings.default_requests_per_minute == 60


def test_database_url_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    database_url = "sqlite+aiosqlite:///./configured-test.db"
    monkeypatch.setenv("DATABASE_URL", database_url)
    assert get_settings().database_url == database_url


def test_default_rate_limit_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEFAULT_REQUESTS_PER_MINUTE", "12")
    assert get_settings().default_requests_per_minute == 12


@pytest.mark.parametrize("value", ["0", "-1", "not-an-integer", " "])
def test_invalid_rate_limit_environment_values_are_rejected(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("DEFAULT_REQUESTS_PER_MINUTE", value)
    with pytest.raises(ValidationError):
        get_settings()


@pytest.mark.parametrize("limit", [0, -1])
def test_non_positive_rate_limit_is_rejected(limit: int) -> None:
    with pytest.raises(ValidationError):
        Settings(default_requests_per_minute=limit)


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("app_name", "TestSwitch")
    monkeypatch.setenv("APP_ENV", "testing")

    settings = get_settings()

    assert settings.app_name == "TestSwitch"
    assert settings.app_env == "testing"


@pytest.mark.parametrize(
    "field",
    ["request_timeout_seconds", "gemini_timeout_seconds", "completion_deadline_seconds"],
)
@pytest.mark.parametrize("timeout", [0, -1])
def test_non_positive_timeout_is_rejected(field: str, timeout: int) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: timeout})


@pytest.mark.parametrize(
    "env_name",
    ["REQUEST_TIMEOUT_SECONDS", "GEMINI_TIMEOUT_SECONDS", "COMPLETION_DEADLINE_SECONDS"],
)
@pytest.mark.parametrize("value", ["not-a-number", " "])
def test_malformed_timeout_environment_values_are_rejected(
    monkeypatch: pytest.MonkeyPatch, env_name: str, value: str
) -> None:
    monkeypatch.setenv(env_name, value)
    with pytest.raises(ValidationError):
        get_settings()


def test_positive_timeout_is_accepted() -> None:
    assert Settings(request_timeout_seconds=0.5).request_timeout_seconds == 0.5
    assert Settings(gemini_timeout_seconds=0.5).gemini_timeout_seconds == 0.5
    assert Settings(completion_deadline_seconds=0.5).completion_deadline_seconds == 0.5


def test_gemini_timeout_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDS", "150")
    assert get_settings().gemini_timeout_seconds == 150.0


def test_completion_deadline_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPLETION_DEADLINE_SECONDS", "135")
    assert get_settings().completion_deadline_seconds == 135.0


def test_default_gemini_timeout_is_120_seconds() -> None:
    assert Settings(_env_file=None).gemini_timeout_seconds == 120.0


def test_settings_accessor_returns_cached_instance() -> None:
    assert get_settings() is get_settings()

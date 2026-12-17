from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.providers.factory import ProviderRegistry, connection_config, create_adapter


@pytest.mark.parametrize(
    "provider, model, env, expected_type, base_url",
    [
        ("gemini", "gemini-3.8-flash", "GEMINI_API_KEY", "GeminiAdapter", ""),
        ("groq", "openai/gpt-oss-120b", "GROQ_API_KEY", "GroqAdapter", ""),
        ("nvidia", "qwen/qwen4-35b-a3b", "NVIDIA_API_KEY", "OpenAICompatibleAdapter", "https://integrate.api.nvidia.com/v1"),
        ("nvidia", "minimaxai/minimax-m3.1-flash", "NVIDIA_API_KEY", "OpenAICompatibleAdapter", "https://integrate.api.nvidia.com/v1"),
    ],
)
@pytest.mark.asyncio
async def test_factory_selects_correct_adapter(monkeypatch, provider, model, env, expected_type, base_url):
    monkeypatch.setenv(env, "offline-test-key")
    adapter = create_adapter(provider, model)
    assert type(adapter).__name__ == expected_type
    if provider == "nvidia":
        assert adapter.config.base_url == base_url
        # The shared adapter is model-specific through its immutable connection config.
        assert adapter.config.model_id == model
    else:
        assert adapter.model_id == model
    await adapter.aclose()


@pytest.mark.asyncio
async def test_registry_opens_and_closes_without_credentials(monkeypatch):
    for variable in ("GEMINI_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    registry = ProviderRegistry()
    await registry.open()
    assert registry.adapters == {}
    await registry.close()


@pytest.mark.asyncio
async def test_registry_close_attempts_every_resource_after_adapter_failure():
    class Adapter:
        def __init__(self, error=None):
            self.error = error
            self.closed = False

        async def aclose(self):
            self.closed = True
            if self.error:
                raise self.error

    first = Adapter(RuntimeError("first adapter cleanup failed"))
    second = Adapter()
    shared_client = SimpleNamespace(aclose=AsyncMock())
    registry = ProviderRegistry()
    registry.adapters = {("first", "model"): first, ("second", "model"): second}
    registry._nvidia_client = shared_client

    with pytest.raises(ExceptionGroup, match="Provider cleanup failed") as exc:
        await registry.close()

    assert first.closed and second.closed
    shared_client.aclose.assert_awaited_once_with()
    assert isinstance(exc.value.exceptions[0], RuntimeError)
    assert str(exc.value.exceptions[0]) == "first adapter cleanup failed"
    assert registry.adapters == {}
    assert registry._nvidia_client is None


@pytest.mark.asyncio
async def test_registry_close_closes_all_resources_when_cleanup_succeeds():
    first_close = AsyncMock()
    second_close = AsyncMock()
    shared_close = AsyncMock()

    class Adapter:
        def __init__(self, close):
            self.aclose = close

    registry = ProviderRegistry()
    registry.adapters = {
        ("first", "model"): Adapter(first_close),
        ("second", "model"): Adapter(second_close),
    }
    registry._nvidia_client = SimpleNamespace(aclose=shared_close)

    await registry.close()

    first_close.assert_awaited_once_with()
    second_close.assert_awaited_once_with()
    shared_close.assert_awaited_once_with()
    assert registry.adapters == {}
    assert registry._nvidia_client is None


def test_provider_config_resolves_each_environment_name(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "offline-test-key")
    config = connection_config("nvidia", "minimaxai/minimax-m3.1-flash")
    assert config.api_key == "offline-test-key"
    assert config.model_id == "minimaxai/minimax-m3.1-flash"


@pytest.mark.parametrize("value", [None, "", " \t "], ids=["missing", "empty", "whitespace"])
def test_connection_config_rejects_missing_or_blank_credentials(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    else:
        monkeypatch.setenv("NVIDIA_API_KEY", value)

    with pytest.raises(ValueError) as exc:
        connection_config("nvidia", "qwen/qwen4-35b-a3b")

    assert str(exc.value) == "Missing required provider credential environment variable: NVIDIA_API_KEY"


@pytest.mark.asyncio
async def test_registry_skips_whitespace_only_provider_credentials(monkeypatch):
    for variable in ("GEMINI_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY"):
        monkeypatch.setenv(variable, " \t ")
    registry = ProviderRegistry()

    try:
        await registry.open()
        assert registry.adapters == {}
        assert registry._nvidia_client is None
    finally:
        await registry.close()

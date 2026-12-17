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


def test_provider_config_resolves_each_environment_name(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "offline-test-key")
    config = connection_config("nvidia", "minimaxai/minimax-m3.1-flash")
    assert config.api_key == "offline-test-key"
    assert config.model_id == "minimaxai/minimax-m3.1-flash"

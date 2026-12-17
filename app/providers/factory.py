"""Construction helpers for configured OpenAI-compatible providers."""

import httpx
import os

from app.core.config import get_settings
from app.core.yaml_config import ProviderConfig, load_app_config, load_provider_config
from app.providers.base import CompletionProvider, ProviderConfigurationError, ProviderConnectionConfig
from app.providers.openai_compatible import OpenAICompatibleAdapter
from app.providers.gemini import GeminiAdapter
from app.providers.groq import GroqAdapter
from dotenv import load_dotenv

load_dotenv()


def connection_config(provider_name: str, model_id: str) -> ProviderConnectionConfig:
    """Resolve a provider's YAML connection settings and named environment key."""
    provider: ProviderConfig = load_provider_config().providers[provider_name]
    api_key = os.getenv(provider.api_key_env)
    if not api_key or not api_key.strip():
        raise ValueError(f"Missing required provider credential environment variable: {provider.api_key_env}")
    return ProviderConnectionConfig(provider.base_url or "", api_key, model_id, get_settings().request_timeout_seconds)


def create_adapter(provider_name: str, model_id: str) -> CompletionProvider:
    config = connection_config(provider_name, model_id)
    provider = load_provider_config().providers[provider_name]
    if provider.kind == "gemini":
        return GeminiAdapter(config.api_key, model_id, timeout=get_settings().gemini_timeout_seconds)
    if provider.kind == "groq":
        return GroqAdapter(config.api_key, model_id, timeout=config.timeout)
    return OpenAICompatibleAdapter(config)


class ProviderRegistry:
    """Application-lifetime adapters keyed by provider and concrete model ID."""

    def __init__(self) -> None:
        self.adapters: dict[tuple[str, str], object] = {}
        self._nvidia_client: httpx.AsyncClient | None = None

    async def open(self) -> None:
        providers = load_provider_config().providers
        routing = load_app_config().routing.models
        targets = {
            (target.provider, target.model)
            for route in routing.values()
            for target in (route.primary, route.fallback)
            if target is not None
        }
        for name, model_id in targets:
            provider = providers[name]
            api_key = os.getenv(provider.api_key_env)
            if not api_key or not api_key.strip():
                continue
            if provider.kind == "gemini":
                self.adapters[(name, model_id)] = GeminiAdapter(api_key, model_id, timeout=get_settings().gemini_timeout_seconds)
            elif provider.kind == "groq":
                self.adapters[(name, model_id)] = GroqAdapter(api_key, model_id, timeout=get_settings().request_timeout_seconds)
            else:
                if self._nvidia_client is None:
                    self._nvidia_client = httpx.AsyncClient(timeout=get_settings().request_timeout_seconds)
                connection = ProviderConnectionConfig(provider.base_url or "", api_key, model_id, get_settings().request_timeout_seconds)
                self.adapters[(name, model_id)] = OpenAICompatibleAdapter(connection, client=self._nvidia_client)

    async def close(self) -> None:
        cleanup_errors: list[Exception] = []
        for adapter in self.adapters.values():
            try:
                await adapter.aclose()
            except Exception as exc:
                cleanup_errors.append(exc)
        if self._nvidia_client is not None:
            try:
                await self._nvidia_client.aclose()
            except Exception as exc:
                cleanup_errors.append(exc)
        self.adapters.clear()
        self._nvidia_client = None
        if cleanup_errors:
            raise ExceptionGroup("Provider cleanup failed", cleanup_errors)

    def get_adapter(self, provider: str, model_id: str) -> CompletionProvider:
        adapter = self.adapters.get((provider, model_id))
        if adapter is None:
            raise ProviderConfigurationError("Configured provider credentials or adapter are unavailable")
        return adapter  # type: ignore[return-value]

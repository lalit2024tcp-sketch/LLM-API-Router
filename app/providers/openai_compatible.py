"""Reusable async adapter for OpenAI-compatible chat completion APIs."""

from collections.abc import Mapping
from typing import Any

import httpx

from app.providers.base import (
    CompletionResult,
    ProviderConnectionConfig,
    ProviderConnectionError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)


class OpenAICompatibleAdapter:
    """Owns a client only when one is not injected; injected clients remain caller-owned."""

    def __init__(self, config: ProviderConnectionConfig, *, client: httpx.AsyncClient | None = None) -> None:
        self.config = config
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=config.timeout)
        self._endpoint = f"{config.base_url.rstrip('/')}/chat/completions"

    async def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> CompletionResult:
        payload: dict[str, Any] = {"model": self.config.model_id, "messages": messages}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        try:
            response = await self._client.post(
                self._endpoint,
                headers={"Authorization": f"Bearer {self.config.api_key}"},
                json=payload,
                timeout=self.config.timeout,
            )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Provider request timed out") from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(f"Provider connection failed ({type(exc).__name__})") from exc
        if response.status_code == 429:
            raise RateLimitError("Provider rate limit exceeded", response.status_code)
        if response.status_code >= 500:
            raise ProviderUnavailableError(f"Provider unavailable (HTTP {response.status_code})", response.status_code)
        if response.is_error:
            raise ProviderRequestError(f"Provider rejected request (HTTP {response.status_code})", response.status_code)
        try:
            data = response.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderResponseError("Provider returned invalid JSON") from exc
        return self._normalize(data)

    @staticmethod
    def _normalize(data: Any) -> CompletionResult:
        try:
            choice = data["choices"][0]
            message = choice["message"]
            if not isinstance(message["content"], str):
                raise TypeError("content is not text")
            usage = data.get("usage")
            if usage is not None and not isinstance(usage, Mapping):
                raise TypeError("usage is not an object")
            def count(name: str) -> int | None:
                value = usage.get(name) if usage is not None else None
                if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
                    raise TypeError(f"{name} is not an integer")
                return value
            if not isinstance(data["id"], str) or not isinstance(data["model"], str):
                raise TypeError("id or model is not text")
            finish_reason = choice.get("finish_reason")
            if finish_reason is not None and not isinstance(finish_reason, str):
                raise TypeError("finish_reason is not text")
            return CompletionResult(data["id"], data["model"], message["content"], finish_reason, count("prompt_tokens"), count("completion_tokens"), count("total_tokens"))
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderResponseError("Provider returned an incomplete or malformed completion response") from exc

    async def aclose(self) -> None:
        if self._owns_client and not self._client.is_closed:
            await self._client.aclose()

    async def __aenter__(self) -> "OpenAICompatibleAdapter":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

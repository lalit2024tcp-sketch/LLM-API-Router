"""Reusable async adapter for OpenAI-compatible chat completion APIs."""

from collections.abc import Mapping
from typing import Any

import httpx

from app.providers.base import (
    CompletionResult,
    ProviderAuthenticationError,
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
            timeout_categories = (
                (httpx.ConnectTimeout, "connect timeout"),
                (httpx.ReadTimeout, "read timeout"),
                (httpx.WriteTimeout, "write timeout"),
                (httpx.PoolTimeout, "pool timeout"),
            )
            category = next(
                (label for exception_type, label in timeout_categories if isinstance(exc, exception_type)),
                "timeout",
            )
            raise ProviderTimeoutError(f"Provider request timed out ({category})") from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(f"Provider connection failed ({type(exc).__name__})") from exc
        if response.status_code in (401, 403):
            raise ProviderAuthenticationError("Provider authentication failed", response.status_code)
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
        def keys(value: Any) -> list[str] | str:
            if isinstance(value, Mapping):
                return sorted(str(key) for key in value.keys())
            return f"<{type(value).__name__}>"

        def diagnostic_context(value: Any) -> str:
            if not isinstance(value, Mapping):
                return f"response_type={type(value).__name__}"
            details = [f"top_level_keys={keys(value)}"]
            choices = value.get("choices")
            if isinstance(choices, list):
                details.append(f"choices_count={len(choices)}")
                if choices:
                    first = choices[0]
                    details.append(f"first_choice_keys={keys(first)}")
                    if isinstance(first, Mapping):
                        details.append(f"finish_reason={first.get('finish_reason')!r}")
                        message = first.get("message")
                        details.append(f"message_keys={keys(message)}")
                        if isinstance(message, Mapping):
                            content = message.get("content")
                            details.append(f"content_is_null={content is None}")
                            details.append(f"content_type={type(content).__name__}")
                            if isinstance(content, (str, list, tuple)):
                                details.append(f"content_length={len(content)}")
            usage = value.get("usage")
            if usage is not None:
                details.append(f"usage_fields={keys(usage)}")
                if isinstance(usage, Mapping):
                    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
                        token_count = usage.get(name)
                        if isinstance(token_count, int) and not isinstance(token_count, bool):
                            details.append(f"{name}={token_count}")
                    token_details = usage.get("completion_tokens_details")
                    if token_details is not None:
                        details.append(f"completion_token_detail_fields={keys(token_details)}")
                        if isinstance(token_details, Mapping):
                            reasoning_tokens = token_details.get("reasoning_tokens")
                            if isinstance(reasoning_tokens, int) and not isinstance(reasoning_tokens, bool):
                                details.append(f"reasoning_tokens={reasoning_tokens}")
            error = value.get("error")
            if error is not None:
                details.append(f"provider_error_type={type(error).__name__}")
                if isinstance(error, Mapping):
                    for field in ("type", "code"):
                        item = error.get(field)
                        if isinstance(item, (str, int, float, bool)) or item is None:
                            details.append(f"provider_error_{field}={item!r}")
                    # Deliberately omit the provider's message: it may echo request data.
                    details.append(f"provider_error_keys={keys(error)}")
            return "; ".join(details)

        try:
            choice = data["choices"][0]
            message = choice["message"]
            if not isinstance(message["content"], str):
                raise TypeError("content is not text")
            if not message["content"].strip():
                raise ValueError("content is empty")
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
        except (KeyError, IndexError, TypeError, AttributeError, ValueError) as exc:
            raise ProviderResponseError(
                "Provider returned an incomplete or malformed completion response; "
                f"diagnostics: {diagnostic_context(data)}"
            ) from exc

    async def aclose(self) -> None:
        if self._owns_client and not self._client.is_closed:
            await self._client.aclose()

    async def __aenter__(self) -> "OpenAICompatibleAdapter":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

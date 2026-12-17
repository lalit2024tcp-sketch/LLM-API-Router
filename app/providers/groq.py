"""Native asynchronous Groq chat completion adapter."""

from groq import AsyncGroq

from app.providers.base import CompletionResult, ProviderResponseError, map_sdk_error


class GroqAdapter:
    def __init__(self, api_key: str, model_id: str, *, timeout: float = 30.0, client: AsyncGroq | None = None) -> None:
        self.model_id = model_id
        self._client = client or AsyncGroq(api_key=api_key, max_retries=0, timeout=timeout)
        self._owns_client = client is None

    async def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> CompletionResult:
        args = {"model": self.model_id, "messages": messages}
        if temperature is not None:
            args["temperature"] = temperature
        if max_tokens is not None:
            args["max_tokens"] = max_tokens
        try:
            response = await self._client.chat.completions.create(**args)
        except Exception as exc:
            raise map_sdk_error(exc) from exc
        response_id = getattr(response, "id", None)
        if not isinstance(response_id, str) or not response_id.strip():
            raise ProviderResponseError("Groq returned a malformed completion response with an invalid ID")
        try:
            choice = response.choices[0]
            content = choice.message.content
            if not isinstance(content, str):
                raise TypeError
        except (AttributeError, IndexError, TypeError) as exc:
            raise ProviderResponseError("Groq returned a malformed completion response") from exc
        usage = getattr(response, "usage", None)
        if not content.strip():
            message_fields = sorted(name for name in ("role", "content", "reasoning_content", "refusal", "tool_calls") if hasattr(choice.message, name))
            raise ProviderResponseError(
                "Groq returned no user-visible assistant content; "
                f"finish_reason={getattr(choice, 'finish_reason', None)!r}; content_length=0; "
                f"reasoning_content_present={bool(getattr(choice.message, 'reasoning_content', None))}; "
                f"message_fields={message_fields}; "
                f"prompt_tokens={getattr(usage, 'prompt_tokens', None)}; "
                f"completion_tokens={getattr(usage, 'completion_tokens', None)}"
            )
        return CompletionResult(response_id, str(getattr(response, "model", self.model_id)), content, str(choice.finish_reason) if choice.finish_reason is not None else None, getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None), getattr(usage, "total_tokens", None))

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.close()

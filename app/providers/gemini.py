"""Native asynchronous Google GenAI adapter."""

from uuid import uuid4

from google import genai
from google.genai import types

from app.providers.base import CompletionResult, ProviderResponseError, map_sdk_error


class GeminiAdapter:
    def __init__(self, api_key: str, model_id: str, *, timeout: float = 120.0, client=None) -> None:
        self.model_id = model_id
        self._client = client or genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1)))
        self._owns_client = client is None

    async def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> CompletionResult:
        system_text = "\n".join(m["content"] for m in messages if m["role"] == "system") or None
        contents = [types.Content(role="model" if m["role"] == "assistant" else "user", parts=[types.Part(text=m["content"])]) for m in messages if m["role"] != "system"]
        generation = types.GenerateContentConfig(system_instruction=system_text, temperature=temperature, max_output_tokens=max_tokens, automatic_continuation=False)
        try:
            response = await self._client.aio.models.generate_content(model=self.model_id, contents=contents, config=generation)
        except Exception as exc:
            raise map_sdk_error(exc) from exc
        try:
            text = response.text
        except Exception as exc:
            raise ProviderResponseError("Gemini returned a malformed completion response") from exc
        if not isinstance(text, str):
            raise ProviderResponseError("Gemini returned no text completion")
        usage = getattr(response, "usage_metadata", None)
        candidates = getattr(response, "candidates", None) or []
        reason = getattr(candidates[0], "finish_reason", None) if candidates else None
        return CompletionResult(str(uuid4()), self.model_id, text, str(reason) if reason is not None else None, getattr(usage, "prompt_token_count", None), getattr(usage, "candidates_token_count", None), getattr(usage, "total_token_count", None))

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aio.aclose()

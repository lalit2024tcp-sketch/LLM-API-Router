from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from google.genai import types

from app.providers.base import CompletionResult, ProviderAuthenticationError, ProviderConnectionError, ProviderRequestError, ProviderResponseError, ProviderSDKError, ProviderTimeoutError, ProviderUnavailableError, RateLimitError, map_sdk_error
from app.providers.gemini import GeminiAdapter
from app.providers.groq import GroqAdapter


class FakeGeminiClient:
    def __init__(self, response):
        self.response = response
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self.generate), aclose=self.close)
        self.call = None
        self.closed = False

    async def generate(self, **kwargs):
        self.call = kwargs
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_gemini_constructs_supported_config_and_normalizes_response():
    response = SimpleNamespace(
        text="ok",
        usage_metadata=SimpleNamespace(
            prompt_token_count=4,
            candidates_token_count=2,
            total_token_count=6,
        ),
        candidates=[SimpleNamespace(finish_reason="STOP")],
    )
    client = FakeGeminiClient(response)
    adapter = GeminiAdapter("secret", "gemini-3.8-flash", client=client)
    result = await adapter.complete(
        [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
        temperature=0.2,
        max_tokens=8,
    )
    assert isinstance(result, CompletionResult)
    assert result.content == "ok"
    assert result.model == "gemini-3.8-flash"
    assert str(UUID(result.completion_id)) == result.completion_id
    assert result.finish_reason == "STOP"
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (4, 2, 6)

    assert client.call["model"] == "gemini-3.8-flash"
    contents = client.call["contents"]
    assert [(content.role, content.parts[0].text) for content in contents] == [
        ("user", "hi"),
        ("model", "hello"),
    ]
    generation = client.call["config"]
    assert isinstance(generation, types.GenerateContentConfig)
    assert generation.system_instruction == "rules"
    assert generation.temperature == 0.2
    assert generation.max_output_tokens == 8
    await adapter.aclose()


@pytest.mark.asyncio
async def test_gemini_client_uses_explicit_per_provider_timeout(monkeypatch):
    captured = {}
    fake_client = FakeGeminiClient(SimpleNamespace(text="unused", usage_metadata=None, candidates=[]))
    monkeypatch.setattr("app.providers.gemini.types.HttpRetryOptions", lambda **kw: kw)
    monkeypatch.setattr("app.providers.gemini.types.HttpOptions", lambda **kw: kw)

    def client_factory(**kwargs):
        captured.update(kwargs)
        return fake_client

    monkeypatch.setattr("app.providers.gemini.genai.Client", client_factory)
    adapter = GeminiAdapter("test-key", "gemini-3.8-flash", timeout=120.0)
    assert captured["api_key"] == "test-key"
    assert captured["http_options"] == {"timeout": 120000, "retry_options": {"attempts": 1}}
    await adapter.aclose()


@pytest.mark.asyncio
async def test_groq_success_normalization_and_forwarding():
    response = SimpleNamespace(id="id", model="openai/gpt-oss-120b", choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")], usage=SimpleNamespace(prompt_tokens=2, completion_tokens=1, total_tokens=3))

    class Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
            self.args = None
            self.closed = False
        async def create(self, **kwargs):
            self.args = kwargs
            return response
        async def close(self):
            self.closed = True

    client = Client()
    adapter = GroqAdapter("secret", response.model, client=client)
    result = await adapter.complete([{"role":"user","content":"hi"}], temperature=0.4, max_tokens=12)
    assert result.content == "ok" and result.total_tokens == 3
    assert result.completion_id == "id"
    assert client.args["temperature"] == 0.4 and client.args["max_tokens"] == 12
    await adapter.aclose()
    assert not client.closed


@pytest.mark.asyncio
async def test_groq_empty_content_fails_without_exposing_reasoning():
    hidden_reasoning = "private reasoning that must not be shown"
    response = SimpleNamespace(
        id="id",
        model="openai/gpt-oss-120b",
        choices=[SimpleNamespace(message=SimpleNamespace(content="", reasoning_content=hidden_reasoning), finish_reason="length")],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=30, total_tokens=42),
    )

    class Client:
        chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **_: None))
        async def close(self):
            pass

    client = Client()
    async def create(**_):
        return response
    client.chat.completions.create = create
    adapter = GroqAdapter("secret", response.model, client=client)
    with pytest.raises(ProviderResponseError) as exc:
        await adapter.complete([{"role": "user", "content": "hi"}], max_tokens=32)
    assert "content_length=0" in str(exc.value)
    assert "completion_tokens=30" in str(exc.value)
    assert "reasoning_content_present=True" in str(exc.value)
    assert hidden_reasoning not in str(exc.value)


_MISSING_RESPONSE_ID = object()


@pytest.mark.parametrize(
    "response_id",
    [_MISSING_RESPONSE_ID, "", " \t ", 123],
    ids=["missing", "empty", "whitespace", "non-string"],
)
@pytest.mark.asyncio
async def test_groq_rejects_missing_or_invalid_response_id(response_id):
    response_fields = {
        "model": "openai/gpt-oss-120b",
        "choices": [
            SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")
        ],
        "usage": None,
    }
    if response_id is not _MISSING_RESPONSE_ID:
        response_fields["id"] = response_id
    response = SimpleNamespace(**response_fields)

    class Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def create(self, **_kwargs):
            return response

        async def close(self):
            pass

    adapter = GroqAdapter("secret", "openai/gpt-oss-120b", client=Client())
    with pytest.raises(ProviderResponseError, match="invalid ID") as exc:
        await adapter.complete([{"role": "user", "content": "hi"}])
    assert "secret" not in str(exc.value)


@pytest.mark.asyncio
async def test_groq_missing_usage_is_normalized_to_unavailable_counts():
    response = SimpleNamespace(
        id="id",
        model="openai/gpt-oss-120b",
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
    )

    class Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def create(self, **_kwargs):
            return response

        async def close(self):
            pass

    adapter = GroqAdapter("secret", response.model, client=Client())
    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.content == "ok"
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (None, None, None)
    await adapter.aclose()


@pytest.mark.asyncio
async def test_groq_empty_choices_are_a_sanitized_provider_response_error():
    class Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def create(self, **_kwargs):
            return SimpleNamespace(id="id", choices=[], usage=None)

        async def close(self):
            pass

    adapter = GroqAdapter("synthetic-provider-secret", "openai/gpt-oss-120b", client=Client())

    with pytest.raises(ProviderResponseError, match="malformed completion response") as exc:
        await adapter.complete([{"role": "user", "content": "private prompt"}])

    assert "synthetic-provider-secret" not in str(exc.value)
    assert "private prompt" not in str(exc.value)
    await adapter.aclose()


class FakeGoogleAPIError(Exception):
    def __init__(self, code: int):
        self.code = code


@pytest.mark.parametrize("status_code", [503, 504])
@pytest.mark.asyncio
async def test_gemini_upstream_unavailable_errors_remain_classified_for_fallback(status_code):
    client = FakeGeminiClient(FakeGoogleAPIError(status_code))
    adapter = GeminiAdapter("secret", "gemini-3.8-flash", client=client)

    with pytest.raises(ProviderUnavailableError) as exc:
        await adapter.complete([{"role": "user", "content": "hi"}])

    assert exc.value.status_code == status_code
    assert exc.value.upstream_exception_type == "FakeGoogleAPIError"
    await adapter.aclose()


@pytest.mark.asyncio
async def test_gemini_malformed_success_response_remains_provider_response_error():
    client = FakeGeminiClient(SimpleNamespace())
    adapter = GeminiAdapter("secret", "gemini-3.8-flash", client=client)

    with pytest.raises(ProviderResponseError, match="malformed completion response"):
        await adapter.complete([{"role": "user", "content": "hi"}])

    await adapter.aclose()


@pytest.mark.asyncio
async def test_gemini_normalizes_text_without_usage_or_candidates():
    client = FakeGeminiClient(SimpleNamespace(text="answer", candidates=[]))
    adapter = GeminiAdapter("secret", "gemini-3.8-flash", client=client)

    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.content == "answer"
    assert result.model == "gemini-3.8-flash"
    assert result.finish_reason is None
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (None, None, None)
    await adapter.aclose()


class FakeSDKTimeoutError(Exception):
    pass


class FakeSDKConnectionError(Exception):
    pass


@pytest.mark.asyncio
async def test_gemini_sdk_timeout_is_normalized_without_exposing_exception_message():
    client = FakeGeminiClient(FakeSDKTimeoutError("private timeout diagnostic"))
    adapter = GeminiAdapter("secret", "gemini-3.8-flash", client=client)

    with pytest.raises(ProviderTimeoutError) as exc:
        await adapter.complete([{"role": "user", "content": "private prompt"}])

    assert "private timeout diagnostic" not in str(exc.value)
    assert "secret" not in str(exc.value)
    assert "private prompt" not in str(exc.value)
    await adapter.aclose()


@pytest.mark.parametrize(
    "exc, expected, status, upstream_type",
    [
        (SimpleNamespace(status_code=401), ProviderAuthenticationError, 401, None),
        (SimpleNamespace(status_code=429), RateLimitError, 429, None),
        (FakeGoogleAPIError(503), ProviderUnavailableError, 503, "FakeGoogleAPIError"),
        (FakeGoogleAPIError(504), ProviderUnavailableError, 504, "FakeGoogleAPIError"),
        (FakeSDKTimeoutError("timeout"), ProviderTimeoutError, None, "FakeSDKTimeoutError"),
        (FakeSDKConnectionError("connection"), ProviderConnectionError, None, "FakeSDKConnectionError"),
        (SimpleNamespace(status_code=400), ProviderRequestError, 400, "SimpleNamespace"),
        (ValueError("misc"), ProviderSDKError, None, "ValueError"),
    ],
)
def test_sdk_error_classification_preserves_sanitized_type_and_status(exc, expected, status, upstream_type):
    mapped = map_sdk_error(exc)
    assert isinstance(mapped, expected)
    if status is not None:
        assert mapped.status_code == status
    if upstream_type is not None:
        assert mapped.upstream_exception_type == upstream_type
        assert upstream_type in str(mapped)

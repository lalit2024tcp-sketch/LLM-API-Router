import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.providers.base import (
    CompletionResult,
    ProviderRequestError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.providers.factory import ProviderRegistry


class FakeProvider:
    def __init__(self, result=None, error=None):
        self.result = result or CompletionResult("completion-id", "upstream-model", "answer", "stop", 3, 2, 5)
        self.error = error
        self.calls = []

    async def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls.append((messages, temperature, max_tokens))
        if self.error:
            raise self.error
        return self.result

    async def aclose(self):
        pass


@pytest.fixture
def provider_registry(monkeypatch):
    adapters = {
        ("groq", "openai/gpt-oss-120b"): FakeProvider(),
        ("nvidia", "minimaxai/minimax-m3.1-flash"): FakeProvider(),
        ("gemini", "gemini-3.8-flash"): FakeProvider(),
        ("nvidia", "qwen/qwen4-35b-a3b"): FakeProvider(),
    }

    async def open_registry(registry):
        registry.adapters = adapters

    async def close_registry(registry):
        registry.adapters.clear()

    monkeypatch.setattr(ProviderRegistry, "open", open_registry)
    monkeypatch.setattr(ProviderRegistry, "close", close_registry)
    with TestClient(app) as client:
        yield client, adapters


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200


def test_completion_returns_openai_compatible_response(provider_registry) -> None:
    client, adapters = provider_registry
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "fast",
            "messages": [{"role": "user", "content": "Hi"}],
            "temperature": 0.2,
            "max_tokens": 12,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["model"] == "fast"
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "answer"}
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
    assert adapters[("groq", "openai/gpt-oss-120b")].calls == [
        ([{"role": "user", "content": "Hi"}], 0.2, 12)
    ]


def test_unknown_alias_returns_structured_400(provider_registry) -> None:
    client, _ = provider_registry
    response = client.post(
        "/v1/chat/completions",
        json={"model": "unknown", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "model_not_found"


def test_invalid_request_is_rejected_by_schema(provider_registry) -> None:
    client, _ = provider_registry
    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [], "stream": False},
    )
    assert response.status_code == 422


def test_eligible_provider_error_falls_back_once(provider_registry) -> None:
    client, adapters = provider_registry
    primary = adapters[("groq", "openai/gpt-oss-120b")]
    fallback = adapters[("nvidia", "minimaxai/minimax-m3.1-flash")]
    primary.error = ProviderUnavailableError("unavailable", 503)

    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "fast"
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "answer"}
    assert primary.calls and len(primary.calls) == len(fallback.calls) == 1


def test_noneligible_provider_error_does_not_fall_back(provider_registry) -> None:
    client, adapters = provider_registry
    primary = adapters[("groq", "openai/gpt-oss-120b")]
    fallback = adapters[("nvidia", "minimaxai/minimax-m3.1-flash")]
    primary.error = ProviderRequestError("invalid request", 400)

    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 502
    assert "invalid request" not in response.text
    assert fallback.calls == []


def test_fallback_exhaustion_returns_sanitized_error(provider_registry) -> None:
    client, adapters = provider_registry
    primary = adapters[("groq", "openai/gpt-oss-120b")]
    fallback = adapters[("nvidia", "minimaxai/minimax-m3.1-flash")]
    primary.error = RateLimitError("primary secret diagnostic")
    fallback.error = ProviderUnavailableError("fallback secret diagnostic", 503)

    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 502
    assert "secret diagnostic" not in response.text
    assert len(primary.calls) == len(fallback.calls) == 1


def test_empty_assistant_content_is_not_returned_as_success(provider_registry) -> None:
    client, adapters = provider_registry
    adapters[("groq", "openai/gpt-oss-120b")].result = CompletionResult(
        "completion-id", "upstream-model", "  ", "stop"
    )

    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "provider_error"


def test_nullable_usage_is_preserved(provider_registry) -> None:
    client, adapters = provider_registry
    adapters[("groq", "openai/gpt-oss-120b")].result = CompletionResult(
        "completion-id", "upstream-model", "answer", None
    )

    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 200
    assert response.json()["choices"][0]["finish_reason"] is None
    assert response.json()["usage"] is None

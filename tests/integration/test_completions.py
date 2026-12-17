import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.core.yaml_config import load_routing_config
from app.db.database import get_db
from app.db.models import Base
from app.main import app
from app.providers.base import (
    CompletionResult,
    ProviderRequestError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.providers.factory import ProviderRegistry
from app.services.api_keys import provision_gateway_api_key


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
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    credentials = {}
    adapters = {
        ("groq", "openai/gpt-oss-120b"): FakeProvider(),
        ("nvidia", "minimaxai/minimax-m3.1-flash"): FakeProvider(),
        ("gemini", "gemini-3.8-flash"): FakeProvider(),
        ("nvidia", "qwen/qwen4-35b-a3b"): FakeProvider(),
    }

    async def init_test_database():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def close_test_database():
        await engine.dispose()

    async def override_get_db():
        async with session_factory() as session:
            yield session

    async def open_registry(registry):
        registry.adapters = adapters
        async with session_factory() as session:
            credentials["all"] = await provision_gateway_api_key(
                session,
                name="integration all aliases",
                permitted_model_aliases=list(load_routing_config().models),
            )
            credentials["limited"] = await provision_gateway_api_key(
                session,
                name="integration fast only",
                permitted_model_aliases=["fast"],
            )

    async def close_registry(registry):
        registry.adapters.clear()

    monkeypatch.setattr(ProviderRegistry, "open", open_registry)
    monkeypatch.setattr(ProviderRegistry, "close", close_registry)
    monkeypatch.setattr(main, "init_db", init_test_database)
    monkeypatch.setattr(main, "close_db", close_test_database)
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            client.headers["Authorization"] = f"Bearer {credentials['all'].api_key}"
            yield client, adapters, credentials
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200


def test_completion_returns_openai_compatible_response(provider_registry) -> None:
    client, adapters, _credentials = provider_registry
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
    client, _, _credentials = provider_registry
    response = client.post(
        "/v1/chat/completions",
        json={"model": "unknown", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "model_not_found"


def test_invalid_request_is_rejected_by_schema(provider_registry) -> None:
    client, _, _credentials = provider_registry
    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [], "stream": False},
    )
    assert response.status_code == 422


def test_missing_and_malformed_gateway_credentials_do_not_reach_providers(provider_registry) -> None:
    client, adapters, _credentials = provider_registry
    valid_authorization = client.headers.pop("Authorization")
    try:
        missing = client.post(
            "/v1/chat/completions",
            json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
        )
    finally:
        client.headers["Authorization"] = valid_authorization
    malformed = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
        headers={"Authorization": "Basic not-a-bearer-token"},
    )

    assert missing.status_code == malformed.status_code == 401
    assert all(provider.calls == [] for provider in adapters.values())


def test_authenticated_key_without_alias_permission_is_denied_before_provider_calls(provider_registry) -> None:
    client, adapters, credentials = provider_registry
    response = client.post(
        "/v1/chat/completions",
        json={"model": "reasoning", "messages": [{"role": "user", "content": "Hi"}]},
        headers={"Authorization": f"Bearer {credentials['limited'].api_key}"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "model_forbidden"
    assert all(provider.calls == [] for provider in adapters.values())


def test_eligible_provider_error_falls_back_once(provider_registry) -> None:
    client, adapters, _credentials = provider_registry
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
    client, adapters, _credentials = provider_registry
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
    client, adapters, _credentials = provider_registry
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
    client, adapters, _credentials = provider_registry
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
    client, adapters, _credentials = provider_registry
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

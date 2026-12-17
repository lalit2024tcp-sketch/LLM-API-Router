import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.core.yaml_config import load_routing_config
from app.db.database import get_db
from app.db.models import Base, RequestUsageLog
from app.main import app
from app.providers.base import (
    CompletionResult,
    ProviderRequestError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.providers.factory import ProviderRegistry
from app.services.api_keys import provision_gateway_api_key
from app.db.models import GatewayAPIKey
from sqlalchemy import select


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
            client._rate_test_session_factory = session_factory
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
    assert response.headers["x-ratelimit-limit"] == "60"
    assert response.headers["x-ratelimit-remaining"] == "59"
    assert "x-ratelimit-reset" in response.headers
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


def test_rate_limited_request_has_headers_and_skips_providers(provider_registry, monkeypatch):
    client, adapters, credentials = provider_registry
    key = credentials["all"]
    session_factory = client._rate_test_session_factory

    async def set_limit():
        async with session_factory() as session:
            from sqlalchemy import select
            from app.db.models import GatewayAPIKey
            record = await session.scalar(select(GatewayAPIKey).where(GatewayAPIKey.id == key.id))
            record.rate_limit_per_minute = 1
            await session.commit()

    import anyio
    monkeypatch.setattr("app.api.completions.time.time", lambda: 125)
    anyio.run(set_limit)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    first = client.post("/v1/chat/completions", json=payload)
    calls = sum(len(provider.calls) for provider in adapters.values())
    second = client.post("/v1/chat/completions", json=payload)
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["x-ratelimit-limit"] == "1"
    assert second.headers["x-ratelimit-remaining"] == "0"
    assert second.headers["retry-after"] == "55"
    assert sum(len(provider.calls) for provider in adapters.values()) == calls


def _set_key_limit(client, key_id, limit):
    async def update():
        async with client._rate_test_session_factory() as session:
            record = await session.scalar(select(GatewayAPIKey).where(GatewayAPIKey.id == key_id))
            record.rate_limit_per_minute = limit
            await session.commit()

    import anyio
    anyio.run(update)


def _usage_rows(client):
    async def read():
        async with client._rate_test_session_factory() as session:
            return list((await session.scalars(select(RequestUsageLog).order_by(RequestUsageLog.id))).all())

    import anyio
    return anyio.run(read)


def test_success_persists_one_private_usage_record_and_request_id(provider_registry):
    client, _adapters, credentials = provider_registry
    prompt = "sensitive prompt content"
    response = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": prompt}]})
    rows = _usage_rows(client)
    assert response.status_code == 200
    assert response.headers["x-request-id"] == rows[0].request_id
    assert len(rows) == 1
    row = rows[0]
    assert row.gateway_api_key_id == credentials["all"].id
    assert (row.requested_alias, row.primary_provider, row.primary_model) == ("fast", "groq", "openai/gpt-oss-120b")
    assert (row.selected_provider, row.selected_model) == ("groq", "openai/gpt-oss-120b")
    assert row.status_code == 200 and row.outcome == "success" and row.latency_ms >= 0
    assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (3, 2, 5)
    assert row.fallback_attempted is False and row.fallback_used is False
    assert prompt not in repr(row) and "answer" not in repr(row)
    assert credentials["all"].api_key not in repr(row)


def test_missing_usage_is_stored_as_null(provider_registry):
    client, adapters, _credentials = provider_registry
    adapters[("groq", "openai/gpt-oss-120b")].result = CompletionResult("id", "upstream", "answer", "stop")
    client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    row = _usage_rows(client)[0]
    assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (None, None, None)


def test_fallback_usage_log_and_failure_usage_log(provider_registry):
    client, adapters, _credentials = provider_registry
    primary = adapters[("groq", "openai/gpt-oss-120b")]
    fallback = adapters[("nvidia", "minimaxai/minimax-m3.1-flash")]
    primary.error = ProviderUnavailableError("private diagnostic", 503)
    response = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    row = _usage_rows(client)[0]
    assert response.status_code == 200 and row.fallback_attempted and row.fallback_used
    assert row.selected_provider == "nvidia" and row.error_category is None
    assert len(_usage_rows(client)) == 1


def test_failed_fallback_logs_last_attempt_and_sanitized_category(provider_registry):
    client, adapters, _credentials = provider_registry
    adapters[("groq", "openai/gpt-oss-120b")].error = RateLimitError("secret primary diagnostic")
    adapters[("nvidia", "minimaxai/minimax-m3.1-flash")].error = ProviderUnavailableError("secret fallback diagnostic", 503)
    response = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    row = _usage_rows(client)[0]
    assert response.status_code == row.status_code == 502
    assert row.fallback_attempted and not row.fallback_used
    assert row.selected_provider == "nvidia" and row.error_category == "provider_unavailable"
    assert "secret" not in repr(row)


def test_unknown_and_forbidden_aliases_are_logged(provider_registry):
    client, _adapters, credentials = provider_registry
    payload = {"messages": [{"role": "user", "content": "Hi"}]}
    unknown = client.post("/v1/chat/completions", json={**payload, "model": "missing"})
    forbidden = client.post("/v1/chat/completions", json={**payload, "model": "reasoning"}, headers={"Authorization": f"Bearer {credentials['limited'].api_key}"})
    rows = _usage_rows(client)
    assert (unknown.status_code, forbidden.status_code) == (400, 403)
    assert [row.error_category for row in rows] == ["unknown_alias", "unauthorized_alias"]


def test_rate_limited_and_invalid_auth_logging(provider_registry):
    client, _adapters, credentials = provider_registry
    _set_key_limit(client, credentials["all"].id, 1)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    client.post("/v1/chat/completions", json=payload)
    limited = client.post("/v1/chat/completions", json=payload)
    assert limited.status_code == 429
    assert _usage_rows(client)[-1].outcome == "rate_limited"
    count = len(_usage_rows(client))
    invalid = client.post("/v1/chat/completions", json=payload, headers={"Authorization": "Bearer malformed"})
    assert invalid.status_code == 401
    assert len(_usage_rows(client)) == count


def test_usage_log_failure_does_not_change_success(provider_registry, monkeypatch):
    client, adapters, _credentials = provider_registry

    async def fail(_session, **_fields):
        raise RuntimeError("private database diagnostic")

    monkeypatch.setattr("app.api.completions.persist_usage_log", fail)
    response = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    assert response.status_code == 200
    assert len(adapters[("groq", "openai/gpt-oss-120b")].calls) == 1


def test_invalid_aliases_do_not_consume_quota(provider_registry):
    client, _adapters, credentials = provider_registry
    _set_key_limit(client, credentials["all"].id, 1)
    payload = {"messages": [{"role": "user", "content": "Hi"}]}
    unknown = client.post("/v1/chat/completions", json={**payload, "model": "not-real"})
    valid = client.post("/v1/chat/completions", json={**payload, "model": "fast"})
    assert unknown.status_code == 400
    assert valid.status_code == 200
    assert valid.headers["x-ratelimit-remaining"] == "0"

    limited = credentials["limited"]
    _set_key_limit(client, limited.id, 1)
    forbidden = client.post("/v1/chat/completions", json={**payload, "model": "reasoning"}, headers={"Authorization": f"Bearer {limited.api_key}"})
    authorized = client.post("/v1/chat/completions", json={**payload, "model": "fast"}, headers={"Authorization": f"Bearer {limited.api_key}"})
    assert forbidden.status_code == 403
    assert authorized.status_code == 200
    assert authorized.headers["x-ratelimit-remaining"] == "0"


def test_invalid_credentials_do_not_consume_quota(provider_registry):
    client, _adapters, credentials = provider_registry
    _set_key_limit(client, credentials["all"].id, 1)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    saved_authorization = client.headers.pop("Authorization")
    try:
        missing = client.post("/v1/chat/completions", json=payload)
    finally:
        client.headers["Authorization"] = saved_authorization
    malformed = client.post("/v1/chat/completions", json=payload, headers={"Authorization": "Bearer malformed"})
    unknown = client.post("/v1/chat/completions", json=payload, headers={"Authorization": f"Bearer msw_{'A' * 43}"})
    valid = client.post("/v1/chat/completions", json=payload, headers={"Authorization": f"Bearer {credentials['all'].api_key}"})
    assert [missing.status_code, malformed.status_code, unknown.status_code] == [401, 401, 401]
    assert valid.status_code == 200
    assert valid.headers["x-ratelimit-remaining"] == "0"


def test_fallback_consumes_one_gateway_quota_unit(provider_registry):
    client, adapters, credentials = provider_registry
    _set_key_limit(client, credentials["all"].id, 1)
    primary = adapters[("groq", "openai/gpt-oss-120b")]
    fallback = adapters[("nvidia", "minimaxai/minimax-m3.1-flash")]
    primary.error = ProviderUnavailableError("unavailable", 503)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    response = client.post("/v1/chat/completions", json=payload)
    rejected = client.post("/v1/chat/completions", json=payload)
    assert response.status_code == 200 and len(primary.calls) == len(fallback.calls) == 1
    assert rejected.status_code == 429


def test_upstream_failure_consumes_quota(provider_registry):
    client, adapters, credentials = provider_registry
    _set_key_limit(client, credentials["all"].id, 1)
    adapters[("groq", "openai/gpt-oss-120b")].error = ProviderRequestError("upstream rejected", 400)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    failed = client.post("/v1/chat/completions", json=payload)
    limited = client.post("/v1/chat/completions", json=payload)
    assert failed.status_code == 502
    assert limited.status_code == 429


def test_rate_limit_database_failure_returns_sanitized_503(provider_registry, monkeypatch):
    client, adapters, _credentials = provider_registry

    async def fail(*_args, **_kwargs):
        raise RuntimeError("SQLITE_PATH=/private/secret.db SELECT secret credentials")

    monkeypatch.setattr("app.api.completions.consume_request", fail)
    response = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    assert response.status_code == 503
    assert all(secret not in response.text for secret in ("SQLITE_PATH", "/private/secret.db", "SELECT", "credentials", "RuntimeError"))
    assert all(not provider.calls for provider in adapters.values())

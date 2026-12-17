import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.core.yaml_config import load_routing_config
from app.db.database import get_db
from app.db.models import APIKeyRateLimit, Base, RequestUsageLog
from app.main import app
from app.providers.base import (
    CompletionResult,
    ProviderRequestError,
    ProviderTimeoutError,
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


def test_models_endpoint_lists_configured_authorized_aliases_without_secrets(provider_registry):
    client, _adapters, credentials = provider_registry
    configured_aliases = list(load_routing_config().models)

    response = client.get("/v1/models")

    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "list"
    assert [item["id"] for item in body["data"]] == configured_aliases
    assert all(
        item == {
            "id": alias,
            "object": "model",
            "created": 0,
            "owned_by": "ModelSwitch",
        }
        for item, alias in zip(body["data"], configured_aliases)
    )
    assert all(
        secret not in response.text
        for secret in (
            credentials["all"].api_key,
            credentials["limited"].api_key,
            "openai/gpt-oss-120b",
            "gemini-3.8-flash",
            "qwen/qwen4-35b-a3b",
            "minimaxai/minimax-m3.1-flash",
        )
    )


def test_models_endpoint_filters_aliases_to_key_permissions(provider_registry):
    client, _adapters, credentials = provider_registry

    response = client.get(
        "/v1/models",
        headers={"Authorization": f"Bearer {credentials['limited'].api_key}"},
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["data"]] == ["fast"]


def test_models_endpoint_does_not_consume_completion_quota(provider_registry):
    client, _adapters, credentials = provider_registry

    response = client.get("/v1/models")

    async def read_quota():
        async with client._rate_test_session_factory() as session:
            return await session.get(APIKeyRateLimit, credentials["all"].id)

    assert response.status_code == 200
    assert client.portal.call(read_quota) is None


def test_models_endpoint_rejects_missing_and_invalid_credentials(provider_registry):
    client, _adapters, _credentials = provider_registry
    valid_authorization = client.headers.pop("Authorization")
    try:
        missing = client.get("/v1/models")
    finally:
        client.headers["Authorization"] = valid_authorization
    invalid = client.get(
        "/v1/models",
        headers={"Authorization": "Bearer malformed"},
    )

    assert missing.status_code == invalid.status_code == 401
    assert missing.json()["detail"] == invalid.json()["detail"] == "Invalid or missing API credentials"


@pytest.mark.parametrize("state", ["inactive", "revoked"])
def test_models_endpoint_rejects_inactive_or_revoked_credentials(provider_registry, state):
    from datetime import datetime, timezone

    client, _adapters, credentials = provider_registry
    key = credentials["all"]

    async def set_key_state(active, revoked_at):
        async with client._rate_test_session_factory() as session:
            record = await session.get(GatewayAPIKey, key.id)
            record.is_active = active
            record.revoked_at = revoked_at
            await session.commit()

    if state == "inactive":
        client.portal.call(set_key_state, False, None)
    else:
        client.portal.call(set_key_state, True, datetime.now(timezone.utc))

    response = client.get("/v1/models")

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing API credentials"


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
    assert body["provider"] == "groq"
    assert body["provider_model_id"] == "upstream-model"
    assert isinstance(body["latency_ms"], int) and body["latency_ms"] >= 0
    assert body["fallback_attempted"] is False
    assert body["fallback_succeeded"] is False
    assert body["primary_provider"] == "groq"
    assert body["primary_model_id"] == "openai/gpt-oss-120b"
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "answer"}
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
    assert adapters[("groq", "openai/gpt-oss-120b")].calls == [
        ([{"role": "user", "content": "Hi"}], 0.2, 12)
    ]


@pytest.mark.parametrize(
    "alias, primary_provider, primary_model, fallback_provider, fallback_model",
    [
        ("fast", "groq", "openai/gpt-oss-120b", "nvidia", "minimaxai/minimax-m3.1-flash"),
        ("balanced", "gemini", "gemini-3.8-flash", "nvidia", "qwen/qwen4-35b-a3b"),
        ("reasoning", "nvidia", "qwen/qwen4-35b-a3b", "groq", "openai/gpt-oss-120b"),
    ],
)
def test_each_alias_returns_its_primary_provider_response(
    provider_registry, alias, primary_provider, primary_model, fallback_provider, fallback_model
):
    client, adapters, _credentials = provider_registry
    primary = adapters[(primary_provider, primary_model)]
    primary.result = CompletionResult("primary-id", primary_model, "primary answer", "stop", 2, 1, 3)

    response = client.post(
        "/v1/chat/completions",
        json={"model": alias, "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["model"] == alias
    assert body["provider"] == primary_provider
    assert body["provider_model_id"] == primary_model
    assert body["primary_provider"] == primary_provider
    assert body["primary_model_id"] == primary_model
    assert body["fallback_attempted"] is False
    assert body["fallback_succeeded"] is False
    assert body["choices"][0]["message"]["content"] == "primary answer"
    assert len(primary.calls) == 1
    assert adapters[(fallback_provider, fallback_model)].calls == []


@pytest.mark.parametrize(
    "alias, primary_provider, primary_model, fallback_provider, fallback_model",
    [
        ("fast", "groq", "openai/gpt-oss-120b", "nvidia", "minimaxai/minimax-m3.1-flash"),
        ("balanced", "gemini", "gemini-3.8-flash", "nvidia", "qwen/qwen4-35b-a3b"),
        ("reasoning", "nvidia", "qwen/qwen4-35b-a3b", "groq", "openai/gpt-oss-120b"),
    ],
)
def test_each_alias_returns_its_configured_fallback_response(
    provider_registry, alias, primary_provider, primary_model, fallback_provider, fallback_model
):
    client, adapters, _credentials = provider_registry
    primary = adapters[(primary_provider, primary_model)]
    fallback = adapters[(fallback_provider, fallback_model)]
    primary.error = ProviderUnavailableError("private primary diagnostic", 503)
    fallback.result = CompletionResult("fallback-id", fallback_model, "fallback answer", "stop", 2, 1, 3)

    response = client.post(
        "/v1/chat/completions",
        json={"model": alias, "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["model"] == alias
    assert body["provider"] == fallback_provider
    assert body["provider_model_id"] == fallback_model
    assert body["primary_provider"] == primary_provider
    assert body["primary_model_id"] == primary_model
    assert body["fallback_attempted"] is True
    assert body["fallback_succeeded"] is True
    assert body["choices"][0]["message"]["content"] == "fallback answer"
    assert len(primary.calls) == len(fallback.calls) == 1


@pytest.mark.parametrize(
    "alias, primary_provider, primary_model, fallback_provider, fallback_model",
    [
        ("fast", "groq", "openai/gpt-oss-120b", "nvidia", "minimaxai/minimax-m3.1-flash"),
        ("balanced", "gemini", "gemini-3.8-flash", "nvidia", "qwen/qwen4-35b-a3b"),
        ("reasoning", "nvidia", "qwen/qwen4-35b-a3b", "groq", "openai/gpt-oss-120b"),
    ],
)
def test_each_alias_sanitizes_failure_after_one_fallback_attempt(
    provider_registry, alias, primary_provider, primary_model, fallback_provider, fallback_model
):
    client, adapters, _credentials = provider_registry
    primary = adapters[(primary_provider, primary_model)]
    fallback = adapters[(fallback_provider, fallback_model)]
    primary.error = RateLimitError("private primary diagnostic")
    fallback.error = ProviderUnavailableError("private fallback diagnostic", 503)

    response = client.post(
        "/v1/chat/completions",
        json={"model": alias, "messages": [{"role": "user", "content": "private prompt"}]},
    )

    assert response.status_code == 502
    assert "private" not in response.text
    assert "private prompt" not in response.text
    assert response.json()["error"]["metadata"] == {
        "fallback_attempted": True,
        "fallback_succeeded": False,
        "primary_provider": primary_provider,
        "primary_model_id": primary_model,
        "failure_category": "provider_unavailable",
    }
    assert len(primary.calls) == len(fallback.calls) == 1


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


@pytest.mark.parametrize(
    "body, content, content_type",
    [
        ({}, None, None),
        ({"model": "fast", "messages": [{"role": "tool", "content": "x"}]}, None, None),
        ({"model": "fast", "messages": ["malformed message"]}, None, None),
        ({"model": "fast", "messages": [{"role": "user", "content": "Hi"}], "unexpected": True}, None, None),
        (None, "{malformed json", "application/json"),
    ],
    ids=["missing-fields", "invalid-role", "malformed-message", "unsupported-option", "malformed-json"],
)
def test_malformed_requests_return_validation_errors_without_provider_calls(
    provider_registry, body, content, content_type
):
    client, adapters, _credentials = provider_registry
    if content is None:
        response = client.post("/v1/chat/completions", json=body)
    else:
        response = client.post(
            "/v1/chat/completions",
            content=content,
            headers={"Content-Type": content_type},
        )

    assert response.status_code == 422
    assert "Traceback" not in response.text
    assert all(provider.calls == [] for provider in adapters.values())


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
    assert missing.json()["detail"] == malformed.json()["detail"] == "Invalid or missing API credentials"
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
    assert body["provider"] == "nvidia"
    assert body["provider_model_id"] == "upstream-model"
    assert body["fallback_attempted"] is True
    assert body["fallback_succeeded"] is True
    assert body["primary_provider"] == "groq"
    assert body["primary_model_id"] == "openai/gpt-oss-120b"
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
    error_metadata = response.json()["error"]["metadata"]
    assert error_metadata["fallback_attempted"] is False
    assert error_metadata["fallback_succeeded"] is False
    assert error_metadata["primary_provider"] == "groq"
    assert error_metadata["failure_category"] == "provider_error"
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
    error_metadata = response.json()["error"]["metadata"]
    assert error_metadata == {
        "fallback_attempted": True,
        "fallback_succeeded": False,
        "primary_provider": "groq",
        "primary_model_id": "openai/gpt-oss-120b",
        "failure_category": "provider_unavailable",
    }
    assert len(primary.calls) == len(fallback.calls) == 1


def test_fallback_timeout_returns_sanitized_gateway_timeout(provider_registry) -> None:
    client, adapters, _credentials = provider_registry
    primary = adapters[("groq", "openai/gpt-oss-120b")]
    fallback = adapters[("nvidia", "minimaxai/minimax-m3.1-flash")]
    primary.error = ProviderUnavailableError("private primary diagnostic", 503)
    fallback.error = ProviderTimeoutError("private timeout diagnostic with secret credential")

    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "private prompt"}]},
    )

    assert response.status_code == 504
    assert response.headers.get("x-request-id")
    assert response.json()["error"]["code"] == "provider_timeout"
    assert response.json()["error"]["metadata"] == {
        "fallback_attempted": True,
        "fallback_succeeded": False,
        "primary_provider": "groq",
        "primary_model_id": "openai/gpt-oss-120b",
        "failure_category": "provider_timeout",
    }
    assert all(secret not in response.text for secret in ("private", "credential"))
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
    body = response.json()
    assert body["choices"][0]["finish_reason"] is None
    assert body["usage"] is None
    assert body["provider"] == "groq"
    assert body["provider_model_id"] == "upstream-model"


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

    monkeypatch.setattr("app.api.completions.time.time", lambda: 125)
    client.portal.call(set_limit)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    first = client.post("/v1/chat/completions", json=payload)
    calls = sum(len(provider.calls) for provider in adapters.values())
    second = client.post("/v1/chat/completions", json=payload)
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["x-ratelimit-limit"] == "1"
    assert second.headers["x-ratelimit-remaining"] == "0"
    assert second.headers["x-ratelimit-reset"] == "180"
    assert second.headers["retry-after"] == "55"
    assert sum(len(provider.calls) for provider in adapters.values()) == calls


def _set_key_limit(client, key_id, limit):
    async def update():
        async with client._rate_test_session_factory() as session:
            record = await session.scalar(select(GatewayAPIKey).where(GatewayAPIKey.id == key_id))
            record.rate_limit_per_minute = limit
            await session.commit()

    client.portal.call(update)


def _usage_rows(client):
    async def read():
        async with client._rate_test_session_factory() as session:
            return list((await session.scalars(select(RequestUsageLog).order_by(RequestUsageLog.id))).all())

    return client.portal.call(read)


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

    async def read_quota():
        async with client._rate_test_session_factory() as session:
            return await session.get(APIKeyRateLimit, credentials["all"].id)

    quota = client.portal.call(read_quota)
    assert quota is not None
    assert quota.request_count == 1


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


def test_usage_log_failure_does_not_replace_provider_failure(provider_registry, monkeypatch):
    client, adapters, _credentials = provider_registry
    adapters[("groq", "openai/gpt-oss-120b")].error = ProviderRequestError(
        "private provider diagnostic", 400
    )

    async def fail(_session, **_fields):
        raise RuntimeError("private database diagnostic")

    monkeypatch.setattr("app.api.completions.persist_usage_log", fail)
    response = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "provider_error"
    assert response.json()["error"]["message"] == "Upstream provider request failed"
    assert "private" not in response.text
    assert len(adapters[("groq", "openai/gpt-oss-120b")].calls) == 1
    assert adapters[("nvidia", "minimaxai/minimax-m3.1-flash")].calls == []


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
    client, adapters, credentials = provider_registry
    _set_key_limit(client, credentials["all"].id, 1)
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}
    saved_authorization = client.headers.pop("Authorization")
    try:
        missing = client.post("/v1/chat/completions", json=payload)
    finally:
        client.headers["Authorization"] = saved_authorization
    malformed = client.post("/v1/chat/completions", json=payload, headers={"Authorization": "Bearer malformed"})
    unsupported = client.post("/v1/chat/completions", json=payload, headers={"Authorization": "Basic anything"})
    empty_bearer = client.post("/v1/chat/completions", json=payload, headers={"Authorization": "Bearer "})
    unknown = client.post("/v1/chat/completions", json=payload, headers={"Authorization": f"Bearer msw_{'A' * 43}"})
    assert [missing.status_code, malformed.status_code, unsupported.status_code, empty_bearer.status_code, unknown.status_code] == [401] * 5
    assert all(
        response.json()["detail"] == "Invalid or missing API credentials"
        for response in (missing, malformed, unsupported, empty_bearer, unknown)
    )
    assert len(_usage_rows(client)) == 0
    assert all(provider.calls == [] for provider in adapters.values())
    valid = client.post("/v1/chat/completions", json=payload, headers={"Authorization": f"Bearer {credentials['all'].api_key}"})
    assert valid.status_code == 200
    assert valid.headers["x-ratelimit-remaining"] == "0"
    assert len(_usage_rows(client)) == 1


def test_inactive_and_revoked_credentials_have_no_request_side_effects(provider_registry):
    from datetime import datetime, timezone

    client, adapters, credentials = provider_registry
    key = credentials["all"]

    async def set_key_state(active, revoked_at):
        async with client._rate_test_session_factory() as session:
            record = await session.get(GatewayAPIKey, key.id)
            record.is_active = active
            record.revoked_at = revoked_at
            await session.commit()

    async def read_quota():
        async with client._rate_test_session_factory() as session:
            return await session.get(APIKeyRateLimit, key.id)

    def assert_rejected_without_side_effects(response):
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid or missing API credentials"
        assert len(_usage_rows(client)) == 0
        assert client.portal.call(read_quota) is None
        assert all(provider.calls == [] for provider in adapters.values())

    client.portal.call(set_key_state, False, None)
    inactive = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
        headers={"Authorization": f"Bearer {key.api_key}"},
    )
    assert_rejected_without_side_effects(inactive)

    client.portal.call(set_key_state, True, datetime.now(timezone.utc))
    revoked = client.post(
        "/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]},
        headers={"Authorization": f"Bearer {key.api_key}"},
    )
    assert_rejected_without_side_effects(revoked)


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


def test_rate_limit_database_failure_returns_sanitized_503(provider_registry, monkeypatch, caplog):
    client, adapters, _credentials = provider_registry

    async def fail(*_args, **_kwargs):
        raise RuntimeError("SQLITE_PATH=/private/secret.db SELECT secret credentials")

    monkeypatch.setattr("app.api.completions.consume_request", fail)
    response = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    assert response.status_code == 503
    assert all(secret not in response.text for secret in ("SQLITE_PATH", "/private/secret.db", "SELECT", "credentials", "RuntimeError"))
    assert all(secret not in caplog.text for secret in ("SQLITE_PATH", "/private/secret.db", "SELECT", "credentials"))
    assert "Rate limit database operation failed (RuntimeError)" in caplog.text
    assert all(not provider.calls for provider in adapters.values())


def test_admin_summary_and_key_listing_require_admin_and_exclude_secrets(provider_registry, monkeypatch):
    from types import SimpleNamespace
    client, _adapters, credentials = provider_registry
    monkeypatch.setattr("app.api.auth.get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))
    client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    denied = client.get("/admin/usage/summary", headers={"X-Admin-API-Key": credentials["all"].api_key})
    summary = client.get("/admin/usage/summary", headers={"X-Admin-API-Key": "admin-secret"})
    usage = client.get("/admin/usage", headers={"X-Admin-API-Key": "admin-secret"})
    keys = client.get("/admin/api-keys", headers={"X-Admin-API-Key": "admin-secret"})
    assert denied.status_code == 401
    assert summary.status_code == usage.status_code == keys.status_code == 200
    assert summary.json()["total_requests"] == 1
    assert summary.json()["prompt_tokens"] == 3
    assert credentials["all"].api_key not in keys.text
    assert "key_hash" not in keys.text
    assert credentials["all"].api_key not in usage.text
    assert "key_hash" not in usage.text
    assert '"Hi"' not in usage.text and '"answer"' not in usage.text


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/admin/usage/summary"),
        ("GET", "/admin/usage"),
        ("GET", "/admin/api-keys"),
        ("POST", "/admin/api-keys/1/revoke"),
    ],
)
@pytest.mark.parametrize("admin_header", [None, "", "wrong-secret"], ids=["missing", "empty", "wrong"])
def test_every_admin_endpoint_rejects_invalid_admin_credentials(
    provider_registry, monkeypatch, method, path, admin_header
):
    from types import SimpleNamespace

    client, _adapters, _credentials = provider_registry
    monkeypatch.setattr("app.api.auth.get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))
    headers = {} if admin_header is None else {"X-Admin-API-Key": admin_header}

    response = client.request(method, path, headers=headers)

    assert response.status_code == 401
    assert "admin-secret" not in response.text
    assert "wrong-secret" not in response.text


def test_admin_key_revocation_is_idempotent_and_blocks_gateway_auth(provider_registry, monkeypatch):
    from types import SimpleNamespace
    client, _adapters, credentials = provider_registry
    monkeypatch.setattr("app.api.auth.get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))
    headers = {"X-Admin-API-Key": "admin-secret"}
    path = f"/admin/api-keys/{credentials['all'].id}/revoke"
    client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    first = client.post(path, headers=headers)
    revoked_at = first.json()["revoked_at"]
    second = client.post(path, headers=headers)
    attempt = client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]}, headers={"Authorization": f"Bearer {credentials['all'].api_key}"})
    missing = client.post("/admin/api-keys/99999/revoke", headers=headers)
    assert first.status_code == second.status_code == 200
    assert second.json()["revoked_at"] == revoked_at
    assert attempt.status_code == 401
    assert missing.status_code == 404
    historical = client.get("/admin/usage?gateway_api_key_id={}".format(credentials["all"].id), headers=headers)
    assert historical.status_code == 200 and historical.json()["total"] == 1


def _admin(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr("app.api.auth.get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))
    return {"X-Admin-API-Key": "admin-secret"}


def test_admin_utc_serialization_is_stable_for_key_and_usage(provider_registry, monkeypatch):
    client, _adapters, credentials = provider_registry
    headers = _admin(monkeypatch)
    response = client.post(f"/admin/api-keys/{credentials['all'].id}/revoke", headers=headers)
    repeated = client.post(f"/admin/api-keys/{credentials['all'].id}/revoke", headers=headers)
    assert response.json()["revoked_at"].endswith("+00:00")
    assert repeated.json()["revoked_at"] == response.json()["revoked_at"]

    client.headers["Authorization"] = f"Bearer {credentials['limited'].api_key}"
    client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    listed = client.get("/admin/usage?limit=1", headers=headers)
    created = client.get("/admin/api-keys?limit=2", headers=headers)
    assert listed.json()["items"][0]["created_at"].endswith("+00:00")
    assert all(item["created_at"].endswith("+00:00") for item in created.json()["items"])


def test_admin_authentication_and_empty_usage_summary(provider_registry, monkeypatch):
    client, _adapters, credentials = provider_registry
    headers = _admin(monkeypatch)
    assert client.get("/admin/usage/summary").status_code == 401
    assert client.get("/admin/usage/summary", headers={"X-Admin-API-Key": "wrong"}).status_code == 401
    assert client.get("/admin/usage/summary", headers={"X-Admin-API-Key": credentials["all"].api_key}).status_code == 401
    monkeypatch.setattr("app.api.auth.get_settings", lambda: __import__("types").SimpleNamespace(admin_api_key=None))
    assert client.get("/admin/usage/summary", headers={"X-Admin-API-Key": "admin-secret"}).status_code == 401
    monkeypatch.setattr("app.api.auth.get_settings", lambda: __import__("types").SimpleNamespace(admin_api_key="admin-secret"))
    empty = client.get("/admin/usage/summary", headers=headers).json()
    assert empty["total_requests"] == empty["successful_requests"] == empty["failed_requests"] == 0
    assert empty["prompt_tokens"] == empty["completion_tokens"] == empty["total_tokens"] == 0


def test_usage_summary_filters_and_pagination(provider_registry, monkeypatch):
    client, _adapters, credentials = provider_registry
    headers = _admin(monkeypatch)
    client.post("/v1/chat/completions", json={"model": "fast", "messages": [{"role": "user", "content": "Hi"}]})
    first = client.get("/admin/usage/summary?gateway_api_key_id={}&requested_alias=fast&provider=groq&model=openai%2Fgpt-oss-120b&outcome=success&status_code=200".format(credentials["all"].id), headers=headers)
    assert first.status_code == 200
    assert first.json()["total_requests"] == first.json()["successful_requests"] == 1
    assert first.json()["prompt_tokens"] == 3 and first.json()["usage_unavailable_requests"] == 0
    page = client.get("/admin/usage?limit=1&offset=0&requested_alias=fast", headers=headers)
    assert page.status_code == 200 and page.json()["total"] == 1 and len(page.json()["items"]) == 1
    assert client.get("/admin/usage?offset=-1", headers=headers).status_code == 422
    assert client.get("/admin/usage?limit=201", headers=headers).status_code == 422
    assert client.get("/admin/usage/summary?start_time=2026-12-18T00:00:00Z&end_time=2026-12-17T00:00:00Z", headers=headers).status_code == 422


def _seed_admin_usage(client, all_key_id, limited_key_id):
    from datetime import datetime

    async def seed():
        async with client._rate_test_session_factory() as session:
            session.add_all([
                RequestUsageLog(request_id="seed-success", gateway_api_key_id=all_key_id, requested_alias="fast", primary_provider="groq", primary_model="model-a", selected_provider="nvidia", selected_model="model-b", status_code=200, outcome="success", latency_ms=10, prompt_tokens=4, completion_tokens=5, total_tokens=9, fallback_attempted=True, fallback_used=True, error_category=None, created_at=datetime(2026, 12, 17, 12, 0, 0)),
                RequestUsageLog(request_id="seed-failure", gateway_api_key_id=limited_key_id, requested_alias="reasoning", primary_provider="gemini", primary_model="model-c", selected_provider="gemini", selected_model="model-c", status_code=502, outcome="upstream_error", latency_ms=20, prompt_tokens=None, completion_tokens=None, total_tokens=None, fallback_attempted=True, fallback_used=False, error_category="provider_error", created_at=datetime(2026, 12, 17, 13, 0, 0)),
                RequestUsageLog(request_id="seed-limited", gateway_api_key_id=limited_key_id, requested_alias="fast", primary_provider="groq", primary_model="model-a", selected_provider=None, selected_model=None, status_code=429, outcome="rate_limited", latency_ms=1, prompt_tokens=None, completion_tokens=None, total_tokens=None, fallback_attempted=False, fallback_used=False, error_category="rate_limit", created_at=datetime(2026, 12, 17, 13, 0, 0)),
            ])
            await session.commit()

    client.portal.call(seed)


def test_seeded_usage_aggregates_filters_dates_and_stable_pages(provider_registry, monkeypatch):
    client, _adapters, credentials = provider_registry
    headers = _admin(monkeypatch)
    _seed_admin_usage(client, credentials["all"].id, credentials["limited"].id)
    summary = client.get("/admin/usage/summary", headers=headers).json()
    assert (summary["total_requests"], summary["successful_requests"], summary["failed_requests"], summary["rate_limited_requests"]) == (3, 1, 1, 1)
    assert (summary["prompt_tokens"], summary["completion_tokens"], summary["total_tokens"]) == (4, 5, 9)
    assert summary["usage_unavailable_requests"] == 2
    assert (summary["fallback_attempts"], summary["fallback_successes"]) == (2, 1)

    filters = [
        "gateway_api_key_id={}".format(credentials["all"].id), "requested_alias=reasoning", "provider=nvidia",
        "model=model-b", "outcome=rate_limited", "status_code=502",
    ]
    for query in filters:
        response = client.get(f"/admin/usage?{query}", headers=headers)
        assert response.status_code == 200 and response.json()["total"] == 1, query
    start_only = client.get("/admin/usage?start_time=2026-12-17T13:00:00Z", headers=headers).json()
    end_only = client.get("/admin/usage?end_time=2026-12-17T12:00:00Z", headers=headers).json()
    assert start_only["total"] == 2 and end_only["total"] == 1
    naive = client.get("/admin/usage?start_time=2026-12-17T13:00:00&end_time=2026-12-17T13:00:00", headers=headers).json()
    aware = client.get("/admin/usage?start_time=2026-12-17T13:00:00Z&end_time=2026-12-17T13:00:00%2B00:00", headers=headers).json()
    assert [item["request_id"] for item in naive["items"]] == [item["request_id"] for item in aware["items"]]
    boundary = client.get("/admin/usage?start_time=2026-12-17T13:00:00Z&end_time=2026-12-17T13:00:00Z", headers=headers).json()
    assert boundary["total"] == 2
    page = client.get("/admin/usage?limit=1", headers=headers).json()
    assert page["total"] == 3 and page["items"][0]["request_id"] == "seed-limited"
    second = client.get("/admin/usage?limit=1&offset=1", headers=headers).json()
    assert second["items"][0]["request_id"] == "seed-failure"


def test_api_key_pagination_is_bounded_and_stable(provider_registry, monkeypatch):
    client, _adapters, _credentials = provider_registry
    headers = _admin(monkeypatch)
    first = client.get("/admin/api-keys?limit=1", headers=headers).json()
    second = client.get("/admin/api-keys?limit=1&offset=1", headers=headers).json()
    assert first["total"] == 2 and len(first["items"]) == len(second["items"]) == 1
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert client.get("/admin/api-keys?limit=201", headers=headers).status_code == 422

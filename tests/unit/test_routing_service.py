import asyncio

import pytest
from pydantic import ValidationError

from app.core.yaml_config import ModelRoute, RouteTarget
from app.providers.base import (
    CompletionResult,
    ProviderAuthenticationError,
    ProviderConnectionError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.schemas.completion import ChatCompletionRequest
from app.services import completions


class FakeAdapter:
    def __init__(self, result=None, error=None):
        self.result = result or CompletionResult("id", "upstream", "answer", "stop", 2, 1, 3)
        self.error = error
        self.calls = []

    async def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls.append((messages, temperature, max_tokens))
        if self.error:
            raise self.error
        return self.result


class FakeRegistry:
    def __init__(self, adapters):
        self.adapters = adapters

    def get_adapter(self, provider, model):
        return self.adapters[(provider, model)]


def request(alias="fast"):
    return ChatCompletionRequest.model_validate({
        "model": alias,
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0.4,
        "max_tokens": 40,
    })


def test_yaml_routes_all_public_aliases_without_provider_hardcoding():
    routes = completions.load_routing_config().models
    assert set(routes) == {"fast", "balanced", "reasoning"}
    assert routes["fast"].primary.model == "openai/gpt-oss-120b"
    assert routes["balanced"].primary.model == "gemini-3.8-flash"
    assert routes["reasoning"].primary.model == "qwen/qwen4-35b-a3b"


def test_unknown_alias_is_rejected():
    with pytest.raises(completions.UnknownModelAliasError):
        completions.resolve_route("missing")


@pytest.mark.asyncio
async def test_primary_execution_forwards_messages_and_parameters(monkeypatch):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(primary=RouteTarget(provider="groq", model="openai/gpt-oss-120b")))
    primary = FakeAdapter()
    result = await completions.execute_completion(request(), FakeRegistry({("groq", "openai/gpt-oss-120b"): primary}))
    assert result.content == "answer"
    assert primary.calls == [([{"role": "user", "content": "hello"}], 0.4, 40)]


@pytest.mark.parametrize(
    "error",
    [
        RateLimitError("limited"),
        ProviderUnavailableError("down", 503),
        ProviderTimeoutError("timed out"),
        ProviderConnectionError("offline"),
    ],
)
@pytest.mark.asyncio
async def test_eligible_primary_failure_uses_fallback_once(monkeypatch, error):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(
        primary=RouteTarget(provider="gemini", model="gemini-3.8-flash"),
        fallback=RouteTarget(provider="nvidia", model="qwen/qwen4-35b-a3b"),
    ))
    primary, fallback = FakeAdapter(error=error), FakeAdapter()
    registry = FakeRegistry({("gemini", "gemini-3.8-flash"): primary, ("nvidia", "qwen/qwen4-35b-a3b"): fallback})
    result = await completions.execute_completion(request("balanced"), registry)
    assert result.content == "answer"
    assert len(primary.calls) == len(fallback.calls) == 1


@pytest.mark.parametrize(
    "error",
    [ProviderRequestError("invalid", 400), ProviderAuthenticationError("unauthorized", 401), ValueError("bug")],
)
@pytest.mark.asyncio
async def test_noneligible_primary_failure_does_not_fallback(monkeypatch, error):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(
        primary=RouteTarget(provider="groq", model="openai/gpt-oss-120b"),
        fallback=RouteTarget(provider="nvidia", model="qwen/qwen4-35b-a3b"),
    ))
    primary, fallback = FakeAdapter(error=error), FakeAdapter()
    with pytest.raises(type(error)):
        await completions.execute_completion(request(), FakeRegistry({("groq", "openai/gpt-oss-120b"): primary, ("nvidia", "qwen/qwen4-35b-a3b"): fallback}))
    assert len(primary.calls) == 1 and fallback.calls == []


@pytest.mark.asyncio
async def test_pydantic_validation_error_does_not_trigger_fallback(monkeypatch):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(
        primary=RouteTarget(provider="gemini", model="gemini-3.8-flash"),
        fallback=RouteTarget(provider="nvidia", model="qwen/qwen4-35b-a3b"),
    ))
    with pytest.raises(ValidationError) as exc:
        ChatCompletionRequest.model_validate({
            "model": "balanced",
            "messages": [{"role": "user", "content": "hello"}],
            "unsupported": True,
        })

    primary, fallback = FakeAdapter(error=exc.value), FakeAdapter()
    registry = FakeRegistry({
        ("gemini", "gemini-3.8-flash"): primary,
        ("nvidia", "qwen/qwen4-35b-a3b"): fallback,
    })
    with pytest.raises(ValidationError):
        await completions.execute_completion(request("balanced"), registry)

    assert len(primary.calls) == 1 and fallback.calls == []


@pytest.mark.asyncio
async def test_primary_only_route_does_not_fallback(monkeypatch):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(primary=RouteTarget(provider="groq", model="openai/gpt-oss-120b")))
    primary = FakeAdapter(error=ProviderUnavailableError("down", 503))
    with pytest.raises(ProviderUnavailableError):
        await completions.execute_completion(request(), FakeRegistry({("groq", "openai/gpt-oss-120b"): primary}))
    assert len(primary.calls) == 1


@pytest.mark.asyncio
async def test_fallback_failure_is_returned_without_a_third_attempt(monkeypatch):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(
        primary=RouteTarget(provider="gemini", model="gemini-3.8-flash"),
        fallback=RouteTarget(provider="nvidia", model="qwen/qwen4-35b-a3b"),
    ))
    primary = FakeAdapter(error=ProviderUnavailableError("down", 503))
    fallback = FakeAdapter(error=RateLimitError("busy"))
    with pytest.raises(RateLimitError):
        await completions.execute_completion(request("balanced"), FakeRegistry({("gemini", "gemini-3.8-flash"): primary, ("nvidia", "qwen/qwen4-35b-a3b"): fallback}))
    assert len(primary.calls) + len(fallback.calls) == 2


@pytest.mark.asyncio
async def test_overall_deadline_covers_primary_and_fallback(monkeypatch):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(
        primary=RouteTarget(provider="gemini", model="gemini-3.8-flash"),
        fallback=RouteTarget(provider="nvidia", model="qwen/qwen4-35b-a3b"),
    ))
    monkeypatch.setattr(completions, "get_settings", lambda: type("Settings", (), {"completion_deadline_seconds": 0.02})())

    primary = FakeAdapter(error=ProviderUnavailableError("temporarily unavailable", 503))

    class HangingFallback(FakeAdapter):
        async def complete(self, messages, *, temperature=None, max_tokens=None):
            self.calls.append((messages, temperature, max_tokens))
            await asyncio.Event().wait()

    fallback = HangingFallback()
    original_timeout = asyncio.timeout
    deadline_scopes = []

    def recording_timeout(seconds):
        deadline_scopes.append(seconds)
        return original_timeout(seconds)

    monkeypatch.setattr(asyncio, "timeout", recording_timeout)
    with pytest.raises(ProviderTimeoutError, match="Completion request deadline exceeded"):
        await completions.execute_completion(
            request("balanced"),
            FakeRegistry({
                ("gemini", "gemini-3.8-flash"): primary,
                ("nvidia", "qwen/qwen4-35b-a3b"): fallback,
            }),
        )

    assert deadline_scopes == [0.02]
    assert len(primary.calls) == len(fallback.calls) == 1


@pytest.mark.asyncio
async def test_empty_result_is_not_success_and_does_not_trigger_fallback(monkeypatch):
    monkeypatch.setattr(completions, "resolve_route", lambda _: ModelRoute(
        primary=RouteTarget(provider="groq", model="openai/gpt-oss-120b"),
        fallback=RouteTarget(provider="nvidia", model="qwen/qwen4-35b-a3b"),
    ))
    primary = FakeAdapter(result=CompletionResult("id", "m", "  ", "stop"))
    fallback = FakeAdapter()
    with pytest.raises(ProviderResponseError, match="no assistant content"):
        await completions.execute_completion(request(), FakeRegistry({("groq", "openai/gpt-oss-120b"): primary, ("nvidia", "qwen/qwen4-35b-a3b"): fallback}))
    assert len(primary.calls) == 1 and fallback.calls == []

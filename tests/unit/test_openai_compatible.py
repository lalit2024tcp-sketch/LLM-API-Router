import httpx
import pytest
import json

from app.providers.base import ProviderAuthenticationError, ProviderConnectionConfig, ProviderConnectionError, ProviderRequestError, ProviderResponseError, ProviderTimeoutError, ProviderUnavailableError, RateLimitError
from app.providers.openai_compatible import OpenAICompatibleAdapter


def config() -> ProviderConnectionConfig:
    return ProviderConnectionConfig("https://llm.example/v1/", "secret", "actual-model", 4)


def body(**kw):
    return {"id": "id-1", "model": "actual-model", "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}], **kw}


@pytest.mark.asyncio
async def test_request_payload_auth_normalization_and_reuse():
    calls = []
    async def handler(request):
        calls.append(request)
        return httpx.Response(200, json=body(usage={"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}))
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = OpenAICompatibleAdapter(config(), client=client)
    result = await adapter.complete([{"role": "user", "content": "hello"}], temperature=0.7, max_tokens=100)
    await adapter.complete([{"role": "user", "content": "again"}])
    assert len(calls) == 2 and calls[0].url.path == "/v1/chat/completions"
    assert calls[0].headers["Authorization"] == "Bearer secret"
    assert json.loads(calls[0].content) == {"model": "actual-model", "messages": [{"role": "user", "content": "hello"}], "temperature": 0.7, "max_tokens": 100}
    assert result.content == "hello" and result.total_tokens == 3
    await adapter.aclose()
    assert not client.is_closed
    await client.aclose()


@pytest.mark.asyncio
async def test_optional_fields_omitted_and_usage_missing():
    async def handler(request):
        import json
        assert json.loads(request.content) == {"model": "actual-model", "messages": []}
        return httpx.Response(200, json=body())
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    async with OpenAICompatibleAdapter(config(), client=client) as adapter:
        result = await adapter.complete([])
        assert result.prompt_tokens is None
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("status, error", [(401, ProviderAuthenticationError), (403, ProviderAuthenticationError), (429, RateLimitError), (503, ProviderUnavailableError), (400, ProviderRequestError)])
async def test_http_errors(status, error):
    async with OpenAICompatibleAdapter(config(), client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(status)))) as adapter:
        with pytest.raises(error):
            await adapter.complete([])
        await adapter._client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("exception, error", [(httpx.ConnectError("no"), ProviderConnectionError), (httpx.TimeoutException("late"), ProviderTimeoutError)])
async def test_network_errors(exception, error):
    async def handler(_):
        raise exception
    async with OpenAICompatibleAdapter(config(), client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as adapter:
        with pytest.raises(error):
            await adapter.complete([])
        await adapter._client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exception, category",
    [
        (httpx.ConnectTimeout("late"), "connect timeout"),
        (httpx.ReadTimeout("late"), "read timeout"),
        (httpx.WriteTimeout("late"), "write timeout"),
        (httpx.PoolTimeout("late"), "pool timeout"),
        (httpx.TimeoutException("late"), "timeout"),
    ],
)
async def test_timeout_subtypes_are_preserved(exception, category):
    async def handler(_request):
        raise exception

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = OpenAICompatibleAdapter(config(), client=client)
    with pytest.raises(ProviderTimeoutError, match=f"Provider request timed out \\({category}\\)"):
        await adapter.complete([])
    await adapter.aclose()
    assert not client.is_closed
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [httpx.Response(200, text="no json"), httpx.Response(200, json={}), httpx.Response(200, json=body(choices=[]))])
async def test_malformed_responses(response):
    async with OpenAICompatibleAdapter(config(), client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response))) as adapter:
        with pytest.raises(ProviderResponseError):
            await adapter.complete([])
        await adapter._client.aclose()


@pytest.mark.asyncio
async def test_empty_content_reports_safe_metadata_and_usage():
    body_with_empty = {
        "id": "id", "model": "minimaxai/minimax-m3.1-flash",
        "choices": [{"message": {"role": "assistant", "content": None, "reasoning_content": "secret reasoning"}, "finish_reason": "length"}],
        "usage": {"prompt_tokens": 20, "completion_tokens": 24, "total_tokens": 44, "completion_tokens_details": {"reasoning_tokens": 22}},
    }
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body_with_empty)))
    adapter = OpenAICompatibleAdapter(config(), client=client)
    with pytest.raises(ProviderResponseError) as exc:
        await adapter.complete([])
    diagnostic = str(exc.value)
    assert "content_is_null=True" in diagnostic
    assert "content_type=NoneType" in diagnostic
    assert "finish_reason='length'" in diagnostic
    assert "completion_tokens=24" in diagnostic
    assert "reasoning_tokens=22" in diagnostic
    assert "secret reasoning" not in diagnostic
    await client.aclose()


@pytest.mark.asyncio
async def test_owned_client_is_reused_and_closed():
    adapter = OpenAICompatibleAdapter(config())
    client = adapter._client
    assert not client.is_closed
    await adapter.aclose()
    assert client.is_closed


@pytest.mark.asyncio
async def test_injected_client_request_uses_provider_timeout():
    observed = []

    async def handler(request):
        observed.append(request.extensions["timeout"])
        return httpx.Response(200, json=body())

    client = httpx.AsyncClient(
        timeout=httpx.Timeout(17),
        transport=httpx.MockTransport(handler),
    )
    adapter = OpenAICompatibleAdapter(config(), client=client)
    await adapter.complete([])

    assert observed == [{"connect": 4.0, "read": 4.0, "write": 4.0, "pool": 4.0}]
    await adapter.aclose()
    assert not client.is_closed
    await client.aclose()

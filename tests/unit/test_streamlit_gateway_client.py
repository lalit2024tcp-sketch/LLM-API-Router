import httpx
import pytest

from streamlit_app.gateway_client import send_chat_completion


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.is_error = status_code >= 400

    def json(self):
        return self.payload


def completion_payload(**overrides):
    payload = {
        "choices": [
            {"message": {"role": "assistant", "content": "Hello"}}
        ],
        "provider": "gemini",
        "provider_model_id": "gemini-3.8-flash",
        "latency_ms": 321,
        "usage": {
            "prompt_tokens": 5,
            "completion_tokens": 2,
            "total_tokens": 7,
        },
        "fallback_attempted": False,
        "fallback_succeeded": False,
        "primary_provider": "gemini",
        "primary_model_id": "gemini-3.8-flash",
    }
    payload.update(overrides)
    return payload


def test_chat_client_preserves_response_metadata(monkeypatch):
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *args, **kwargs: FakeResponse(completion_payload()),
    )

    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "balanced",
        [{"role": "user", "content": "Hi"}],
    )

    assert error is None
    assert result is not None
    assert result.content == "Hello"
    assert result.provider == "gemini"
    assert result.provider_model_id == "gemini-3.8-flash"
    assert result.latency_ms == 321
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (5, 2, 7)
    assert result.fallback is not None
    assert result.fallback.attempted is False
    assert result.fallback.succeeded is False
    assert result.fallback.primary_provider == "gemini"


def test_chat_client_sends_gateway_url_auth_alias_and_full_message_history(monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse(completion_payload())

    monkeypatch.setattr("streamlit_app.gateway_client.httpx.post", fake_post)
    messages = [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "Follow up"},
    ]

    result, error = send_chat_completion(
        "http://127.0.0.1:8000/",
        "gateway-key",
        "balanced",
        messages,
    )

    assert error is None
    assert result is not None and result.content == "Hello"
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "http://127.0.0.1:8000/v1/chat/completions"
    assert kwargs["headers"] == {"Authorization": "Bearer gateway-key"}
    assert kwargs["json"] == {
        "model": "balanced",
        "messages": messages,
        "stream": False,
    }


def test_chat_client_parses_successful_fallback_metadata(monkeypatch):
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *args, **kwargs: FakeResponse(
            completion_payload(
                provider="nvidia",
                provider_model_id="qwen/qwen4-35b-a3b",
                fallback_attempted=True,
                fallback_succeeded=True,
                primary_provider="gemini",
                primary_model_id="gemini-3.8-flash",
            )
        ),
    )

    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "balanced",
        [{"role": "user", "content": "Hi"}],
    )

    assert error is None
    assert result is not None
    assert result.provider == "nvidia"
    assert result.provider_model_id == "qwen/qwen4-35b-a3b"
    assert result.fallback is not None
    assert result.fallback.attempted is True
    assert result.fallback.succeeded is True
    assert result.fallback.primary_provider == "gemini"
    assert result.fallback.primary_model_id == "gemini-3.8-flash"


def test_chat_client_accepts_missing_metadata_and_nullable_usage(monkeypatch):
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *args, **kwargs: FakeResponse(
            completion_payload(
                usage=None,
                provider=None,
                provider_model_id=None,
                latency_ms=None,
                fallback_attempted=None,
                fallback_succeeded=None,
                primary_provider=None,
                primary_model_id=None,
            )
        ),
    )

    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "fast",
        [{"role": "user", "content": "Hi"}],
    )

    assert error is None
    assert result is not None
    assert result.content == "Hello"
    assert result.provider is None
    assert result.provider_model_id is None
    assert result.latency_ms is None
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (None, None, None)
    assert result.fallback is None


def test_chat_client_parses_confirmed_fallback_failure_without_raw_details(monkeypatch):
    response_payload = {
        "error": {
            "message": "Upstream provider request failed",
            "metadata": {
                "fallback_attempted": True,
                "fallback_succeeded": False,
                "primary_provider": "gemini",
                "primary_model_id": "gemini-3.8-flash",
                "failure_category": "provider_unavailable",
                "provider_error": "private secret detail",
            },
        }
    }
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *args, **kwargs: FakeResponse(response_payload, status_code=502),
    )

    messages = [{"role": "user", "content": "Hi"}]
    original_messages = list(messages)
    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "balanced",
        messages,
    )

    assert result is None
    assert error is not None
    assert error.message == "The gateway could not complete the request right now. Please try again later."
    assert error.fallback is not None
    assert error.fallback.attempted is True
    assert error.fallback.succeeded is False
    assert error.fallback.primary_provider == "gemini"
    assert error.fallback.primary_model_id == "gemini-3.8-flash"
    assert error.fallback.failure_category == "provider_unavailable"
    assert "private secret detail" not in error.message
    assert messages == original_messages


@pytest.mark.parametrize(
    "status_code, expected_message",
    [
        (401, "The gateway rejected the API key. Check the key in the sidebar."),
        (403, "This API key is not permitted to use the selected model."),
        (429, "The gateway rate limit was reached. Please wait and try again."),
        (500, "The gateway encountered an internal error. Please try again later."),
        (502, "The gateway could not complete the request right now. Please try again later."),
        (503, "The gateway could not complete the request right now. Please try again later."),
        (504, "The gateway could not complete the request right now. Please try again later."),
    ],
)
def test_chat_client_keeps_friendly_http_status_errors(monkeypatch, status_code, expected_message):
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *args, **kwargs: FakeResponse(
            {"error": {"message": "raw provider details"}}, status_code=status_code
        ),
    )

    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "fast",
        [{"role": "user", "content": "Hi"}],
    )

    assert result is None
    assert error is not None
    assert error.message == expected_message
    assert "raw provider details" not in error.message
    assert error.fallback is None


@pytest.mark.parametrize(
    "exception, expected_message",
    [
        (httpx.ReadTimeout("private timeout detail"), "The request timed out while waiting for the gateway. Please try again."),
        (httpx.ConnectError("private connection detail"), "Could not connect to the gateway. Check that it is running and try again."),
    ],
)
def test_chat_client_sanitizes_transport_failures(monkeypatch, exception, expected_message):
    def fail_post(*_args, **_kwargs):
        raise exception

    monkeypatch.setattr("streamlit_app.gateway_client.httpx.post", fail_post)
    messages = [{"role": "user", "content": "Hi"}]
    original_messages = list(messages)

    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "fast",
        messages,
    )

    assert result is None
    assert error is not None and error.message == expected_message
    assert "private" not in error.message
    assert messages == original_messages


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {"role": "assistant", "content": None}}]},
    ],
    ids=["missing-choices", "empty-choices", "invalid-content"],
)
def test_chat_client_sanitizes_malformed_success_responses(monkeypatch, payload):
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *_args, **_kwargs: FakeResponse(payload),
    )

    result, error = send_chat_completion(
        "http://127.0.0.1:8000",
        "gateway-key",
        "fast",
        [{"role": "user", "content": "Hi"}],
    )

    assert result is None
    assert error is not None
    assert error.message == "The gateway returned an unexpected response. Please try again."

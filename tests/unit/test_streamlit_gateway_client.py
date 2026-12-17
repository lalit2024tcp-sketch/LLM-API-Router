from streamlit_app.gateway_client import send_chat_completion


class FakeResponse:
    status_code = 200
    is_error = False

    def __init__(self, payload):
        self.payload = payload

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


def test_chat_client_accepts_missing_metadata_and_nullable_usage(monkeypatch):
    monkeypatch.setattr(
        "streamlit_app.gateway_client.httpx.post",
        lambda *args, **kwargs: FakeResponse(
            completion_payload(usage=None, provider=None, provider_model_id=None, latency_ms=None)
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

import pytest
from pydantic import ValidationError

from app.schemas.completion import ChatCompletionRequest, ChatCompletionResponse


def valid_request(**overrides):
    data = {"model": "alias", "messages": [{"role": "user", "content": "Hi"}]}
    data.update(overrides)
    return data


def test_valid_request_schema() -> None:
    assert ChatCompletionRequest.model_validate(valid_request()).stream is False


@pytest.mark.parametrize("data", [{}, {"model": "alias"}, {"messages": []}])
def test_required_fields_and_messages(data) -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(data)


def test_empty_messages_and_unsupported_role_rejected() -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(valid_request(messages=[]))
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(valid_request(messages=[{"role": "tool", "content": "x"}]))


@pytest.mark.parametrize("overrides", [{"temperature": -0.1}, {"temperature": 2.1}, {"max_tokens": 0}, {"max_tokens": -1}, {"stream": True}])
def test_invalid_parameters_rejected(overrides) -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(valid_request(**overrides))


def test_response_schema_accepts_unavailable_usage() -> None:
    response = ChatCompletionResponse.model_validate(
        {
            "id": "x",
            "object": "chat.completion",
            "created": 1,
            "model": "alias",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Hi"},
                    "finish_reason": "stop",
                }
            ],
            "usage": None,
        }
    )
    assert response.usage is None
    assert response.provider is None
    assert response.provider_model_id is None
    assert response.latency_ms is None
    assert response.fallback_attempted is None
    assert response.fallback_succeeded is None
    assert response.primary_provider is None
    assert response.primary_model_id is None


def test_response_schema_accepts_provider_metadata_and_nullable_token_counts() -> None:
    response = ChatCompletionResponse.model_validate(
        {
            "id": "x",
            "object": "chat.completion",
            "created": 1,
            "model": "balanced",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Hi"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 7,
                "completion_tokens": None,
                "total_tokens": None,
            },
            "provider": "gemini",
            "provider_model_id": "gemini-3.8-flash",
            "latency_ms": 1234,
            "fallback_attempted": True,
            "fallback_succeeded": True,
            "primary_provider": "gemini",
            "primary_model_id": "gemini-3.8-flash",
        }
    )

    assert response.model == "balanced"
    assert response.provider == "gemini"
    assert response.provider_model_id == "gemini-3.8-flash"
    assert response.latency_ms == 1234
    assert response.fallback_attempted is True
    assert response.fallback_succeeded is True
    assert response.primary_provider == "gemini"
    assert response.primary_model_id == "gemini-3.8-flash"
    assert response.usage is not None
    assert response.usage.prompt_tokens == 7
    assert response.usage.completion_tokens is None
    assert response.usage.total_tokens is None

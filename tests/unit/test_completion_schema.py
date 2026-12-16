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
    response = ChatCompletionResponse.model_validate({"id":"x","object":"chat.completion","created":1,"model":"alias","choices":[{"index":0,"message":{"role":"assistant","content":"Hi"},"finish_reason":"stop"}],"usage":None})
    assert response.usage is None

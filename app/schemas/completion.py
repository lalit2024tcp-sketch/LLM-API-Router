"""OpenAI-compatible chat completion schemas supported by ModelSwitch."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, gt=0)
    stream: bool = False

    @model_validator(mode="after")
    def streaming_not_supported(self) -> "ChatCompletionRequest":
        if self.stream:
            raise ValueError("stream=true is not supported")
        return self


class ChatCompletionChoiceMessage(BaseModel):
    role: Literal["assistant"]
    content: str


class ChatCompletionChoice(BaseModel):
    index: int
    message: ChatCompletionChoiceMessage
    finish_reason: str | None


class CompletionUsage(BaseModel):
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None


class ChatCompletionResponse(BaseModel):
    id: str
    object: Literal["chat.completion"]
    created: int
    model: str
    choices: list[ChatCompletionChoice]
    usage: CompletionUsage | None
    provider: str | None = None
    provider_model_id: str | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    fallback_attempted: bool | None = None
    fallback_succeeded: bool | None = None
    primary_provider: str | None = None
    primary_model_id: str | None = None

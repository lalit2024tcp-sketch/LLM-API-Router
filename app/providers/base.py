"""Provider-independent completion contracts and classified errors."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ProviderConnectionConfig:
    base_url: str
    api_key: str
    model_id: str
    timeout: float = 30.0


@dataclass(frozen=True)
class CompletionResult:
    completion_id: str
    model: str
    content: str
    finish_reason: str | None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class ProviderError(Exception):
    """Base for errors safe to classify without exposing credentials."""


class RateLimitError(ProviderError):
    def __init__(self, message: str, status_code: int = 429) -> None:
        super().__init__(message)
        self.status_code = status_code


class ProviderUnavailableError(ProviderError):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ProviderConnectionError(ProviderError):
    pass


class ProviderTimeoutError(ProviderError):
    pass


class ProviderRequestError(ProviderError):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ProviderResponseError(ProviderError):
    pass


class CompletionProvider(Protocol):
    async def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> CompletionResult: ...

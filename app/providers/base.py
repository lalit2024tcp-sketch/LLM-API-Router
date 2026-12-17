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


class ProviderConfigurationError(ProviderError):
    """Local provider setup is incomplete or invalid."""


class RateLimitError(ProviderError):
    def __init__(self, message: str, status_code: int = 429) -> None:
        super().__init__(message)
        self.status_code = status_code


class ProviderUnavailableError(ProviderError):
    def __init__(self, message: str, status_code: int, *, upstream_exception_type: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.upstream_exception_type = upstream_exception_type


class ProviderConnectionError(ProviderError):
    def __init__(self, message: str, *, upstream_exception_type: str | None = None) -> None:
        super().__init__(message)
        self.upstream_exception_type = upstream_exception_type


class ProviderTimeoutError(ProviderError):
    def __init__(self, message: str, *, upstream_exception_type: str | None = None) -> None:
        super().__init__(message)
        self.upstream_exception_type = upstream_exception_type


class ProviderRequestError(ProviderError):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ProviderAuthenticationError(ProviderRequestError):
    """Provider rejected the configured credential."""


class ProviderResponseError(ProviderError):
    pass


class ProviderSDKError(ProviderError):
    """Sanitized SDK failure without an HTTP status classification."""

    def __init__(self, message: str, *, upstream_exception_type: str) -> None:
        super().__init__(message)
        self.upstream_exception_type = upstream_exception_type


class CompletionProvider(Protocol):
    async def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> CompletionResult: ...


def map_sdk_error(exc: Exception) -> ProviderError:
    """Map SDK failures without forwarding potentially sensitive provider messages."""
    status_code = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if not isinstance(status_code, int):
        candidate_code = getattr(exc, "code", None)
        status_code = candidate_code if isinstance(candidate_code, int) else None
    name = type(exc).__name__.lower()
    if status_code in (401, 403) or "authentication" in name:
        return ProviderAuthenticationError("Provider authentication failed", int(status_code or 401))
    if status_code == 429 or "ratelimit" in name or "resourceexhausted" in name:
        return RateLimitError("Provider rate limit exceeded", 429)
    if isinstance(status_code, int) and status_code >= 500:
        return ProviderUnavailableError(
            f"Provider unavailable (HTTP {status_code}; SDK {type(exc).__name__})",
            status_code,
            upstream_exception_type=type(exc).__name__,
        )
    if "timeout" in name:
        return ProviderTimeoutError(
            f"Provider request timed out (SDK {type(exc).__name__})",
            upstream_exception_type=type(exc).__name__,
        )
    if any(word in name for word in ("connection", "transport", "network")):
        return ProviderConnectionError(
            f"Provider connection failed (SDK {type(exc).__name__})",
            upstream_exception_type=type(exc).__name__,
        )
    if isinstance(status_code, int):
        error = ProviderRequestError(
            f"Provider rejected request (HTTP {status_code}; SDK {type(exc).__name__})",
            status_code,
        )
        error.upstream_exception_type = type(exc).__name__
        return error
    return ProviderSDKError(
        f"Provider SDK error ({type(exc).__name__})",
        upstream_exception_type=type(exc).__name__,
    )

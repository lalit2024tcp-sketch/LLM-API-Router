"""Configured model-alias resolution and single-fallback completion execution."""

import asyncio
from collections.abc import Callable

from app.core.config import get_settings
from app.core.yaml_config import ModelRoute, load_routing_config
from app.providers.base import (
    CompletionProvider,
    CompletionResult,
    ProviderConnectionError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.providers.factory import ProviderRegistry
from app.schemas.completion import ChatCompletionRequest


class UnknownModelAliasError(ValueError):
    """Requested public alias is absent from routing configuration."""


FALLBACK_ELIGIBLE = (
    RateLimitError,
    ProviderUnavailableError,
    ProviderTimeoutError,
    ProviderConnectionError,
)


def resolve_route(alias: str) -> ModelRoute:
    route = load_routing_config().models.get(alias)
    if route is None:
        raise UnknownModelAliasError(alias)
    return route


async def _invoke(adapter: CompletionProvider, request: ChatCompletionRequest) -> CompletionResult:
    result = await adapter.complete(
        [message.model_dump() for message in request.messages],
        temperature=request.temperature,
        max_tokens=request.max_tokens,
    )
    if not isinstance(result.content, str) or not result.content.strip():
        raise ProviderResponseError("Provider returned no assistant content")
    return result


async def execute_completion(
    request: ChatCompletionRequest,
    registry: ProviderRegistry,
    on_attempt: Callable[[str, str, bool], None] | None = None,
) -> CompletionResult:
    """Run primary, then at most one configured fallback for eligible failures."""
    route = resolve_route(request.model)
    primary = registry.get_adapter(route.primary.provider, route.primary.model)
    if on_attempt:
        on_attempt(route.primary.provider, route.primary.model, False)
    try:
        async with asyncio.timeout(get_settings().completion_deadline_seconds):
            try:
                return await _invoke(primary, request)
            except FALLBACK_ELIGIBLE:
                if route.fallback is None:
                    raise
                fallback = registry.get_adapter(route.fallback.provider, route.fallback.model)
                if on_attempt:
                    on_attempt(route.fallback.provider, route.fallback.model, True)
                return await _invoke(fallback, request)
    except TimeoutError as exc:
        raise ProviderTimeoutError("Completion request deadline exceeded") from exc

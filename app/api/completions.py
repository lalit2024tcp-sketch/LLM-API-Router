"""OpenAI-compatible chat completion API backed by configured model routes."""

import logging
import time
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.auth import require_gateway_api_key
from app.core.yaml_config import ModelRoute
from app.db.models import GatewayAPIKey
from app.providers.base import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderConnectionError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderSDKError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.schemas.completion import ChatCompletionRequest, ChatCompletionResponse
from app.schemas.completion import ChatCompletionChoice, ChatCompletionChoiceMessage, CompletionUsage
from app.services.api_keys import is_model_alias_permitted
from app.services.completions import UnknownModelAliasError, execute_completion, resolve_route
from app.services.rate_limits import consume_request
from app.services.usage_logs import persist_usage_log
from app.db.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/v1/chat", tags=["chat"])
logger = logging.getLogger(__name__)


def _error(
    status_code: int,
    message: str,
    error_type: str,
    code: str,
    *,
    metadata: dict[str, object] | None = None,
) -> JSONResponse:
    error: dict[str, object] = {"message": message, "type": error_type, "code": code}
    if metadata is not None:
        error["metadata"] = metadata
    return JSONResponse(
        status_code=status_code,
        content={"error": error},
    )


def _failure_metadata(
    route: ModelRoute | None,
    attempts: list[tuple[str, str, bool]],
    category: str,
) -> dict[str, object]:
    return {
        "fallback_attempted": any(attempt[2] for attempt in attempts),
        "fallback_succeeded": False,
        "primary_provider": route.primary.provider if route else None,
        "primary_model_id": route.primary.model if route else None,
        "failure_category": category,
    }


@router.post("/completions", response_model=ChatCompletionResponse)
async def create_chat_completion(
    request: ChatCompletionRequest,
    http_request: Request,
    gateway_key: GatewayAPIKey = Depends(require_gateway_api_key),
    session: AsyncSession = Depends(get_db),
) -> ChatCompletionResponse:
    """Execute the primary route and at most one eligible configured fallback."""
    started = time.monotonic()
    request_id = str(uuid.uuid4())
    route = None
    attempts: list[tuple[str, str, bool]] = []

    async def finish(response: JSONResponse, outcome: str, error_category: str | None = None, result=None):
        response.headers["X-Request-ID"] = request_id
        valid_count = lambda value: value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
        try:
            await persist_usage_log(
                session,
                request_id=request_id,
                gateway_api_key_id=gateway_key.id,
                requested_alias=request.model,
                primary_provider=route.primary.provider if route else None,
                primary_model=route.primary.model if route else None,
                selected_provider=attempts[-1][0] if attempts else None,
                selected_model=attempts[-1][1] if attempts else None,
                status_code=response.status_code,
                outcome=outcome,
                latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                prompt_tokens=valid_count(getattr(result, "prompt_tokens", None)),
                completion_tokens=valid_count(getattr(result, "completion_tokens", None)),
                total_tokens=valid_count(getattr(result, "total_tokens", None)),
                fallback_attempted=any(item[2] for item in attempts),
                fallback_used=bool(result is not None and attempts and attempts[-1][2]),
                error_category=error_category,
            )
        except Exception as exc:
            logger.error("Usage log persistence failed (%s)", type(exc).__name__)
        return response

    try:
        route = resolve_route(request.model)
    except UnknownModelAliasError:
        return await finish(_error(400, "Unknown model alias", "invalid_request_error", "model_not_found"), "client_error", "unknown_alias")
    if not is_model_alias_permitted(gateway_key, request.model):
        return await finish(_error(403, "API key is not permitted to use this model", "permission_error", "model_forbidden"), "client_error", "unauthorized_alias")

    try:
        limit, remaining, reset, allowed = await consume_request(session, gateway_key)
    except Exception as exc:
        logger.error("Rate limit database operation failed (%s)", type(exc).__name__)
        return await finish(_error(503, "Request capacity service unavailable", "server_error", "rate_limit_unavailable"), "gateway_error", "gateway_error")
    headers = {"X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": str(remaining), "X-RateLimit-Reset": str(reset)}
    if not allowed:
        headers["Retry-After"] = str(max(1, reset - int(time.time())))
        response = _error(429, "Rate limit exceeded", "rate_limit_error", "rate_limit_exceeded")
        response.headers.update(headers)
        return await finish(response, "rate_limited", "rate_limit")

    registry = getattr(http_request.app.state, "providers", None)
    if registry is None:
        logger.error("Provider registry unavailable for model alias %s", request.model)
        return await finish(_error(500, "Provider service is not initialized", "server_error", "provider_unavailable"), "gateway_error", "gateway_error")
    try:
        result = await execute_completion(request, registry, on_attempt=lambda provider, model, fallback: attempts.append((provider, model, fallback)))
    except UnknownModelAliasError:
        return await finish(_error(400, "Unknown model alias", "invalid_request_error", "model_not_found"), "client_error", "unknown_alias")
    except ProviderConfigurationError:
        logger.error("Provider configuration unavailable for model alias %s", request.model)
        return await finish(_error(500, "Provider configuration is unavailable", "server_error", "provider_configuration_error"), "gateway_error", "gateway_error")
    except RateLimitError:
        metadata = _failure_metadata(route, attempts, "rate_limit")
        return await finish(_error(429, "Provider rate limit exceeded", "rate_limit_error", "provider_rate_limited", metadata=metadata), "upstream_error", "rate_limit")
    except ProviderTimeoutError:
        metadata = _failure_metadata(route, attempts, "provider_timeout")
        return await finish(_error(504, "Provider request timed out", "server_error", "provider_timeout", metadata=metadata), "upstream_error", "provider_timeout")
    except (ProviderAuthenticationError, ProviderRequestError, ProviderUnavailableError, ProviderConnectionError, ProviderResponseError, ProviderSDKError) as exc:
        category = "provider_unavailable" if isinstance(exc, ProviderUnavailableError) else "provider_connection_error" if isinstance(exc, ProviderConnectionError) else "provider_error"
        metadata = _failure_metadata(route, attempts, category)
        return await finish(_error(502, "Upstream provider request failed", "server_error", "provider_error", metadata=metadata), "upstream_error", category)
    except Exception as exc:
        logger.error("Unexpected completion failure for alias %s (%s)", request.model, type(exc).__name__)
        metadata = _failure_metadata(route, attempts, "internal_error")
        return await finish(_error(500, "Internal completion error", "server_error", "internal_error", metadata=metadata), "gateway_error", "gateway_error")

    usage = None
    if any(value is not None for value in (result.prompt_tokens, result.completion_tokens, result.total_tokens)):
        usage = CompletionUsage(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
        )
    response = ChatCompletionResponse(
        id=result.completion_id,
        object="chat.completion",
        created=int(time.time()),
        model=request.model,
        choices=[
            ChatCompletionChoice(
                index=0,
                message=ChatCompletionChoiceMessage(role="assistant", content=result.content),
                finish_reason=result.finish_reason,
            )
        ],
        usage=usage,
        provider=attempts[-1][0] if attempts else None,
        provider_model_id=result.model,
        latency_ms=max(0, int((time.monotonic() - started) * 1000)),
        fallback_attempted=any(attempt[2] for attempt in attempts),
        fallback_succeeded=bool(attempts and attempts[-1][2]),
        primary_provider=route.primary.provider if route else None,
        primary_model_id=route.primary.model if route else None,
    )
    return await finish(JSONResponse(content=response.model_dump(mode="json"), headers=headers), "success", result=result)

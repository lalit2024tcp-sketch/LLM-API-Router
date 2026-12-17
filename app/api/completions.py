"""OpenAI-compatible chat completion API backed by configured model routes."""

import logging
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.auth import require_gateway_api_key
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
from app.db.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/v1/chat", tags=["chat"])
logger = logging.getLogger(__name__)


def _error(status_code: int, message: str, error_type: str, code: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": error_type, "code": code}},
    )


@router.post("/completions", response_model=ChatCompletionResponse)
async def create_chat_completion(
    request: ChatCompletionRequest,
    http_request: Request,
    gateway_key: GatewayAPIKey = Depends(require_gateway_api_key),
    session: AsyncSession = Depends(get_db),
) -> ChatCompletionResponse:
    """Execute the primary route and at most one eligible configured fallback."""
    try:
        resolve_route(request.model)
    except UnknownModelAliasError:
        return _error(400, "Unknown model alias", "invalid_request_error", "model_not_found")
    if not is_model_alias_permitted(gateway_key, request.model):
        return _error(403, "API key is not permitted to use this model", "permission_error", "model_forbidden")

    try:
        limit, remaining, reset, allowed = await consume_request(session, gateway_key)
    except Exception:
        logger.exception("Rate limit database operation failed")
        return _error(503, "Request capacity service unavailable", "server_error", "rate_limit_unavailable")
    headers = {"X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": str(remaining), "X-RateLimit-Reset": str(reset)}
    if not allowed:
        headers["Retry-After"] = str(max(1, reset - int(time.time())))
        response = _error(429, "Rate limit exceeded", "rate_limit_error", "rate_limit_exceeded")
        response.headers.update(headers)
        return response

    registry = getattr(http_request.app.state, "providers", None)
    if registry is None:
        logger.error("Provider registry unavailable for model alias %s", request.model)
        return _error(500, "Provider service is not initialized", "server_error", "provider_unavailable")
    try:
        result = await execute_completion(request, registry)
    except UnknownModelAliasError:
        return _error(400, "Unknown model alias", "invalid_request_error", "model_not_found")
    except ProviderConfigurationError:
        logger.error("Provider configuration unavailable for model alias %s", request.model)
        return _error(500, "Provider configuration is unavailable", "server_error", "provider_configuration_error")
    except RateLimitError:
        return _error(429, "Provider rate limit exceeded", "rate_limit_error", "provider_rate_limited")
    except ProviderTimeoutError:
        return _error(504, "Provider request timed out", "server_error", "provider_timeout")
    except (ProviderAuthenticationError, ProviderRequestError, ProviderUnavailableError, ProviderConnectionError, ProviderResponseError, ProviderSDKError):
        return _error(502, "Upstream provider request failed", "server_error", "provider_error")
    except Exception as exc:
        logger.error("Unexpected completion failure for alias %s (%s)", request.model, type(exc).__name__)
        return _error(500, "Internal completion error", "server_error", "internal_error")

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
    )
    return JSONResponse(content=response.model_dump(mode="json"), headers=headers)

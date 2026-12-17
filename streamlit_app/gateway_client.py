"""HTTP helpers for connecting the Streamlit UI to the ModelSwitch gateway."""

from dataclasses import dataclass
import ipaddress
import re
from urllib.parse import urlsplit

import httpx


HEALTH_RESPONSE = {"status": "healthy", "service": "ModelSwitch"}
HEALTH_TIMEOUT_SECONDS = 5.0
CHAT_COMPLETION_TIMEOUT_SECONDS = 160.0


@dataclass(frozen=True)
class GatewayFallbackMetadata:
    attempted: bool | None
    succeeded: bool | None
    primary_provider: str | None
    primary_model_id: str | None
    failure_category: str | None = None


@dataclass(frozen=True)
class GatewayChatResponse:
    content: str
    provider: str | None
    provider_model_id: str | None
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    fallback: GatewayFallbackMetadata | None


@dataclass(frozen=True)
class GatewayChatFailure:
    message: str
    fallback: GatewayFallbackMetadata | None = None


_SAFE_FAILURE_CATEGORIES = {
    "rate_limit",
    "provider_timeout",
    "provider_unavailable",
    "provider_connection_error",
    "provider_error",
    "internal_error",
}


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _optional_count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _fallback_metadata(value: object) -> GatewayFallbackMetadata | None:
    if not isinstance(value, dict):
        return None
    attempted = value.get("fallback_attempted")
    succeeded = value.get("fallback_succeeded")
    if not isinstance(attempted, bool):
        attempted = None
    if not isinstance(succeeded, bool):
        succeeded = None
    primary_provider = _optional_text(value.get("primary_provider"))
    primary_model_id = _optional_text(value.get("primary_model_id"))
    category = value.get("failure_category")
    if not isinstance(category, str) or category not in _SAFE_FAILURE_CATEGORIES:
        category = None
    if all(
        item is None
        for item in (attempted, succeeded, primary_provider, primary_model_id, category)
    ):
        return None
    return GatewayFallbackMetadata(
        attempted=attempted,
        succeeded=succeeded,
        primary_provider=primary_provider,
        primary_model_id=primary_model_id,
        failure_category=category,
    )


def _error_fallback_metadata(response: httpx.Response) -> GatewayFallbackMetadata | None:
    try:
        payload = response.json()
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    return _fallback_metadata(error.get("metadata"))


def normalize_gateway_base_url(value: str) -> str:
    candidate = value
    if not candidate:
        raise ValueError("Enter a gateway URL.")
    if any(character.isspace() or ord(character) < 32 for character in candidate):
        raise ValueError("The gateway URL cannot contain whitespace or control characters.")

    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ValueError("Enter a well-formed gateway URL, including a valid port if specified.") from None

    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("The gateway URL must use HTTP or HTTPS.")
    if not hostname:
        raise ValueError("The gateway URL must include a valid hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Do not include credentials in the gateway URL.")
    if parsed.query or parsed.fragment or "?" in candidate or "#" in candidate:
        raise ValueError("The gateway base URL cannot include a query string or fragment.")
    if port == 0:
        raise ValueError("The gateway URL port must be between 1 and 65535.")

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        try:
            ascii_hostname = hostname.encode("idna").decode("ascii")
        except UnicodeError:
            raise ValueError("The gateway URL must include a valid hostname.") from None
        if len(ascii_hostname) > 253 or any(
            not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in ascii_hostname.rstrip(".").split(".")
        ):
            raise ValueError("The gateway URL must include a valid hostname.")

    return candidate.rstrip("/")


def check_gateway_health(base_url: str) -> tuple[bool, str]:
    """Check the public health route without using or validating an API key."""
    try:
        normalized_url = normalize_gateway_base_url(base_url)
    except ValueError as exc:
        return False, str(exc)

    try:
        response = httpx.get(
            f"{normalized_url}/health",
            timeout=HEALTH_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
        response.raise_for_status()
    except httpx.TimeoutException:
        return False, "The gateway health check timed out. Check the URL and try again."
    except httpx.HTTPStatusError:
        return False, "The gateway health endpoint returned an unsuccessful HTTP status."
    except httpx.InvalidURL:
        return False, "The gateway URL is malformed. Check the URL and try again."
    except httpx.RequestError:
        return False, "Could not connect to the gateway. Check that the URL is correct and the gateway is running."

    try:
        payload = response.json()
    except (ValueError, UnicodeDecodeError):
        return False, "The gateway health endpoint returned malformed JSON."

    if payload != HEALTH_RESPONSE:
        return False, "The gateway responded, but its health response was not recognized as healthy."
    return True, "Gateway is reachable and healthy. The API key was not validated."


def send_chat_completion(
    base_url: str,
    api_key: str,
    model_alias: str,
    messages: list[dict[str, str]],
) -> tuple[GatewayChatResponse | None, GatewayChatFailure | None]:
    """Send a non-streaming conversation to the configured ModelSwitch gateway."""
    try:
        normalized_url = normalize_gateway_base_url(base_url)
    except ValueError as exc:
        return None, GatewayChatFailure(str(exc))

    if not api_key:
        return None, GatewayChatFailure("Enter a gateway API key in the sidebar to send a message.")

    try:
        response = httpx.post(
            f"{normalized_url}/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model_alias,
                "messages": messages,
                "stream": False,
            },
            timeout=httpx.Timeout(CHAT_COMPLETION_TIMEOUT_SECONDS, connect=5.0),
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        return None, GatewayChatFailure("The request timed out while waiting for the gateway. Please try again.")
    except httpx.InvalidURL:
        return None, GatewayChatFailure("The gateway URL is malformed. Check the URL in the sidebar.")
    except httpx.RequestError:
        return None, GatewayChatFailure("Could not connect to the gateway. Check that it is running and try again.")

    if response.is_error:
        if response.status_code == 401:
            message = "The gateway rejected the API key. Check the key in the sidebar."
        elif response.status_code == 403:
            message = "This API key is not permitted to use the selected model."
        elif response.status_code == 429:
            message = "The gateway rate limit was reached. Please wait and try again."
        elif response.status_code in {502, 503, 504}:
            message = "The gateway could not complete the request right now. Please try again later."
        elif response.status_code == 500:
            message = "The gateway encountered an internal error. Please try again later."
        else:
            message = f"The gateway returned an unexpected HTTP status ({response.status_code})."
        return None, GatewayChatFailure(message, _error_fallback_metadata(response))
    if response.status_code != 200:
        return None, GatewayChatFailure(
            f"The gateway returned an unexpected HTTP status ({response.status_code}).",
            _error_fallback_metadata(response),
        )

    try:
        payload = response.json()
    except (ValueError, UnicodeDecodeError):
        return None, GatewayChatFailure("The gateway returned a response that was not valid JSON.")

    if not isinstance(payload, dict):
        return None, GatewayChatFailure("The gateway returned an unexpected response. Please try again.")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None, GatewayChatFailure("The gateway returned an unexpected response. Please try again.")
    message = choices[0].get("message")
    if (
        not isinstance(message, dict)
        or message.get("role") != "assistant"
        or not isinstance(message.get("content"), str)
        or not message["content"].strip()
    ):
        return None, GatewayChatFailure("The gateway returned an unexpected response. Please try again.")

    usage = payload.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    return GatewayChatResponse(
        content=message["content"],
        provider=_optional_text(payload.get("provider")),
        provider_model_id=_optional_text(payload.get("provider_model_id")),
        latency_ms=_optional_count(payload.get("latency_ms")),
        prompt_tokens=_optional_count(usage.get("prompt_tokens")),
        completion_tokens=_optional_count(usage.get("completion_tokens")),
        total_tokens=_optional_count(usage.get("total_tokens")),
        fallback=_fallback_metadata(payload),
    ), None

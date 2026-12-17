"""HTTP helpers for connecting the Streamlit UI to the ModelSwitch gateway."""

import ipaddress
import re
from urllib.parse import urlsplit

import httpx


HEALTH_RESPONSE = {"status": "healthy", "service": "ModelSwitch"}
HEALTH_TIMEOUT_SECONDS = 5.0


def _validated_base_url(value: str) -> str:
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
        normalized_url = _validated_base_url(base_url)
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

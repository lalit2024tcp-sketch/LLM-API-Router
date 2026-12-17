"""Provisioning and authorization helpers for gateway API keys."""

from dataclasses import dataclass, field
import hashlib
import secrets
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.yaml_config import load_routing_config
from app.db.models import GatewayAPIKey


GATEWAY_KEY_MARKER = "msw_"
GATEWAY_KEY_TOKEN_BYTES = 32
GATEWAY_KEY_PREFIX_LENGTH = 12


@dataclass(frozen=True)
class ProvisionedGatewayKey:
    id: int
    name: str
    api_key: str = field(repr=False)
    prefix: str
    permitted_model_aliases: tuple[str, ...]


def hash_gateway_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def is_model_alias_permitted(key: GatewayAPIKey, alias: str) -> bool:
    return alias in key.permitted_model_aliases


async def provision_gateway_api_key(
    session: AsyncSession,
    *,
    name: str,
    permitted_model_aliases: Sequence[str],
) -> ProvisionedGatewayKey:
    """Generate a key, persist only its hash, and return the secret once."""
    normalized_name = name.strip() if isinstance(name, str) else ""
    if not normalized_name or len(normalized_name) > 100:
        raise ValueError("Key name must contain between 1 and 100 non-whitespace characters")
    if isinstance(permitted_model_aliases, (str, bytes)) or not permitted_model_aliases:
        raise ValueError("At least one permitted model alias is required")
    aliases = tuple(permitted_model_aliases)
    if any(not isinstance(alias, str) or not alias for alias in aliases):
        raise ValueError("Permitted model aliases must be non-empty strings")
    if len(set(aliases)) != len(aliases):
        raise ValueError("Permitted model aliases must not contain duplicates")

    configured_aliases = set(load_routing_config().models)
    unknown_aliases = set(aliases) - configured_aliases
    if unknown_aliases:
        raise ValueError("Unknown permitted model alias")

    api_key = GATEWAY_KEY_MARKER + secrets.token_urlsafe(GATEWAY_KEY_TOKEN_BYTES)
    prefix = api_key[:GATEWAY_KEY_PREFIX_LENGTH]
    record = GatewayAPIKey(
        name=normalized_name,
        key_hash=hash_gateway_api_key(api_key),
        prefix=prefix,
        is_active=True,
        permitted_model_aliases=list(aliases),
    )
    session.add(record)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    await session.refresh(record)
    return ProvisionedGatewayKey(
        id=record.id,
        name=record.name,
        api_key=api_key,
        prefix=record.prefix,
        permitted_model_aliases=tuple(record.permitted_model_aliases),
    )

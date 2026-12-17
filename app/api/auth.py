"""Reusable gateway and administrative authentication dependencies."""

import re
import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.database import get_db
from app.db.models import GatewayAPIKey
from app.services.api_keys import hash_gateway_api_key


_GATEWAY_KEY_PATTERN = re.compile(r"msw_[A-Za-z0-9_-]{43}\Z")
_GATEWAY_AUTH_ERROR = "Invalid or missing API credentials"
_ADMIN_AUTH_ERROR = "Invalid or missing administrative credentials"


async def require_gateway_api_key(
    authorization: Annotated[str | None, Header()] = None,
    session: AsyncSession = Depends(get_db),
) -> GatewayAPIKey:
    if authorization is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GATEWAY_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GATEWAY_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    api_key = parts[1]
    if not _GATEWAY_KEY_PATTERN.fullmatch(api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GATEWAY_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    key_hash = hash_gateway_api_key(api_key)
    result = await session.execute(select(GatewayAPIKey).where(GatewayAPIKey.key_hash == key_hash))
    record = result.scalar_one_or_none()
    if record is None or not record.is_active or record.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GATEWAY_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return record


def require_admin_api_key(
    admin_api_key: Annotated[str | None, Header(alias="X-Admin-API-Key")] = None,
) -> None:
    configured_key = get_settings().admin_api_key
    if (
        not configured_key
        or not configured_key.strip()
        or admin_api_key is None
        or not secrets.compare_digest(
            admin_api_key.encode("utf-8"), configured_key.encode("utf-8")
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_ADMIN_AUTH_ERROR,
        )

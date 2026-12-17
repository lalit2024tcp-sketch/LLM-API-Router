"""Atomic fixed-window rate limiting backed by SQLite."""
import time

from sqlalchemy import case
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import APIKeyRateLimit, GatewayAPIKey


async def consume_request(session: AsyncSession, key: GatewayAPIKey) -> tuple[int, int, int, bool]:
    limit = key.rate_limit_per_minute if key.rate_limit_per_minute is not None else get_settings().default_requests_per_minute
    now = int(time.time())
    window = now // 60 * 60
    stmt = insert(APIKeyRateLimit).values(key_id=key.id, window_start=window, request_count=1)
    stmt = stmt.on_conflict_do_update(
        index_elements=[APIKeyRateLimit.key_id],
        set_={
            "window_start": window,
            "request_count": case(
                (APIKeyRateLimit.window_start == window, APIKeyRateLimit.request_count + 1),
                else_=1,
            ),
        },
    )
    # RETURNING reports the post-upsert value; rowcount only says that a row
    # changed and cannot be used as the window's request count.
    stmt = stmt.returning(APIKeyRateLimit.request_count)
    try:
        result = await session.execute(stmt)
        count = result.scalar_one_or_none()
        await session.commit()
        if count is None:
            count = limit + 1
    except Exception:
        await session.rollback()
        raise
    remaining = max(0, limit - count)
    reset = window + 60
    return limit, remaining, reset, count <= limit

"""Best-effort persistence of sanitized gateway request metadata."""
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RequestUsageLog

logger = logging.getLogger(__name__)


async def persist_usage_log(session: AsyncSession, **fields: object) -> None:
    try:
        session.add(RequestUsageLog(**fields))
        await session.commit()
    except Exception as exc:
        await session.rollback()
        # Log only the exception class; never include DB diagnostics or request data.
        logger.error("Usage log persistence failed (%s)", type(exc).__name__)

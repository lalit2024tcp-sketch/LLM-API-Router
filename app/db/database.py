from collections.abc import AsyncIterator

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.db import models


engine: AsyncEngine = create_async_engine(
    get_settings().database_url,
    echo=False,
)
async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with async_session_factory() as session:
        yield session


async def init_db() -> None:
    async with engine.begin() as connection:
        await connection.execute(text("SELECT 1"))
        await connection.run_sync(models.Base.metadata.create_all)
        columns = await connection.run_sync(lambda sync: inspect(sync).get_columns("gateway_api_keys"))
        if "rate_limit_per_minute" not in {column["name"] for column in columns}:
            await connection.execute(text("ALTER TABLE gateway_api_keys ADD COLUMN rate_limit_per_minute INTEGER"))


async def close_db() -> None:
    await engine.dispose()

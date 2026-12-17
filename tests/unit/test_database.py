from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import database


@pytest_asyncio.fixture
async def temporary_engine(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}", echo=False)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_factory", factory)
    yield engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_engine_connects_and_select_one_succeeds(temporary_engine) -> None:
    async with temporary_engine.connect() as connection:
        result = await connection.execute(text("SELECT 1"))
        assert result.scalar_one() == 1


@pytest.mark.asyncio
async def test_init_db_verifies_connectivity(temporary_engine) -> None:
    await database.init_db()


@pytest.mark.asyncio
async def test_get_db_yields_and_closes_session(temporary_engine) -> None:
    factory = database.async_session_factory
    session = factory()
    close_spy = AsyncMock(wraps=session.close)
    session.close = close_spy

    class SessionFactorySpy:
        def __call__(self):
            return session

    database.async_session_factory = SessionFactorySpy()
    dependency: AsyncIterator[AsyncSession] = database.get_db()
    try:
        yielded_session = await anext(dependency)
        assert yielded_session is session
        await dependency.aclose()
        close_spy.assert_awaited_once_with()
    finally:
        database.async_session_factory = factory
        await session.close()


@pytest.mark.asyncio
async def test_close_db_disposes_engine(temporary_engine, monkeypatch) -> None:
    class EngineSpy:
        dispose = AsyncMock()

    engine_spy = EngineSpy()
    monkeypatch.setattr(database, "engine", engine_spy)
    await database.close_db()
    engine_spy.dispose.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_init_db_surfaces_connection_failure(monkeypatch) -> None:
    class FailingConnection:
        async def __aenter__(self):
            raise RuntimeError("database unavailable")

        async def __aexit__(self, *_args):
            return None

    class FailingEngine:
        def connect(self):
            return FailingConnection()

        def begin(self):
            return FailingConnection()

    monkeypatch.setattr(database, "engine", FailingEngine())
    with pytest.raises(RuntimeError, match="database unavailable"):
        await database.init_db()

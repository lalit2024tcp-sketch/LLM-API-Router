import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models import APIKeyRateLimit, Base, GatewayAPIKey
from app.services.rate_limits import consume_request


@pytest_asyncio.fixture
async def rate_db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'limits.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        keys = [GatewayAPIKey(name=f"key{i}", key_hash=str(i) * 64, prefix=f"prefix{i}", permitted_model_aliases=["fast"]) for i in range(2)]
        session.add_all(keys)
        await session.commit()
        for key in keys:
            await session.refresh(key)
        yield engine, factory, keys
    await engine.dispose()


@pytest.mark.asyncio
async def test_fixed_window_limits_override_remaining_and_reset(rate_db, monkeypatch):
    _engine, factory, keys = rate_db
    monkeypatch.setattr(get_settings(), "default_requests_per_minute", 3)
    keys[0].rate_limit_per_minute = 2
    monkeypatch.setattr("app.services.rate_limits.time.time", lambda: 125)
    results = []
    async with factory() as session:
        results.append(await consume_request(session, keys[0]))
    async with factory() as session:
        results.append(await consume_request(session, keys[0]))
    async with factory() as session:
        results.append(await consume_request(session, keys[0]))
    assert results == [(2, 1, 180, True), (2, 0, 180, True), (2, 0, 180, False)]


@pytest.mark.asyncio
async def test_window_rollover_and_key_isolation(rate_db, monkeypatch):
    _engine, factory, keys = rate_db
    monkeypatch.setattr(get_settings(), "default_requests_per_minute", 1)
    clock = [59]
    monkeypatch.setattr("app.services.rate_limits.time.time", lambda: clock[0])
    async with factory() as session:
        assert (await consume_request(session, keys[0]))[3]
    async with factory() as session:
        assert not (await consume_request(session, keys[0]))[3]
    async with factory() as session:
        assert (await consume_request(session, keys[1]))[3]
    clock[0] = 60
    async with factory() as session:
        assert (await consume_request(session, keys[0])) == (1, 0, 120, True)


@pytest.mark.asyncio
async def test_concurrent_upserts_do_not_lose_increments(rate_db, monkeypatch):
    _engine, factory, keys = rate_db
    monkeypatch.setattr(get_settings(), "default_requests_per_minute", 5)
    monkeypatch.setattr("app.services.rate_limits.time.time", lambda: 300)

    async def one(key):
        async with factory() as session:
            return await consume_request(session, key)

    results = await asyncio.gather(*(one(keys[0]) for _ in range(12)), *(one(keys[1]) for _ in range(3)))
    assert sum(allowed for _limit, _remaining, _reset, allowed in results) == 8
    async with factory() as session:
        counts = dict((await session.execute(select(APIKeyRateLimit.key_id, APIKeyRateLimit.request_count))).all())
    assert counts == {keys[0].id: 12, keys[1].id: 3}


@pytest.mark.asyncio
async def test_database_failure_raises_instead_of_allowing(rate_db, monkeypatch):
    _engine, factory, keys = rate_db
    async with factory() as session:
        async def fail_execute(_statement):
            raise RuntimeError("simulated database outage")

        monkeypatch.setattr(session, "execute", fail_execute)
        with pytest.raises(Exception):
            await consume_request(session, keys[0])

import pytest

from app import main


@pytest.mark.asyncio
async def test_lifespan_attempts_database_cleanup_when_provider_cleanup_fails(monkeypatch):
    events = []

    class FailingProviderRegistry:
        async def open(self):
            events.append("providers_open")

        async def close(self):
            events.append("providers_close")
            raise RuntimeError("provider cleanup failed")

    async def init_database():
        events.append("database_init")

    async def close_database():
        events.append("database_close")

    monkeypatch.setattr(main, "ProviderRegistry", FailingProviderRegistry)
    monkeypatch.setattr(main, "init_db", init_database)
    monkeypatch.setattr(main, "close_db", close_database)

    with pytest.raises(ExceptionGroup, match="Application shutdown cleanup failed") as exc:
        async with main.lifespan(main.app):
            events.append("application_running")

    assert events == [
        "database_init",
        "providers_open",
        "application_running",
        "providers_close",
        "database_close",
    ]
    assert isinstance(exc.value.exceptions[0], RuntimeError)
    assert str(exc.value.exceptions[0]) == "provider cleanup failed"


@pytest.mark.asyncio
async def test_lifespan_successfully_closes_providers_then_database(monkeypatch):
    events = []

    class ProviderRegistryStub:
        async def open(self):
            events.append("providers_open")

        async def close(self):
            events.append("providers_close")

    async def init_database():
        events.append("database_init")

    async def close_database():
        events.append("database_close")

    monkeypatch.setattr(main, "ProviderRegistry", ProviderRegistryStub)
    monkeypatch.setattr(main, "init_db", init_database)
    monkeypatch.setattr(main, "close_db", close_database)

    async with main.lifespan(main.app):
        events.append("application_running")

    assert events == [
        "database_init",
        "providers_open",
        "application_running",
        "providers_close",
        "database_close",
    ]


@pytest.mark.asyncio
async def test_lifespan_cleans_up_when_database_initialization_fails(monkeypatch):
    events = []

    class ProviderRegistryStub:
        async def open(self):
            events.append("providers_open")

        async def close(self):
            events.append("providers_close")

    async def fail_database_initialization():
        events.append("database_init")
        raise RuntimeError("private database diagnostic")

    async def close_database():
        events.append("database_close")

    monkeypatch.setattr(main, "ProviderRegistry", ProviderRegistryStub)
    monkeypatch.setattr(main, "init_db", fail_database_initialization)
    monkeypatch.setattr(main, "close_db", close_database)

    with pytest.raises(RuntimeError, match="private database diagnostic"):
        async with main.lifespan(main.app):
            pytest.fail("Application must not start when database initialization fails")

    assert events == ["database_init", "providers_close", "database_close"]


@pytest.mark.asyncio
async def test_lifespan_cleans_up_when_provider_initialization_fails(monkeypatch):
    events = []

    class PartiallyInitializedProviderRegistry:
        async def open(self):
            events.append("providers_open")
            raise RuntimeError("private provider configuration diagnostic")

        async def close(self):
            events.append("providers_close")

    async def init_database():
        events.append("database_init")

    async def close_database():
        events.append("database_close")

    monkeypatch.setattr(main, "ProviderRegistry", PartiallyInitializedProviderRegistry)
    monkeypatch.setattr(main, "init_db", init_database)
    monkeypatch.setattr(main, "close_db", close_database)

    with pytest.raises(RuntimeError, match="private provider configuration diagnostic"):
        async with main.lifespan(main.app):
            pytest.fail("Application must not start when provider initialization fails")

    assert events == ["database_init", "providers_open", "providers_close", "database_close"]

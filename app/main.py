from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from app.api.completions import router as completions_router

from app.core.config import get_settings
from app.db.database import close_db, init_db
from app.providers.factory import ProviderRegistry


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_settings()
    providers = ProviderRegistry()
    try:
        await init_db()
        await providers.open()
        app.state.providers = providers
        yield
    finally:
        await providers.close()
        await close_db()


settings = get_settings()
app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
app.include_router(completions_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "ModelSwitch"}

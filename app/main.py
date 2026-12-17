from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from app.api.completions import router as completions_router
from app.api.admin import router as admin_router
from app.api.models import router as models_router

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
        cleanup_errors: list[Exception] = []
        try:
            await providers.close()
        except Exception as exc:
            cleanup_errors.append(exc)
        try:
            await close_db()
        except Exception as exc:
            cleanup_errors.append(exc)
        if cleanup_errors:
            raise ExceptionGroup("Application shutdown cleanup failed", cleanup_errors)


settings = get_settings()
app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
app.include_router(completions_router)
app.include_router(admin_router)
app.include_router(models_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "ModelSwitch"}

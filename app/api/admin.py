"""Admin-only usage reporting and gateway-key management."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, field_serializer, field_validator
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_admin_api_key
from app.db.database import get_db
from app.db.models import GatewayAPIKey, RequestUsageLog

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_api_key)])
PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 200


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class UsageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    request_id: str
    gateway_api_key_id: int
    requested_alias: str
    primary_provider: str | None
    primary_model: str | None
    selected_provider: str | None
    selected_model: str | None
    status_code: int
    outcome: str
    latency_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    fallback_attempted: bool
    fallback_used: bool
    error_category: str | None
    created_at: datetime

    @field_validator("created_at", mode="before")
    @classmethod
    def created_at_is_utc(cls, value):
        return _as_utc(value) if isinstance(value, datetime) else value

    @field_serializer("created_at")
    def serialize_created_at(self, value: datetime) -> str:
        return _as_utc(value).isoformat()


class UsagePage(BaseModel):
    items: list[UsageItem]
    total: int
    limit: int
    offset: int


class KeyItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    prefix: str
    is_active: bool
    permitted_model_aliases: list[str]
    rate_limit_per_minute: int | None
    created_at: datetime
    revoked_at: datetime | None

    @field_validator("created_at", "revoked_at", mode="before")
    @classmethod
    def key_timestamps_are_utc(cls, value):
        return _as_utc(value) if isinstance(value, datetime) else value

    @field_serializer("created_at", "revoked_at")
    def serialize_key_timestamps(self, value: datetime | None) -> str | None:
        return _as_utc(value).isoformat() if value is not None else None


class RevocationResponse(BaseModel):
    id: int
    is_active: bool
    revoked_at: datetime
    revoked: bool

    @field_validator("revoked_at", mode="before")
    @classmethod
    def revoked_at_is_utc(cls, value):
        return _as_utc(value) if isinstance(value, datetime) else value

    @field_serializer("revoked_at")
    def serialize_revoked_at(self, value: datetime) -> str:
        return _as_utc(value).isoformat()


class KeyPage(BaseModel):
    items: list[KeyItem]
    total: int
    limit: int
    offset: int


def _filters(key_id, alias, provider, model, outcome, status_code, start, end):
    clauses = []
    if key_id is not None: clauses.append(RequestUsageLog.gateway_api_key_id == key_id)
    if alias is not None: clauses.append(RequestUsageLog.requested_alias == alias)
    if provider is not None: clauses.append(or_(RequestUsageLog.primary_provider == provider, RequestUsageLog.selected_provider == provider))
    if model is not None: clauses.append(or_(RequestUsageLog.primary_model == model, RequestUsageLog.selected_model == model))
    if outcome is not None: clauses.append(RequestUsageLog.outcome == outcome)
    if status_code is not None: clauses.append(RequestUsageLog.status_code == status_code)
    if start is not None: clauses.append(RequestUsageLog.created_at >= _as_utc(start).replace(tzinfo=None))
    if end is not None: clauses.append(RequestUsageLog.created_at <= _as_utc(end).replace(tzinfo=None))
    return and_(*clauses) if clauses else None


def _common_filters(key_id, alias, provider, model, outcome, status_code, start, end):
    if start and end and _as_utc(start) > _as_utc(end):
        raise HTTPException(status_code=422, detail="start_time must not be later than end_time")
    return _filters(key_id, alias, provider, model, outcome, status_code, start, end)


@router.get("/usage/summary", summary="Summarize persisted usage", description="All filters apply to the summary. Token sums include known values only; unavailable counts requests missing any token field. Timestamps must include a timezone; naive timestamps are treated as UTC.")
async def usage_summary(
    gateway_api_key_id: int | None = Query(None, ge=1), requested_alias: str | None = None,
    provider: str | None = None, model: str | None = None, outcome: str | None = None,
    status_code: int | None = Query(None, ge=100, le=599), start_time: datetime | None = None, end_time: datetime | None = None,
    session: AsyncSession = Depends(get_db),
):
    where = _common_filters(gateway_api_key_id, requested_alias, provider, model, outcome, status_code, start_time, end_time)
    columns = (
        func.count().label("total_requests"),
        func.coalesce(func.sum(case((RequestUsageLog.outcome == "success", 1), else_=0)), 0).label("successful_requests"),
        func.coalesce(func.sum(case((RequestUsageLog.outcome.not_in(("success", "rate_limited")), 1), else_=0)), 0).label("failed_requests"),
        func.coalesce(func.sum(case((RequestUsageLog.outcome == "rate_limited", 1), else_=0)), 0).label("rate_limited_requests"),
        func.coalesce(func.sum(RequestUsageLog.prompt_tokens), 0).label("prompt_tokens"),
        func.coalesce(func.sum(RequestUsageLog.completion_tokens), 0).label("completion_tokens"),
        func.coalesce(func.sum(RequestUsageLog.total_tokens), 0).label("total_tokens"),
        func.coalesce(func.sum(case((or_(RequestUsageLog.prompt_tokens.is_(None), RequestUsageLog.completion_tokens.is_(None), RequestUsageLog.total_tokens.is_(None)), 1), else_=0)), 0).label("usage_unavailable_requests"),
        func.coalesce(func.sum(case((RequestUsageLog.fallback_attempted.is_(True), 1), else_=0)), 0).label("fallback_attempts"),
        func.coalesce(func.sum(case((RequestUsageLog.fallback_used.is_(True), 1), else_=0)), 0).label("fallback_successes"),
    )
    stmt = select(*columns)
    if where is not None:
        stmt = stmt.where(where)
    row = (await session.execute(stmt)).mappings().one()
    return dict(row)


@router.get("/usage", response_model=UsagePage, summary="List usage records")
async def usage_list(
    gateway_api_key_id: int | None = Query(None, ge=1), requested_alias: str | None = None,
    provider: str | None = None, model: str | None = None, outcome: str | None = None,
    status_code: int | None = Query(None, ge=100, le=599), start_time: datetime | None = None, end_time: datetime | None = None,
    limit: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX), offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    where = _common_filters(gateway_api_key_id, requested_alias, provider, model, outcome, status_code, start_time, end_time)
    base = select(RequestUsageLog)
    count_stmt = select(func.count()).select_from(RequestUsageLog)
    if where is not None: base, count_stmt = base.where(where), count_stmt.where(where)
    rows = (await session.scalars(base.order_by(RequestUsageLog.created_at.desc(), RequestUsageLog.id.desc()).limit(limit).offset(offset))).all()
    total = await session.scalar(count_stmt)
    return {"items": rows, "total": total or 0, "limit": limit, "offset": offset}


@router.get("/api-keys", response_model=KeyPage, summary="List gateway API keys")
async def list_api_keys(limit: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX), offset: int = Query(0, ge=0), session: AsyncSession = Depends(get_db)):
    rows = (await session.scalars(select(GatewayAPIKey).order_by(GatewayAPIKey.created_at.desc(), GatewayAPIKey.id.desc()).limit(limit).offset(offset))).all()
    total = await session.scalar(select(func.count()).select_from(GatewayAPIKey))
    return {"items": rows, "total": total or 0, "limit": limit, "offset": offset}


@router.post("/api-keys/{key_id}/revoke", response_model=RevocationResponse, summary="Revoke a gateway API key")
async def revoke_api_key(key_id: int, session: AsyncSession = Depends(get_db)):
    key = await session.get(GatewayAPIKey, key_id)
    if key is None:
        raise HTTPException(status_code=404, detail="API key not found")
    if key.is_active or key.revoked_at is None:
        key.is_active = False
        key.revoked_at = datetime.now(timezone.utc)
        await session.commit()
    return RevocationResponse(id=key.id, is_active=key.is_active, revoked_at=key.revoked_at, revoked=True)

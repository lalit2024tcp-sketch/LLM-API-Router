"""SQLAlchemy models for ModelSwitch persistence."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class GatewayAPIKey(Base):
    __tablename__ = "gateway_api_keys"
    __table_args__ = (
        UniqueConstraint("key_hash", name="uq_gateway_api_keys_key_hash"),
        CheckConstraint("length(trim(name)) > 0", name="ck_gateway_api_keys_name_nonempty"),
        CheckConstraint("length(key_hash) = 64", name="ck_gateway_api_keys_hash_length"),
        CheckConstraint("rate_limit_per_minute IS NULL OR rate_limit_per_minute > 0", name="ck_gateway_api_keys_rate_limit_positive"),
        Index("ix_gateway_api_keys_prefix", "prefix"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prefix: Mapped[str] = mapped_column(String(12), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    permitted_model_aliases: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class APIKeyRateLimit(Base):
    __tablename__ = "api_key_rate_limits"
    key_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    window_start: Mapped[int] = mapped_column(Integer, nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False)

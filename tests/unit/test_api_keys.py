from datetime import datetime, timezone
import hashlib
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import auth
from app.core.yaml_config import load_routing_config
from app.db.models import Base, GatewayAPIKey
from app.services.api_keys import (
    hash_gateway_api_key,
    is_model_alias_permitted,
    provision_gateway_api_key,
)


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as database_session:
        yield database_session
    await engine.dispose()


@pytest.mark.asyncio
async def test_provision_returns_plaintext_once_and_stores_only_hash_and_prefix(session, monkeypatch):
    token_sizes = []

    def deterministic_token_urlsafe(nbytes):
        token_sizes.append(nbytes)
        return "A" * 43

    monkeypatch.setattr("app.services.api_keys.secrets.token_urlsafe", deterministic_token_urlsafe)
    provisioned = await provision_gateway_api_key(
        session,
        name="  test client  ",
        permitted_model_aliases=["fast"],
    )

    record = await session.scalar(
        select(GatewayAPIKey).where(GatewayAPIKey.id == provisioned.id)
    )
    assert record is not None
    assert provisioned.api_key.startswith("msw_")
    assert record.key_hash == hashlib.sha256(provisioned.api_key.encode()).hexdigest()
    assert record.prefix == provisioned.api_key[:12] == provisioned.prefix
    assert record.name == "test client"
    assert record.permitted_model_aliases == ["fast"]
    assert record.is_active is True
    assert record.revoked_at is None
    assert record.created_at is not None
    assert token_sizes == [32]
    assert "api_key" not in GatewayAPIKey.__table__.columns
    assert provisioned.api_key not in repr(record)
    assert provisioned.api_key not in repr(provisioned)


@pytest.mark.parametrize(
    "name, aliases",
    [
        ("   ", ["fast"]),
        ("valid", []),
        ("valid", ["fast", "fast"]),
        ("valid", ["not-configured"]),
        ("valid", [""]),
    ],
)
@pytest.mark.asyncio
async def test_provision_rejects_invalid_or_duplicate_metadata(session, name, aliases):
    with pytest.raises(ValueError):
        await provision_gateway_api_key(
            session,
            name=name,
            permitted_model_aliases=aliases,
        )


@pytest.mark.asyncio
async def test_gateway_authentication_accepts_valid_bearer_key(session):
    provisioned = await provision_gateway_api_key(
        session,
        name="active key",
        permitted_model_aliases=["fast"],
    )

    record = await auth.require_gateway_api_key(
        authorization=f"Bearer {provisioned.api_key}",
        session=session,
    )
    assert record.id == provisioned.id


@pytest.mark.parametrize(
    "authorization",
    [None, "Basic token", "Bearer", "Bearer malformed", f"Bearer msw_{'A' * 43}"],
    ids=["missing", "wrong-scheme", "missing-token", "malformed", "unknown-key"],
)
@pytest.mark.asyncio
async def test_gateway_authentication_rejects_missing_malformed_and_unknown_keys(
    session, authorization
):
    with pytest.raises(HTTPException) as exc:
        await auth.require_gateway_api_key(authorization=authorization, session=session)
    assert exc.value.status_code == 401
    assert "key" not in str(exc.value.detail).lower()


@pytest.mark.parametrize("state", ["inactive", "revoked"])
@pytest.mark.asyncio
async def test_gateway_authentication_rejects_inactive_and_revoked_keys(session, state):
    provisioned = await provision_gateway_api_key(
        session,
        name=f"{state} key",
        permitted_model_aliases=["fast"],
    )
    record = await session.scalar(
        select(GatewayAPIKey).where(GatewayAPIKey.id == provisioned.id)
    )
    assert record is not None
    if state == "inactive":
        record.is_active = False
    else:
        record.revoked_at = datetime.now(timezone.utc)
    await session.commit()

    with pytest.raises(HTTPException) as exc:
        await auth.require_gateway_api_key(
            authorization=f"Bearer {provisioned.api_key}",
            session=session,
        )
    assert exc.value.status_code == 401
    assert "key" not in str(exc.value.detail).lower()


@pytest.mark.asyncio
async def test_each_routing_alias_can_be_authorized_independently(session):
    aliases = load_routing_config().models
    for index, alias in enumerate(aliases):
        provisioned = await provision_gateway_api_key(
            session,
            name=f"alias {index}",
            permitted_model_aliases=[alias],
        )
        key = await session.scalar(
            select(GatewayAPIKey).where(GatewayAPIKey.id == provisioned.id)
        )
        assert key is not None
        assert is_model_alias_permitted(key, alias)
        other_aliases = set(aliases) - {alias}
        assert all(not is_model_alias_permitted(key, other) for other in other_aliases)


@pytest.mark.parametrize(
    "provided",
    [None, "", "wrong-secret"],
    ids=["missing", "empty", "invalid"],
)
def test_admin_authentication_rejects_missing_and_invalid_credentials(monkeypatch, provided):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))
    with pytest.raises(HTTPException) as exc:
        auth.require_admin_api_key(admin_api_key=provided)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_provisioned_gateway_key_is_not_an_admin_credential(session, monkeypatch):
    provisioned = await provision_gateway_api_key(
        session,
        name="gateway-only key",
        permitted_model_aliases=["fast"],
    )
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))

    with pytest.raises(HTTPException) as exc:
        auth.require_admin_api_key(admin_api_key=provisioned.api_key)
    assert exc.value.status_code == 401


def test_admin_authentication_fails_closed_when_unconfigured(monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(admin_api_key=None))
    with pytest.raises(HTTPException) as exc:
        auth.require_admin_api_key(admin_api_key="any-value")
    assert exc.value.status_code == 401


@pytest.mark.parametrize("blank_secret", ["", " \t "])
def test_admin_authentication_rejects_blank_configured_secrets(monkeypatch, blank_secret):
    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: SimpleNamespace(admin_api_key=blank_secret),
    )

    with pytest.raises(HTTPException) as exc:
        auth.require_admin_api_key(admin_api_key=blank_secret)

    assert exc.value.status_code == 401
    assert "credentials" in exc.value.detail


def test_admin_authentication_accepts_configured_credential(monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(admin_api_key="admin-secret"))
    assert auth.require_admin_api_key(admin_api_key="admin-secret") is None


def test_gateway_hash_function_is_stable_and_non_reversible():
    key = "msw_example-token-value"
    digest = hash_gateway_api_key(key)
    assert digest == hashlib.sha256(key.encode()).hexdigest()
    assert key not in digest

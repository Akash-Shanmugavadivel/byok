import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from byok_auth.sessions import SessionStore
from byok_config import Settings
from byok_control_api.identity import authenticate_user, get_session
from byok_control_api.main import create_app
from byok_database import Base, Membership, MembershipRole, Organization, User
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.fixture
async def database_session() -> AsyncIterator[AsyncSession]:
    dsn = os.environ.get("BYOK_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set BYOK_TEST_POSTGRES_DSN to run PostgreSQL integration tests")
    # An isolated schema keeps test data away from development tables.
    schema = "test_" + uuid4().hex
    admin = create_async_engine(dsn)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(dsn, connect_args={"server_settings": {"search_path": schema}})
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


async def test_registration_and_credentials(database_session: AsyncSession) -> None:
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield database_session

    app.dependency_overrides[get_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        payload = {
            "email": "Learner@example.com",
            "password": "long-secret-password",
            "display_name": "Learner",
        }
        response = await client.post("/api/auth/register", json=payload)
        assert response.status_code == 201
        assert response.json()["email"] == "learner@example.com"
        assert "password" not in response.text
        duplicate = await client.post("/api/auth/register", json=payload)
        assert duplicate.status_code == 409
        invalid = await client.post("/api/auth/register", json={**payload, "password": "secret123"})
        assert invalid.status_code == 422
        assert "secret123" not in invalid.text
        assert all("input" not in error for error in invalid.json()["detail"])

    user = await authenticate_user(database_session, "LEARNER@example.com", "long-secret-password")
    assert isinstance(user, User)
    membership = await database_session.scalar(
        select(Membership).where(Membership.user_id == user.id)
    )
    assert membership is not None and membership.role == MembershipRole.OWNER
    organization = await database_session.get(Organization, membership.organization_id)
    assert organization is not None and organization.name == "My organization"
    for email in ("learner@example.com", "missing@example.com"):
        with pytest.raises(HTTPException) as error:
            await authenticate_user(database_session, email, "wrong")
        assert error.value.status_code == 401
        assert error.value.detail == "Invalid email or password"


async def test_membership_constraints(database_session: AsyncSession) -> None:
    user = User(email="member@example.com", display_name="Member", password_hash="test-only")
    organization = Organization(name="Learning")
    database_session.add_all([user, organization])
    await database_session.flush()
    user_id, organization_id = user.id, organization.id
    database_session.add(
        Membership(user_id=user_id, organization_id=organization_id, role=MembershipRole.OWNER)
    )
    await database_session.commit()
    database_session.add(
        Membership(user_id=user_id, organization_id=organization_id, role=MembershipRole.VIEWER)
    )
    with pytest.raises(IntegrityError):
        await database_session.commit()
    await database_session.rollback()
    assert await database_session.scalar(select(Membership.role)) == MembershipRole.OWNER
    database_session.add(
        Membership(user_id=uuid4(), organization_id=organization_id, role=MembershipRole.ADMIN)
    )
    with pytest.raises(IntegrityError):
        await database_session.commit()
    await database_session.rollback()


@pytest.fixture
async def session_store() -> AsyncIterator[SessionStore]:
    url = os.environ.get("BYOK_TEST_REDIS_URL")
    if not url:
        pytest.skip("Set BYOK_TEST_REDIS_URL to run session integration tests")
    redis = Redis.from_url(url)
    prefix = "test:session:" + uuid4().hex + ":"
    store = SessionStore(redis, ttl_seconds=60, prefix=prefix)
    try:
        yield store
    finally:
        async for key in redis.scan_iter(match=prefix + "*"):
            await redis.delete(key)
        await redis.aclose()


async def test_session_store_lifecycle(session_store: SessionStore) -> None:
    user_id = uuid4()
    token, data = await session_store.create(user_id)
    assert token not in session_store.key(token)
    assert await session_store.load(token) == data
    assert 0 < await session_store.redis.ttl(session_store.key(token)) <= 60
    assert await session_store.load("malformed") is None
    await session_store.revoke(token)
    assert await session_store.load(token) is None
    token, _ = await session_store.create(user_id)
    await session_store.redis.pexpire(session_store.key(token), 0)
    assert await session_store.load(token) is None


@pytest.mark.parametrize("environment", ["development", "production"])
async def test_session_api(
    database_session: AsyncSession, session_store: SessionStore, environment: str
) -> None:
    settings = Settings(environment=environment)
    app = create_app(settings=settings)
    app.state.session_store = session_store

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield database_session

    app.dependency_overrides[get_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        credentials = {"email": "session@example.com", "password": "long-secret-password"}
        registered = await client.post(
            "/api/auth/register", json={**credentials, "display_name": "Session user"}
        )
        assert registered.status_code == 201
        assert (await client.get("/api/auth/me")).status_code == 401
        bad = await client.post("/api/auth/sign-in", json={**credentials, "password": "incorrect"})
        assert bad.status_code == 401
        assert not bad.headers.get("set-cookie")
        for origin in ("https://evil.example", "null"):
            denied = await client.post(
                "/api/auth/sign-in", json=credentials, headers={"Origin": origin}
            )
            assert denied.status_code == 403
        signed_in = await client.post("/api/auth/sign-in", json=credentials)
        assert signed_in.status_code == 200
        cookie = signed_in.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert "Max-Age=28800" in cookie and "Path=/" in cookie
        assert ("Secure" in cookie) == (environment == "production")
        assert ("__Host-" in cookie) == (environment == "production")
        assert "password" not in signed_in.text
        assert signed_in.headers["cache-control"] == "no-store"
        csrf = signed_in.json()["csrf_token"]
        token = client.cookies[settings.session_cookie_name]
        me = await client.get("/api/auth/me")
        assert me.json()["user"]["id"] == registered.json()["id"]
        assert me.json()["csrf_token"] == csrf
        assert (await client.post("/api/auth/sign-out")).status_code == 403
        assert (
            await client.post("/api/auth/sign-out", headers={"X-CSRF-Token": "wrong"})
        ).status_code == 403
        rotated = await client.post(
            "/api/auth/sign-in", json=credentials, headers={"X-CSRF-Token": csrf}
        )
        assert rotated.status_code == 200
        assert await session_store.load(token) is None
        token = client.cookies[settings.session_cookie_name]
        signed_out = await client.post(
            "/api/auth/sign-out", headers={"X-CSRF-Token": rotated.json()["csrf_token"]}
        )
        assert signed_out.status_code == 204
        assert settings.session_cookie_name not in client.cookies
        assert await session_store.load(token) is None
        assert (await client.get("/api/auth/me")).status_code == 401
        # A revoked/expired cookie must not prevent recovery via a fresh sign-in.
        client.cookies.set(settings.session_cookie_name, token)
        assert (await client.get("/api/auth/me")).status_code == 401
        assert (await client.post("/api/auth/sign-in", json=credentials)).status_code == 200


async def test_redis_outage_fails_closed() -> None:
    class UnavailableStore:
        async def load(self, token: str) -> None:
            raise RedisConnectionError("private connection details")

    app = create_app()
    app.state.session_store = UnavailableStore()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set("byok_session", "a" * 43)
        response = await client.get("/api/auth/me")
        assert response.status_code == 503
        assert "private" not in response.text

import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from byok_control_api.identity import authenticate_user, get_session
from byok_control_api.main import create_app
from byok_database import Base, Membership, MembershipRole, Organization, User
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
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

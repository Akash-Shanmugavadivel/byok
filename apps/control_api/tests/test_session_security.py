from byok_auth.sessions import SessionStore
from byok_database import Organization, User
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data


async def test_cross_session_csrf_and_revoked_cookie_replay(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    path = f"/api/organizations/{organizations[0].id}"
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        token = client.cookies["byok_session"]
        original_csrf = client.headers["X-CSRF-Token"]
        # A valid CSRF token from another session must not authorize this cookie.
        _, other_session = await session_store.create(users[0].id)
        client.headers["X-CSRF-Token"] = other_session.csrf_token
        rejected = await client.patch(path, json={"name": "Cross-session attack"})
        assert rejected.status_code == 403
        assert (await client.get(path)).json()["name"] == "A"

        client.headers["X-CSRF-Token"] = original_csrf
        await session_store.revoke(token)
        # Retain both the stolen cookie and its correct CSRF token after revocation.
        assert (await client.get("/api/organizations")).status_code == 401
        assert (await client.get(path)).status_code == 401
        assert (await client.patch(path, json={"name": "Replay"})).status_code == 401
        assert (await client.delete(path)).status_code == 401
        assert (await client.delete(path + f"/members/{users[2].id}")).status_code == 401

    await database_session.refresh(organizations[0])
    assert organizations[0].name == "A"

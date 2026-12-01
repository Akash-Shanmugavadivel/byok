from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from byok_auth.sessions import SessionStore
from byok_control_api.identity import get_session
from byok_control_api.main import create_app
from byok_database import Membership, MembershipRole, Organization, User
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_tenancy import tenant_data as tenant_data


@asynccontextmanager
async def authenticated_client(
    session: AsyncSession, store: SessionStore, user: User, organization: Organization
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.state.session_store = store

    async def request_session() -> AsyncIterator[AsyncSession]:
        # A separate session per request exercises commits and rollback on close.
        async with AsyncSession(session.bind, expire_on_commit=False) as scoped:
            yield scoped

    app.dependency_overrides[get_session] = request_session
    token, data = await store.create(user.id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set("byok_session", token)
        client.headers.update(
            {"X-Organization-ID": str(organization.id), "X-CSRF-Token": data.csrf_token}
        )
        yield client


@pytest.mark.parametrize("actor", [0, 1, 2])
async def test_organization_role_access(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    actor: int,
) -> None:
    users, organizations = tenant_data
    path = f"/api/organizations/{organizations[0].id}"
    async with authenticated_client(
        database_session, session_store, users[actor], organizations[0]
    ) as client:
        listed = await client.get("/api/organizations")
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [str(organizations[0].id)]
        assert listed.json()[0]["role"] == ["owner", "admin", "viewer"][actor]
        assert (await client.get(path)).json()["name"] == "A"
        members = await client.get(path + "/members")
        assert members.status_code == 200 and len(members.json()) == 3
        assert "password" not in members.text and "outsider@example.com" not in members.text
        updated = await client.patch(path, json={"name": " Renamed "})
        assert updated.status_code == (403 if actor == 2 else 200)
        if actor != 2:
            assert updated.json()["name"] == "Renamed"
        removed = await client.delete(path + f"/members/{users[2].id}")
        assert removed.status_code == (403 if actor == 2 else 204)
        deleted = await client.delete(path)
        assert deleted.status_code == (204 if actor == 0 else 403)
        if actor == 0:
            assert (await client.get(path)).status_code == 404
            assert (await client.get("/api/organizations")).json() == []


async def test_cross_tenant_api_and_validation(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    own = f"/api/organizations/{organizations[0].id}"
    foreign = f"/api/organizations/{organizations[1].id}"
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        for headers in ({}, {"X-Organization-ID": str(organizations[1].id)}):
            for method, path, body in [
                ("GET", foreign, None),
                ("PATCH", foreign, {"name": "Breach"}),
                ("DELETE", foreign, None),
                ("GET", foreign + "/members", None),
                ("PATCH", foreign + f"/members/{users[3].id}", {"role": "viewer"}),
                ("DELETE", foreign + f"/members/{users[3].id}", None),
            ]:
                result = await client.request(method, path, json=body, headers=headers)
                assert result.status_code == 404
        # A global user ID cannot target a membership outside the selected organization.
        assert (
            await client.patch(own + f"/members/{users[3].id}", json={"role": "viewer"})
        ).status_code == 404
        assert (await client.delete(own + f"/members/{users[3].id}")).status_code == 404
        for body in ({"name": "  "}, {"name": "x" * 101}, {"name": "Valid", "role": "owner"}):
            assert (await client.patch(own, json=body)).status_code == 422
        assert (
            await client.patch(own + f"/members/{users[2].id}", json={"role": "superadmin"})
        ).status_code == 422
        assert (await client.get("/api/organizations?limit=0")).status_code == 422
        assert (await client.get(own + "/members?offset=-1")).status_code == 422
        client.headers.pop("X-CSRF-Token")
        assert (await client.patch(own, json={"name": "CSRF"})).status_code == 403
        assert (await client.delete(own)).status_code == 403
        assert (await client.delete(own + f"/members/{users[2].id}")).status_code == 403
        client.headers.pop("X-Organization-ID")
        assert (await client.get(own)).status_code == 422
        client.cookies.clear()
        assert (await client.get("/api/organizations")).status_code == 401
        assert (await client.get(own)).status_code == 401
    # Rejected operations left the other tenant intact.
    await database_session.refresh(organizations[1])
    assert organizations[1].name == "B"


async def test_membership_api_and_session_revocation_of_access(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    path = f"/api/organizations/{organizations[0].id}"
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as owner:
        for role in ("admin", None):
            response = (
                await owner.patch(path + f"/members/{users[0].id}", json={"role": role})
                if role
                else await owner.delete(path + f"/members/{users[0].id}")
            )
            assert response.status_code == 409
        async with authenticated_client(
            database_session, session_store, users[1], organizations[0]
        ) as admin:
            for target in (users[0], users[1]):
                assert (await admin.delete(path + f"/members/{target.id}")).status_code == 403
            assert (
                await admin.patch(path + f"/members/{users[2].id}", json={"role": "admin"})
            ).status_code == 403
        async with authenticated_client(
            database_session, session_store, users[2], organizations[0]
        ) as viewer:
            assert (await viewer.delete(path + f"/members/{users[1].id}")).status_code == 403
            promoted = await owner.patch(path + f"/members/{users[2].id}", json={"role": "admin"})
            assert promoted.status_code == 200 and promoted.json()["role"] == "admin"
            assert (await viewer.patch(path, json={"name": "Now admin"})).status_code == 200
            assert (await owner.delete(path + f"/members/{users[2].id}")).status_code == 204
            # Cookie is still valid, but the next request must recheck membership.
            assert (await viewer.get(path)).status_code == 404
            assert (await viewer.patch(path, json={"name": "Removed"})).status_code == 404
            assert (await viewer.get("/api/organizations")).json() == []
        promoted = await owner.patch(path + f"/members/{users[1].id}", json={"role": "owner"})
        assert promoted.status_code == 200
        assert (
            await owner.patch(path + f"/members/{users[0].id}", json={"role": "viewer"})
        ).status_code == 200
        assert (await owner.delete(path)).status_code == 403


async def test_multiple_organizations_and_path_header_mismatch(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    database_session.add(
        Membership(
            user_id=users[0].id, organization_id=organizations[1].id, role=MembershipRole.VIEWER
        )
    )
    await database_session.commit()
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        rows = (await client.get("/api/organizations")).json()
        assert [row["role"] for row in rows] == ["owner", "viewer"]
        assert len((await client.get("/api/organizations?limit=1&offset=1")).json()) == 1
        path = f"/api/organizations/{organizations[1].id}"
        assert (await client.get(path)).status_code == 404
        client.headers["X-Organization-ID"] = str(organizations[1].id)
        assert (await client.get(path)).status_code == 200
        assert (await client.patch(path, json={"name": "Escalation"})).status_code == 403
        preflight = await client.options(
            path,
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "X-Organization-ID,X-CSRF-Token,Content-Type",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-credentials"] == "true"

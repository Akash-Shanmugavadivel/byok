from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from byok_auth.sessions import SessionStore
from byok_database import GatewayKey, GatewayKeyEvent, Organization, User
from byok_gateway.key_auth import get_session as get_gateway_session
from byok_gateway.main import create_app as create_gateway_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data


@asynccontextmanager
async def gateway_client(session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app = create_gateway_app()

    async def request_session() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(session.bind, expire_on_commit=False) as scoped:
            yield scoped

    app.dependency_overrides[get_gateway_session] = request_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://gateway") as client:
        yield client


async def test_key_issue_auth_rotate_overlap_revoke(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    async with (
        authenticated_client(database_session, session_store, users[0], organizations[0]) as admin,
        gateway_client(database_session) as data,
    ):
        gateway = (await admin.post("/api/gateways", json={"name": "Keys test"})).json()
        path = f"/api/gateways/{gateway['id']}/keys"
        check = f"/g/{gateway['slug']}/v1/auth/check"
        issued = await admin.post(path, json={"name": "Service"})
        assert issued.status_code == 201 and issued.headers["cache-control"] == "no-store"
        original = issued.json()
        secret = original["secret"]
        key_id = original["key"]["id"]
        row = await database_session.get(GatewayKey, UUID(key_id))
        assert row is not None and row.digest != secret and not hasattr(row, "secret")
        metadata = await admin.get(path)
        assert secret not in metadata.text and "digest" not in metadata.text
        headers = {"Authorization": "Bearer " + secret}
        assert (await data.get(check, headers=headers)).status_code == 200
        assert (await data.get(check)).status_code == 401
        assert (
            await data.get(check, headers={"Authorization": "Bearer malformed"})
        ).status_code == 401
        assert (await data.get("/g/another/v1/auth/check", headers=headers)).status_code == 401
        assert (await admin.get(path)).json()[0]["last_used_at"] is not None
        rotated = await admin.post(path + f"/{key_id}/rotate", json={})
        assert rotated.status_code == 200 and rotated.json()["secret"] != secret
        assert (await data.get(check, headers=headers)).status_code == 401
        replacement = rotated.json()
        new_headers = {"Authorization": "Bearer " + replacement["secret"]}
        assert (await data.get(check, headers=new_headers)).status_code == 200
        next_rotation = await admin.post(
            path + f"/{replacement['key']['id']}/rotate", json={"overlap_seconds": 60}
        )
        assert next_rotation.status_code == 200
        assert (await data.get(check, headers=new_headers)).status_code == 200
        assert (
            await admin.post(path + f"/{replacement['key']['id']}/rotate", json={})
        ).status_code == 409
        await (
            database_session.rollback()
        )  # Release earlier read transaction before changing expiry.
        old = await database_session.get(GatewayKey, UUID(replacement["key"]["id"]))
        assert old is not None
        old.retire_at = datetime.now(UTC) - timedelta(seconds=1)
        await database_session.commit()
        assert (await data.get(check, headers=new_headers)).status_code == 401
        final_key = next_rotation.json()
        final_headers = {"Authorization": "Bearer " + final_key["secret"]}
        assert (await data.get(check, headers=final_headers)).status_code == 200
        revoke_path = path + "/" + final_key["key"]["id"]
        assert (await admin.delete(revoke_path)).status_code == 204
        assert (await admin.delete(revoke_path)).status_code == 204
        assert (await data.get(check, headers=final_headers)).status_code == 401
    events = list(await database_session.scalars(select(GatewayKeyEvent)))
    assert [event.action for event in events] == ["created", "rotated", "rotated", "revoked"]
    assert secret not in str([event.action for event in events])


async def test_key_scopes_expiry_gateway_state_and_tenants(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    async with (
        authenticated_client(database_session, session_store, users[0], organizations[0]) as owner,
        gateway_client(database_session) as data,
    ):
        gateway = (await owner.post("/api/gateways", json={"name": "Scoped"})).json()
        other = (await owner.post("/api/gateways", json={"name": "Other"})).json()
        path = f"/api/gateways/{gateway['id']}/keys"
        issued = (
            await owner.post(
                path,
                json={
                    "name": "Models only",
                    "scopes": ["models:read"],
                    "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                },
            )
        ).json()
        auth = {"Authorization": "Bearer " + issued["secret"]}
        check = f"/g/{gateway['slug']}/v1/auth/check"
        models = f"/g/{gateway['slug']}/v1/models"
        assert (await data.get(models, headers=auth)).status_code == 200
        assert (await data.get(check, headers=auth)).status_code == 403
        assert (await data.get(f"/g/{other['slug']}/v1/models", headers=auth)).status_code == 401
        other_path = f"/api/gateways/{other['id']}/keys/{issued['key']['id']}"
        assert (await owner.delete(other_path)).status_code == 404
        assert (await owner.post(other_path + "/rotate", json={})).status_code == 404
        await owner.patch(f"/api/gateways/{gateway['id']}", json={"status": "disabled"})
        assert (await data.get(models, headers=auth)).status_code == 401
        await owner.patch(f"/api/gateways/{gateway['id']}", json={"status": "active"})
        key = await database_session.get(GatewayKey, UUID(issued["key"]["id"]))
        assert key is not None
        key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await database_session.commit()
        assert (await data.get(models, headers=auth)).status_code == 401
        assert (await owner.post(path + f"/{key.id}/rotate", json={})).status_code == 409
        await owner.delete(f"/api/gateways/{gateway['id']}")
        assert (await owner.post(path, json={"name": "Archived"})).status_code == 409
        assert (await owner.delete(path + "/" + issued["key"]["id"])).status_code == 204
        for payload in (
            {"name": "  "},
            {"name": "Bad", "scopes": []},
            {"name": "Bad", "scopes": ["admin"]},
            {"name": "Bad", "expires_at": "2000-01-01T00:00:00Z"},
        ):
            assert (await owner.post(path, json=payload)).status_code == 422
    async with authenticated_client(
        database_session, session_store, users[3], organizations[1]
    ) as outsider:
        assert (await outsider.get(path)).status_code == 404
        assert (await outsider.post(path, json={"name": "Breach"})).status_code == 404


@pytest.mark.parametrize("actor", [1, 2])
async def test_key_roles_and_csrf(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    actor: int,
) -> None:
    users, organizations = tenant_data
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as owner:
        gateway = (await owner.post("/api/gateways", json={"name": "Roles"})).json()
        path = f"/api/gateways/{gateway['id']}/keys"
        key = (await owner.post(path, json={"name": "Original"})).json()["key"]
    async with authenticated_client(
        database_session, session_store, users[actor], organizations[0]
    ) as client:
        assert (await client.get(path)).status_code == 200
        expected = 201 if actor == 1 else 403
        assert (await client.post(path, json={"name": "Role test"})).status_code == expected
        assert (await client.post(path + f"/{key['id']}/rotate", json={})).status_code == (
            200 if actor == 1 else 403
        )
        assert (await client.delete(path + "/" + key["id"])).status_code == (
            204 if actor == 1 else 403
        )
        client.headers.pop("X-CSRF-Token")
        assert (await client.post(path, json={"name": "CSRF"})).status_code == 403
        assert (await client.delete(path + "/" + key["id"])).status_code == 403


async def test_key_and_audit_creation_are_atomic(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data

    def reject_event(*args: object) -> None:
        raise IntegrityError("forced audit failure", {}, Exception("test"))

    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as owner:
        gateway = (await owner.post("/api/gateways", json={"name": "Atomic"})).json()
        event.listen(GatewayKeyEvent, "before_insert", reject_event)
        try:
            with pytest.raises(IntegrityError):
                await owner.post(f"/api/gateways/{gateway['id']}/keys", json={"name": "Rollback"})
        finally:
            event.remove(GatewayKeyEvent, "before_insert", reject_event)
    assert await database_session.scalar(select(func.count()).select_from(GatewayKey)) == 0

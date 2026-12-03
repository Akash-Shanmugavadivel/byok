import pytest
from byok_auth.sessions import SessionStore
from byok_contracts.gateways import GatewayCreate
from byok_control_api.gateway_service import GatewayService
from byok_database import Organization, User
from byok_database.gateway_creation import SlugUnavailableError
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data


async def test_full_lifecycle_preserves_archived_url_reservation(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        created = await client.post("/api/gateways", json={"name": "Production support"})
        assert created.status_code == 201
        original = created.json()
        path = created.headers["location"]
        renamed = await client.patch(path, json={"name": "New display name"})
        assert renamed.status_code == 200
        assert renamed.json()["id"] == original["id"]
        assert renamed.json()["inference_url"] == original["inference_url"]
        for status in ("disabled", "active"):
            changed = await client.patch(path, json={"status": status})
            assert changed.status_code == 200 and changed.json()["status"] == status
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(path)).json()["status"] == "archived"
    async with authenticated_client(
        database_session, session_store, users[3], organizations[1]
    ) as foreign:
        reused = await foreign.post(
            "/api/gateways", json={"name": "Reuse", "slug": original["slug"]}
        )
        assert reused.status_code == 409 and reused.json()["code"] == "gateway_slug_unavailable"
        assert (await foreign.get("/api/gateways")).json()["items"] == []


async def test_removed_member_session_loses_gateway_access(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    async with (
        authenticated_client(database_session, session_store, users[0], organizations[0]) as owner,
        authenticated_client(database_session, session_store, users[2], organizations[0]) as viewer,
    ):
        created = await owner.post("/api/gateways", json={"name": "Members only"})
        path = created.headers["location"]
        assert (await viewer.get(path)).status_code == 200
        removed = await owner.delete(
            f"/api/organizations/{organizations[0].id}/members/{users[2].id}"
        )
        assert removed.status_code == 204
        assert (await viewer.get("/api/auth/me")).status_code == 200
        assert (await viewer.get(path)).status_code == 404
        assert (await viewer.get("/api/gateways")).status_code == 404


async def test_long_slug_collision_and_retry_exhaustion(
    database_session: AsyncSession,
    tenant_data: tuple[list[User], list[Organization]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, organizations = tenant_data
    monkeypatch.setattr("byok_database.gateway_creation.secrets.token_hex", lambda size: "a" * 10)
    service = GatewayService(database_session, organization_id=organizations[0].id)
    payload = GatewayCreate(name="x" * 100)
    first = await service.create(payload)
    second = await service.create(payload)
    assert len(first.slug) == len(second.slug) == 63
    assert second.slug.endswith("-" + "a" * 10)
    with pytest.raises(SlugUnavailableError):
        await service.create(payload)
    # Exhaustion is bounded and leaves previously inserted rows and the transaction intact.
    assert len(await service.list()) == 2

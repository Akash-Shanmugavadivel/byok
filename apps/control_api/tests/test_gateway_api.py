import pytest
from byok_auth.sessions import SessionStore
from byok_contracts.gateways import GatewayCreate
from byok_control_api.gateway_permissions import GatewayAction, gateway_access
from byok_control_api.gateway_service import GatewayService
from byok_control_api.tenancy import TenantContext
from byok_database import MembershipRole, Organization, User
from fastapi import HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data


@pytest.mark.parametrize("actor", [0, 1, 2])
async def test_gateway_api_roles(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    actor: int,
) -> None:
    users, organizations = tenant_data
    gateway = await GatewayService(database_session, organization_id=organizations[0].id).create(
        GatewayCreate(name="Existing")
    )
    await database_session.commit()
    path = f"/api/gateways/{gateway.id}"
    async with authenticated_client(
        database_session, session_store, users[actor], organizations[0]
    ) as client:
        listing = await client.get("/api/gateways")
        assert listing.status_code == 200
        assert listing.json()["items"][0]["id"] == str(gateway.id)
        assert listing.headers["cache-control"] == "no-store"
        assert (await client.get(path)).status_code == 200
        created = await client.post("/api/gateways", json={"name": "New gateway"})
        assert created.status_code == (403 if actor == 2 else 201)
        if actor != 2:
            row = created.json()
            assert row["organization_id"] == str(organizations[0].id)
            assert row["status"] == "active"
            assert row["inference_url"] == "http://localhost:8000/g/new-gateway/v1"
            assert created.headers["location"] == "/api/gateways/" + row["id"]
        updated = await client.patch(path, json={"name": "Changed", "status": "disabled"})
        assert updated.status_code == (403 if actor == 2 else 200)
        if actor != 2:
            assert updated.json()["slug"] == "existing"
            assert updated.json()["status"] == "disabled"
        assert (await client.delete(path)).status_code == (204 if actor == 0 else 403)
        if actor == 0:
            assert (await client.delete(path)).status_code == 204
            assert (await client.get(path)).json()["status"] == "archived"
            denied = await client.patch(path, json={"status": "active"})
            assert denied.status_code == 409 and denied.json()["code"] == "gateway_archived"


async def test_gateway_tenant_boundary_and_request_security(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    foreign_service = GatewayService(database_session, organization_id=organizations[1].id)
    gateway = await foreign_service.create(GatewayCreate(name="Foreign"))
    await database_session.commit()
    path = f"/api/gateways/{gateway.id}"
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        assert (await client.get("/api/gateways")).json()["items"] == []
        for method, payload in (("GET", None), ("PATCH", {"name": "Breach"}), ("DELETE", None)):
            result = await client.request(method, path, json=payload)
            assert result.status_code == 404
            assert result.json()["code"] == "gateway_not_found"
        client.headers["X-Organization-ID"] = str(organizations[1].id)
        assert (await client.get(path)).status_code == 404
        client.headers["X-Organization-ID"] = str(organizations[0].id)
        client.headers.pop("X-CSRF-Token")
        assert (await client.post("/api/gateways", json={"name": "CSRF"})).status_code == 403
        assert (await client.patch(path, json={"name": "CSRF"})).status_code == 403
        assert (await client.delete(path)).status_code == 403
        client.headers.pop("X-Organization-ID")
        assert (await client.get("/api/gateways")).status_code == 422
        client.cookies.clear()
        assert (await client.get("/api/gateways")).status_code == 401
        assert (await client.post("/api/gateways", json={"name": "Anonymous"})).status_code == 401
    assert (await foreign_service.get(gateway.id)).name == "Foreign"


async def test_gateway_conflicts_validation_and_list_filters(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        first = (await client.post("/api/gateways", json={"name": "Support"})).json()
        second = (await client.post("/api/gateways", json={"name": "Support"})).json()
        assert first["slug"] != second["slug"]
        assert (
            await client.post("/api/gateways", json={"name": "Explicit", "slug": first["slug"]})
        ).status_code == 409
        path = "/api/gateways/" + second["id"]
        conflict = await client.patch(path, json={"name": "Not persisted", "slug": first["slug"]})
        assert conflict.status_code == 409 and conflict.json()["code"] == "gateway_slug_unavailable"
        assert (await client.get(path)).json()["name"] == "Support"
        changed = await client.patch(path, json={"slug": "changed-explicitly"})
        assert changed.status_code == 200 and changed.json()["inference_url"].endswith(
            "/g/changed-explicitly/v1"
        )
        assert (await client.patch(path, json={"id": first["id"]})).status_code == 422
        assert (
            await client.patch(path, json={"organization_id": str(organizations[1].id)})
        ).status_code == 422
        assert (await client.patch(path, json={})).status_code == 422
        assert (await client.post("/api/gateways", json={"name": "  "})).status_code == 422
        assert (
            await client.post("/api/gateways", json={"name": "Bad", "slug": "admin"})
        ).status_code == 422
        assert (await client.get("/api/gateways?limit=101")).status_code == 422
        assert (await client.get("/api/gateways?offset=-1")).status_code == 422
        assert (await client.get("/api/gateways?status=unknown")).status_code == 422
        assert (await client.get("/api/gateways/not-a-uuid")).status_code == 422
        assert (await client.delete(path)).status_code == 204
        assert len((await client.get("/api/gateways")).json()["items"]) == 1
        assert len((await client.get("/api/gateways?include_archived=true")).json()["items"]) == 2
        archived = (await client.get("/api/gateways?status=archived&limit=1")).json()
        assert archived["items"][0]["id"] == second["id"] and archived["limit"] == 1
        assert (await client.get("/api/gateways?offset=100")).json()["items"] == []
        spoofed = await client.get(
            "/api/gateways/" + first["id"], headers={"Host": "attacker.example"}
        )
        assert spoofed.json()["inference_url"].startswith("http://localhost:8000/")


async def test_gateway_write_authorization_rechecks_database_role(
    database_session: AsyncSession,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    forged_owner = TenantContext(organizations[0].id, users[2].id, MembershipRole.OWNER)
    for action in (GatewayAction.CREATE, GatewayAction.UPDATE, GatewayAction.ARCHIVE):
        with pytest.raises(HTTPException) as error:
            await gateway_access(action)(forged_owner, database_session, Response())
        assert error.value.status_code == 403

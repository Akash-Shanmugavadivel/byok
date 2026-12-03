from uuid import UUID, uuid4

import pytest
from byok_auth.sessions import SessionStore
from byok_contracts.model_catalog import DeploymentCreate, ModelCapabilities
from byok_database import Gateway, ModelDeployment, Organization, ProviderConnection, User
from byok_database.model_repository import (
    ModelUnavailableError,
    UnsupportedModelCapability,
    resolve_alias,
    validate_capabilities,
)
from byok_provider_core.types import ChatRequest, Message, ToolDefinition
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_keys import gateway_client
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data


@pytest.fixture
async def catalog_connection(
    database_session: AsyncSession, tenant_data: tuple[list[User], list[Organization]]
) -> ProviderConnection:
    gateway = Gateway(name="Catalog", slug="catalog-test", organization_id=tenant_data[1][0].id)
    database_session.add(gateway)
    await database_session.flush()
    connection = ProviderConnection(
        organization_id=gateway.organization_id,
        gateway_id=gateway.id,
        name="AWS test",
        config={"region": "us-east-1", "model_id": "amazon.nova-lite-v1:0"},
        auth_mode="static",
        credentials_envelope=b"test-only-not-real-credentials",
    )
    database_session.add(connection)
    await database_session.commit()
    return connection


async def test_catalog_lifecycle_and_public_filtering(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    catalog_connection: ProviderConnection,
) -> None:
    users, orgs = tenant_data
    connection = catalog_connection
    base = f"/api/gateways/{connection.gateway_id}"
    payload = {
        "alias": "fast",
        "provider_id": str(connection.id),
        "provider_model": "amazon.nova-pro-v1:0",
        "capabilities": {"tools": True},
    }
    async with (
        authenticated_client(database_session, session_store, users[0], orgs[0]) as admin,
        gateway_client(database_session) as data,
    ):
        created = await admin.post(base + "/models", json=payload)
        assert created.status_code == 201, created.text
        row = created.json()
        assert not row["available"] and row["unavailable_reason"] == "provider_pending"
        path = base + "/models/" + row["id"]
        assert (await admin.post(base + "/models", json=payload)).status_code == 409
        assert len((await admin.get(base + "/models")).json()) == 1
        key = (
            await admin.post(base + "/keys", json={"name": "Catalog", "scopes": ["models:read"]})
        ).json()
        headers = {"Authorization": "Bearer " + key["secret"]}
        url = "/g/catalog-test/v1/models"
        assert (await data.get(url)).status_code == 401
        assert (await data.get(url, headers=headers)).json()["data"] == []
        await database_session.execute(update(ProviderConnection).values(status="healthy"))
        await database_session.commit()
        public = await data.get(url, headers=headers)
        assert public.status_code == 200
        assert public.json()["data"][0]["id"] == "fast"
        assert public.json()["data"][0]["capabilities"]["tools"]
        for hidden in ("amazon.nova", str(connection.id), "credentials", "envelope"):
            assert hidden not in public.text
        # Renaming is explicit, while immutable IDs survive deployment edits.
        changed = await admin.patch(path, json={"alias": "balanced", "enabled": False})
        assert changed.status_code == 200 and changed.json()["id"] == row["id"]
        assert (await data.get(url, headers=headers)).json()["data"] == []
        assert (await admin.patch(path, json={"enabled": True})).status_code == 200
        assert (await data.get(url, headers=headers)).json()["data"][0]["id"] == "balanced"
        assert (
            await admin.patch(base + "/providers/" + str(connection.id), json={"enabled": False})
        ).status_code == 200
        assert (await data.get(url, headers=headers)).json()["data"] == []
        assert (await admin.get(path)).json()["unavailable_reason"] == "provider_disabled"
        assert (await admin.delete(path)).status_code == 204
        assert (await admin.get(path)).status_code == 404
        assert (await admin.get(base + "/providers/" + str(connection.id))).status_code == 200
        assert (await admin.delete(base)).status_code == 204
        assert (await admin.post(base + "/models", json=payload)).status_code == 409


async def test_model_tenancy_roles_and_provider_boundary(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    catalog_connection: ProviderConnection,
) -> None:
    users, orgs = tenant_data
    base = f"/api/gateways/{catalog_connection.gateway_id}/models"
    payload = {
        "alias": "fast",
        "provider_id": str(catalog_connection.id),
        "provider_model": "amazon.nova-pro-v1:0",
    }
    async with authenticated_client(database_session, session_store, users[0], orgs[0]) as admin:
        row = (await admin.post(base, json=payload)).json()
        path = base + "/" + row["id"]
        assert (
            await admin.post(base, json={**payload, "alias": "other", "provider_id": str(uuid4())})
        ).status_code == 404
        other = (await admin.post("/api/gateways", json={"name": "Other gateway"})).json()
        assert (
            await admin.post(f"/api/gateways/{other['id']}/models", json=payload)
        ).status_code == 404
        for bad in ({"alias": "UPPER"}, {"capabilities": {"vision": True}}, {"enabled": None}, {}):
            assert (await admin.patch(path, json=bad)).status_code == 422
        assert (
            await admin.patch(path, json={"enabled": False}, headers={"X-CSRF-Token": "wrong"})
        ).status_code == 403
    async with authenticated_client(database_session, session_store, users[2], orgs[0]) as viewer:
        assert (await viewer.get(path)).status_code == 200
        assert (await viewer.post(base, json=payload)).status_code == 403
        assert (await viewer.patch(path, json={"enabled": False})).status_code == 403
        assert (await viewer.delete(path)).status_code == 403
    async with authenticated_client(database_session, session_store, users[3], orgs[1]) as outsider:
        for method in ("GET", "PATCH", "DELETE"):
            result = await outsider.request(
                method, path, json={"enabled": False} if method == "PATCH" else None
            )
            assert result.status_code == 404


async def test_alias_resolution_preflight_and_provider_delete(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    catalog_connection: ProviderConnection,
) -> None:
    users, orgs = tenant_data
    connection = catalog_connection
    base = f"/api/gateways/{connection.gateway_id}"
    async with authenticated_client(database_session, session_store, users[0], orgs[0]) as admin:
        row = (
            await admin.post(
                base + "/models",
                json={
                    "alias": "fast",
                    "provider_id": str(connection.id),
                    "provider_model": "amazon.nova-pro-v1:0",
                },
            )
        ).json()
        request = ChatRequest(model="fast", messages=[Message(role="user", content="Hello")])
        organization_id, gateway_id, provider_id = orgs[0].id, connection.gateway_id, connection.id
        with pytest.raises(ModelUnavailableError):
            await resolve_alias(
                database_session,
                organization_id=organization_id,
                gateway_id=gateway_id,
                request=request,
            )
        await database_session.execute(update(ProviderConnection).values(status="healthy"))
        await database_session.commit()
        resolved = await resolve_alias(
            database_session,
            organization_id=organization_id,
            gateway_id=gateway_id,
            request=request,
        )
        assert resolved.config.model_id == "amazon.nova-pro-v1:0"
        assert resolved.connection.config["model_id"] == "amazon.nova-lite-v1:0"
        with pytest.raises(UnsupportedModelCapability):
            await resolve_alias(
                database_session,
                organization_id=organization_id,
                gateway_id=gateway_id,
                request=request,
                streaming=True,
            )
        with pytest.raises(ModelUnavailableError):
            await resolve_alias(
                database_session, organization_id=orgs[1].id, gateway_id=gateway_id, request=request
            )
        await database_session.rollback()  # Release read transaction before deleting provider.
        assert (await admin.delete(base + "/providers/" + str(provider_id))).status_code == 204
        assert (
            await database_session.scalar(
                select(ModelDeployment).where(ModelDeployment.id == UUID(row["id"]))
            )
            is None
        )


@pytest.mark.parametrize("feature", ["streaming", "tools", "vision", "json", "unknown"])
def test_unsupported_capabilities(feature: str) -> None:
    request = ChatRequest(model="fast", messages=[Message(role="user", content="Hello")])
    with pytest.raises(UnsupportedModelCapability):
        validate_capabilities(ModelCapabilities(), request, required=frozenset({feature}))


def test_context_window_tools_and_contract() -> None:
    request = ChatRequest(
        model="fast", max_tokens=100, messages=[Message(role="user", content="Hello")]
    )
    caps = ModelCapabilities(streaming=True, tools=True, context_window=200)
    validate_capabilities(caps, request, streaming=True, input_tokens=100)
    with pytest.raises(UnsupportedModelCapability):
        validate_capabilities(caps, request, input_tokens=101)
    tools_request = request.model_copy(update={"tools": [ToolDefinition(name="lookup")]})
    with pytest.raises(UnsupportedModelCapability):
        validate_capabilities(ModelCapabilities(), tools_request)
    with pytest.raises(ValidationError):
        DeploymentCreate(alias="BAD", provider_id=uuid4(), provider_model="amazon.nova-pro-v1:0")


async def test_database_alias_namespace_and_composite_boundary(
    database_session: AsyncSession,
    tenant_data: tuple[list[User], list[Organization]],
    catalog_connection: ProviderConnection,
) -> None:
    connection = catalog_connection
    foreign = Gateway(name="Foreign", slug="foreign", organization_id=tenant_data[1][1].id)
    database_session.add(foreign)
    await database_session.flush()
    foreign_provider = ProviderConnection(
        organization_id=foreign.organization_id,
        gateway_id=foreign.id,
        name="Foreign AWS",
        config=connection.config,
        auth_mode="static",
        credentials_envelope=b"fake",
    )
    database_session.add(foreign_provider)
    await database_session.flush()

    def model(provider: ProviderConnection, organization_id: UUID | None = None) -> ModelDeployment:
        return ModelDeployment(
            organization_id=organization_id or provider.organization_id,
            gateway_id=provider.gateway_id,
            provider_id=provider.id,
            alias="fast",
            provider_model="amazon.nova-lite-v1:0",
            capabilities=ModelCapabilities().model_dump(by_alias=True),
        )

    # Identical aliases in different gateways are independent.
    database_session.add_all([model(connection), model(foreign_provider)])
    await database_session.flush()
    with pytest.raises(IntegrityError):
        async with database_session.begin_nested():
            database_session.add(model(connection))
            await database_session.flush()
    # Direct writes cannot attach a foreign provider/gateway to this organization.
    with pytest.raises(IntegrityError):
        async with database_session.begin_nested():
            invalid = model(foreign_provider, connection.organization_id)
            invalid.alias = "foreign-provider"
            database_session.add(invalid)
            await database_session.flush()

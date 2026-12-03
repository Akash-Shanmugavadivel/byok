import base64
import os
from typing import Any
from uuid import UUID, uuid4

import pytest
from byok_auth.sessions import SessionStore
from byok_bedrock import BedrockAdapter
from byok_config import Settings
from byok_contracts.bedrock import BedrockCredentials
from byok_control_api.main import create_app
from byok_control_api.provider_service import ProviderService, ProviderStateError
from byok_control_api.providers import adapter_factory
from byok_database import Organization, ProviderConnection, User
from byok_provider_core.errors import ProviderError
from byok_provider_core.types import ChatRequest, ChatResponse
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data

PAYLOAD: dict[str, Any] = {
    "name": "AWS test",
    "config": {"region": "us-east-1", "model_id": "amazon.nova-lite-v1:0"},
    "credentials": {
        "mode": "static",
        "access_key_id": "A" * 20,
        "secret_access_key": "private-secret-aws" * 3,
    },
}


@pytest.fixture(autouse=True)
def encryption_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(provider_master_key=base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setattr("byok_control_api.main.get_settings", lambda: settings)


def test_operator_role_approval_is_bound_to_organization() -> None:
    first, other = uuid4(), uuid4()
    arn = "arn:aws:iam::123456789012:role/Bedrock"
    settings = Settings(
        bedrock_role_arns_by_organization={str(first): [arn]},
        bedrock_default_chain_organizations=[str(first)],
    )
    session = AsyncSession()
    allowed = ProviderService(session, organization_id=first, gateway_id=uuid4(), settings=settings)
    denied = ProviderService(session, organization_id=other, gateway_id=uuid4(), settings=settings)
    for credentials in (
        BedrockCredentials(mode="assume_role", role_arn=arn),
        BedrockCredentials(mode="default_chain"),
    ):
        allowed.credentials_allowed(credentials)
        with pytest.raises(ProviderStateError):
            denied.credentials_allowed(credentials)


async def test_connection_crud_credentials_and_tenant_isolation(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, organizations = tenant_data
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        gateway = (await client.post("/api/gateways", json={"name": "Bedrock"})).json()
        base = f"/api/gateways/{gateway['id']}/providers"
        created = await client.post(base, json=PAYLOAD)
        assert created.status_code == 201
        result = created.json()
        path = base + "/" + result["id"]
        assert result["status"] == "pending" and result["auth_mode"] == "static"
        assert "private-secret" not in created.text and "access_key" not in created.text
        stored = await database_session.get(ProviderConnection, UUID(result["id"]))
        assert stored is not None and b"private-secret" not in stored.credentials_envelope
        old_cipher = stored.credentials_envelope
        assert (await client.get(path)).status_code == 200
        assert "credentials_envelope" not in (await client.get(base)).text
        replaced = await client.patch(
            path, json={"credentials": PAYLOAD["credentials"], "enabled": False}
        )
        assert replaced.status_code == 200 and replaced.json()["status"] == "disabled"
        await database_session.refresh(stored)
        assert stored.credentials_envelope != old_cipher
        assert (await client.post(path + "/test")).status_code == 409
        assert (await client.patch(path, json={"enabled": True})).json()["status"] == "pending"
        for payload in (
            {**PAYLOAD, "provider_type": "openai"},
            {**PAYLOAD, "config": {**PAYLOAD["config"], "endpoint_url": "http://localhost"}},
            {**PAYLOAD, "credentials": {"mode": "default_chain"}},
        ):
            assert (await client.post(base, json=payload)).status_code in {409, 422}
        client.headers.pop("X-CSRF-Token")
        assert (await client.patch(path, json={"name": "CSRF"})).status_code == 403
    async with authenticated_client(
        database_session, session_store, users[3], organizations[1]
    ) as foreign:
        for method in ("GET", "DELETE", "PATCH"):
            response = await foreign.request(
                method, path, json={"name": "Breach"} if method == "PATCH" else None
            )
            assert response.status_code == 404
    async with authenticated_client(
        database_session, session_store, users[2], organizations[0]
    ) as viewer:
        assert (await viewer.get(base)).status_code == 200
        assert (await viewer.post(base, json=PAYLOAD)).status_code == 403
        assert (await viewer.delete(path)).status_code == 403
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as owner:
        assert (await owner.delete(path)).status_code == 204
        assert (await owner.get(path)).status_code == 404


async def test_provider_test_status_and_safe_errors(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TestAdapter(BedrockAdapter):
        fail = False

        async def chat(self, request: ChatRequest) -> ChatResponse:
            assert request.max_tokens == 1
            if self.fail:
                raise ProviderError("authentication", "Check AWS credentials and IAM permissions")
            return ChatResponse(model=request.model, content="OK")

    original_create = create_app

    def build_app() -> object:
        app = original_create()
        app.dependency_overrides[adapter_factory] = lambda: TestAdapter
        return app

    monkeypatch.setattr("test_organizations_api.create_app", build_app)
    users, organizations = tenant_data
    async with authenticated_client(
        database_session, session_store, users[0], organizations[0]
    ) as client:
        gateway = (await client.post("/api/gateways", json={"name": "Test status"})).json()
        base = f"/api/gateways/{gateway['id']}/providers"
        row = (await client.post(base, json=PAYLOAD)).json()
        path = base + "/" + row["id"]
        result = await client.post(path + "/test")
        assert result.status_code == 200 and result.json()["status"] == "healthy"
        assert (await client.get(path)).json()["last_tested_at"] is not None
        TestAdapter.fail = True
        result = await client.post(path + "/test")
        assert result.json()["status"] == "invalid" and result.json()["code"] == "authentication"
        assert "private-secret" not in result.text
        await client.patch(path, json={"config": {"region": "us-east-1", "model_id": "new-model"}})
        assert (await client.get(path)).json()["status"] == "pending"

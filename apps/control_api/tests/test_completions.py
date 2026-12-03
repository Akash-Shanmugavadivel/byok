import asyncio
import base64
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx2
import pytest
from byok_auth.encryption import EnvelopeCipher
from byok_auth.sessions import SessionStore
from byok_bedrock import BedrockAdapter
from byok_config import Settings
from byok_contracts.bedrock import BedrockConfig, BedrockCredentials
from byok_database import ModelDeployment, Organization, ProviderConnection, User
from byok_gateway.completions import (
    adapter_factory,
    completion_response,
    decrypt_credentials,
    invoke,
)
from byok_gateway.http_boundary import GatewayError
from byok_gateway.key_auth import get_session
from byok_gateway.main import create_app
from byok_provider_core.errors import ProviderError
from byok_provider_core.types import ChatRequest, ChatResponse, Message
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from openai import AsyncOpenAI, AuthenticationError, BadRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session
from test_identity_api import session_store as session_store
from test_model_catalog import catalog_connection as catalog_connection
from test_organizations_api import authenticated_client
from test_tenancy import tenant_data as tenant_data


@dataclass
class Harness:
    app: FastAPI
    headers: dict[str, str]
    sdk_client: Mock
    configs: list[BedrockConfig]
    connection: ProviderConnection
    settings: Settings


@pytest.fixture
async def inference(
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
    catalog_connection: ProviderConnection,
) -> Harness:
    users, orgs = tenant_data
    connection = catalog_connection
    settings = Settings(provider_master_key=base64.b64encode(os.urandom(32)).decode())
    credentials = BedrockCredentials(
        mode="static", access_key_id="A" * 20, secret_access_key="s" * 40
    )
    assert settings.provider_master_key is not None
    connection.credentials_envelope = EnvelopeCipher(
        settings.provider_master_key.get_secret_value()
    ).encrypt(
        credentials.secret_json(),
        aad=f"bedrock:{connection.organization_id}:{connection.gateway_id}:{connection.id}".encode(),
    )
    connection.status = "healthy"
    database_session.add(
        ModelDeployment(
            organization_id=orgs[0].id,
            gateway_id=connection.gateway_id,
            provider_id=connection.id,
            alias="fast",
            provider_model="amazon.nova-pro-v1:0",
            capabilities={"tools": True, "streaming": True, "context_window": 4096},
        )
    )
    await database_session.commit()
    async with authenticated_client(database_session, session_store, users[0], orgs[0]) as control:
        key = (
            await control.post(
                f"/api/gateways/{connection.gateway_id}/keys", json={"name": "Inference"}
            )
        ).json()
    app = create_app(settings)

    async def request_session() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(database_session.bind, expire_on_commit=False) as scoped:
            yield scoped

    app.dependency_overrides[get_session] = request_session
    client = Mock()
    client.converse.return_value = {
        "output": {"message": {"content": [{"text": "Hello"}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 3, "outputTokens": 2, "totalTokens": 5},
    }
    configs: list[BedrockConfig] = []

    def factory(config: BedrockConfig, creds: BedrockCredentials) -> BedrockAdapter:
        assert (
            creds.secret_access_key is not None
            and creds.secret_access_key.get_secret_value() == "s" * 40
        )
        configs.append(config)
        return BedrockAdapter(config, creds, lambda: client)

    app.dependency_overrides[adapter_factory] = lambda: factory
    return Harness(
        app, {"Authorization": "Bearer " + key["secret"]}, client, configs, connection, settings
    )


async def test_official_sdk_text_and_tools(inference: Harness) -> None:
    async with AsyncOpenAI(
        api_key=inference.headers["Authorization"].removeprefix("Bearer "),
        base_url="http://gateway/g/catalog-test/v1",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.ASGITransport(app=inference.app)),
    ) as sdk:
        raw = await sdk.chat.completions.with_raw_response.create(
            model="fast",
            messages=[{"role": "user", "content": "Hello"}],
            max_completion_tokens=32,
            temperature=0.5,
            top_p=0.9,
            stop="END",
            user="private-user",
            metadata={"private": "not forwarded"},
            extra_body={"byok": {"bedrock": {"timeout_ms": 1000}}},
        )
        result = raw.parse()
        assert result.choices[0].message.content == "Hello" and result.model == "fast"
        assert result.usage is not None and result.usage.total_tokens == 5
        assert raw.headers["x-request-id"].startswith("req_")
        assert raw.headers["cache-control"] == "no-store"
        args = inference.sdk_client.converse.call_args.kwargs
        assert args["modelId"] == "amazon.nova-pro-v1:0" and inference.configs[0].timeout_ms == 1000
        assert args["inferenceConfig"] == {
            "maxTokens": 32,
            "temperature": 0.5,
            "topP": 0.9,
            "stopSequences": ["END"],
        }
        assert "private-user" not in str(args) and "not forwarded" not in str(args)
        inference.sdk_client.converse.return_value = {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "call-1",
                                "name": "weather",
                                "input": {"city": "Chennai"},
                            }
                        }
                    ]
                }
            },
            "stopReason": "tool_use",
        }
        tool = await sdk.chat.completions.create(
            model="fast",
            messages=[{"role": "user", "content": "Weather?"}],
            tools=[
                {
                    "type": "function",
                    "function": {"name": "weather", "parameters": {"type": "object"}},
                }
            ],
            tool_choice={"type": "function", "function": {"name": "weather"}},
        )
        assert tool.choices[0].finish_reason == "tool_calls"
        calls = tool.choices[0].message.tool_calls
        assert calls and calls[0].type == "function"
        assert calls[0].function.arguments == '{"city":"Chennai"}'
        assert inference.sdk_client.converse.call_args.kwargs["toolConfig"]["toolChoice"] == {
            "tool": {"name": "weather"}
        }
        with pytest.raises(BadRequestError):
            await sdk.chat.completions.create(
                model="fast", messages=[{"role": "user", "content": "secret"}], stream=True
            )


@pytest.mark.parametrize(
    "payload,code",
    [
        ({"model": "missing"}, "model_not_found"),
        ({"stream": True}, "unsupported_parameter"),
        ({"response_format": {"type": "json_object"}}, "unsupported_capability"),
        ({"max_tokens": 5000}, "unsupported_capability"),
        ({"temperature": 1.5}, "invalid_request"),
        ({"max_tokens": 10, "max_completion_tokens": 10}, "invalid_request"),
        (
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "image_url", "image_url": {"url": "private"}}],
                    }
                ]
            },
            "invalid_request",
        ),
        ({"byok": {"bedrock": {"endpoint_url": "https://private.invalid"}}}, "invalid_request"),
    ],
)
async def test_preflight_no_provider_call(
    inference: Harness, payload: dict[str, Any], code: str
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=inference.app), base_url="http://gateway"
    ) as client:
        response = await client.post(
            "/g/catalog-test/v1/chat/completions",
            headers=inference.headers,
            json={
                "model": "fast",
                "messages": [{"role": "user", "content": "private-prompt"}],
                **payload,
            },
        )
        assert response.status_code in {400, 404}
        assert response.json()["error"]["code"] == code
        assert response.headers["x-request-id"].startswith("req_")
        assert "private" not in response.text
        assert not inference.configs and not inference.sdk_client.converse.called


@pytest.mark.parametrize(
    "provider_code,status,public_code",
    [
        ("authentication", 502, "provider_authentication_error"),
        ("timeout", 504, "provider_timeout"),
        ("throttled", 429, "provider_rate_limited"),
        ("unavailable", 503, "provider_unavailable"),
        ("configuration", 502, "provider_configuration_error"),
        ("provider_error", 502, "provider_error"),
    ],
)
async def test_safe_provider_errors(
    inference: Harness, provider_code: str, status: int, public_code: str
) -> None:
    inference.sdk_client.converse.side_effect = ProviderError(
        provider_code, "private AWS credentials and prompt"
    )
    async with AsyncClient(
        transport=ASGITransport(app=inference.app), base_url="http://gateway"
    ) as client:
        response = await client.post(
            "/g/catalog-test/v1/chat/completions",
            headers=inference.headers,
            json={"model": "fast", "messages": [{"role": "user", "content": "Hello"}]},
        )
        assert response.status_code == status
        assert response.json()["error"]["code"] == public_code and "private" not in response.text
        assert response.headers["x-request-id"] and inference.sdk_client.close.call_count == 1


async def test_auth_and_body_limits(inference: Harness) -> None:
    payload = {"model": "fast", "messages": [{"role": "user", "content": "Hello"}]}
    async with AsyncClient(
        transport=ASGITransport(app=inference.app), base_url="http://gateway"
    ) as client:
        response = await client.post("/g/catalog-test/v1/chat/completions", json=payload)
        assert response.status_code == 401 and response.json()["error"]["code"] == "invalid_api_key"
        assert response.headers["www-authenticate"] == "Bearer" and response.headers["x-request-id"]
        response = await client.post(
            "/g/foreign/v1/chat/completions", headers=inference.headers, json=payload
        )
        assert response.status_code == 401
        large = await client.post("/g/catalog-test/v1/chat/completions", content=b"x" * 1048577)
        assert large.status_code == 413 and large.json()["error"]["code"] == "payload_too_large"

        async def chunks() -> AsyncIterator[bytes]:
            yield b"x" * 600000
            yield b"x" * 600000

        chunked = await client.post("/g/catalog-test/v1/chat/completions", content=chunks())
        assert chunked.status_code == 413
        bad = await client.post("/g/catalog-test/v1/chat/completions", content=b'{"private":')
        assert bad.status_code == 400 and "private" not in bad.text
    async with AsyncOpenAI(
        api_key="invalid",
        base_url="http://gateway/g/catalog-test/v1",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.ASGITransport(app=inference.app)),
    ) as sdk:
        with pytest.raises(AuthenticationError):
            await sdk.chat.completions.create(
                model="fast", messages=[{"role": "user", "content": "Hello"}]
            )
    assert not inference.sdk_client.converse.called


async def test_deadline_and_disconnect_cancel_operation() -> None:
    config = BedrockConfig(model_id="amazon.nova-lite-v1:0")
    adapter = BedrockAdapter(config, BedrockCredentials(mode="default_chain"))
    cancelled = asyncio.Event()

    async def pending(payload: ChatRequest) -> ChatResponse:
        try:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")
        finally:
            cancelled.set()

    adapter.chat = AsyncMock(side_effect=pending)  # type: ignore[method-assign]
    request_payload = ChatRequest(model="fast", messages=[Message(role="user", content="Hello")])

    async def connected() -> dict[str, Any]:
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    request = Request({"type": "http"}, receive=connected)
    with pytest.raises(GatewayError) as failure:
        await invoke(request, adapter, request_payload, 0.01)
    assert failure.value.code == "provider_timeout" and cancelled.is_set()
    cancelled.clear()

    async def disconnect() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    with pytest.raises(GatewayError) as failure:
        await invoke(Request({"type": "http"}, receive=disconnect), adapter, request_payload, 10)
    assert failure.value.code == "client_disconnected" and cancelled.is_set()


def test_operator_approvals_rechecked_at_inference() -> None:
    # Test encrypted credentials directly, independent of connection test status.
    settings = Settings(provider_master_key=base64.b64encode(os.urandom(32)).decode())
    assert settings.provider_master_key is not None
    organization, gateway, provider = uuid4(), uuid4(), uuid4()
    envelope = EnvelopeCipher(settings.provider_master_key.get_secret_value()).encrypt(
        BedrockCredentials(mode="default_chain").secret_json(),
        aad=f"bedrock:{organization}:{gateway}:{provider}".encode(),
    )
    with pytest.raises(GatewayError) as error:
        decrypt_credentials(
            settings,
            organization_id=organization,
            gateway_id=gateway,
            provider_id=provider,
            envelope=envelope,
        )
    assert error.value.code == "provider_credentials_unavailable"


@pytest.mark.parametrize(
    "reason,finish",
    [
        ("end_turn", "stop"),
        ("stop_sequence", "stop"),
        ("max_tokens", "length"),
        ("model_context_window_exceeded", "length"),
        ("content_filtered", "content_filter"),
    ],
)
def test_finish_reason_mapping(reason: str, finish: str) -> None:
    response = completion_response(
        ChatResponse(model="private-provider-id", content="Hello", stop_reason=reason), "fast"
    )
    assert response["model"] == "fast"
    assert response["choices"] == [
        {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": None if finish == "content_filter" else "Hello",
            },
            "finish_reason": finish,
            "logprobs": None,
        }
    ]


@pytest.mark.parametrize("reason", ["malformed_model_output", "malformed_tool_use"])
def test_invalid_provider_output(reason: str) -> None:
    with pytest.raises(GatewayError) as error:
        completion_response(
            ChatResponse(model="private-provider-id", content="private-output", stop_reason=reason),
            "fast",
        )
    assert error.value.code == "provider_invalid_response"


async def test_inference_scope_and_gateway_state(
    inference: Harness,
    database_session: AsyncSession,
    session_store: SessionStore,
    tenant_data: tuple[list[User], list[Organization]],
) -> None:
    users, orgs = tenant_data
    base = f"/api/gateways/{inference.connection.gateway_id}"
    async with (
        authenticated_client(database_session, session_store, users[0], orgs[0]) as control,
        AsyncClient(transport=ASGITransport(app=inference.app), base_url="http://gateway") as data,
    ):
        key = (
            await control.post(
                base + "/keys", json={"name": "Models only", "scopes": ["models:read"]}
            )
        ).json()
        payload = {"model": "fast", "messages": [{"role": "user", "content": "Hello"}]}
        url = "/g/catalog-test/v1/chat/completions"
        denied = await data.post(
            url, json=payload, headers={"Authorization": "Bearer " + key["secret"]}
        )
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "insufficient_scope"
        assert (await control.patch(base, json={"status": "disabled"})).status_code == 200
        assert (await data.post(url, json=payload, headers=inference.headers)).status_code == 401
        assert not inference.sdk_client.converse.called


async def test_guardrail_output_and_unexpected_errors_are_private(inference: Harness) -> None:
    inference.sdk_client.converse.return_value = {
        "output": {"message": {"content": [{"text": "private-blocked"}]}},
        "stopReason": "guardrail_intervened",
    }
    async with AsyncClient(
        transport=ASGITransport(app=inference.app), base_url="http://gateway"
    ) as client:
        payload = {"model": "fast", "messages": [{"role": "user", "content": "Hello"}]}
        response = await client.post(
            "/g/catalog-test/v1/chat/completions", json=payload, headers=inference.headers
        )
        assert response.status_code == 200 and "private-blocked" not in response.text
        assert response.json()["choices"][0]["finish_reason"] == "content_filter"
        assert response.json()["choices"][0]["message"]["content"] is None

        def broken(config: BedrockConfig, credentials: BedrockCredentials) -> BedrockAdapter:
            raise RuntimeError("private-server-details")

        inference.app.dependency_overrides[adapter_factory] = lambda: broken
        error = await client.post(
            "/g/catalog-test/v1/chat/completions", json=payload, headers=inference.headers
        )
        assert error.status_code == 500 and error.json()["error"]["code"] == "internal_error"
        assert "private" not in error.text and error.headers["x-request-id"]

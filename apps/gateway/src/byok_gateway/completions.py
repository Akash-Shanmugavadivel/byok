import asyncio
import json
import time
from collections.abc import Callable
from typing import Annotated
from uuid import UUID, uuid4

from byok_auth.encryption import EncryptionUnavailable, EnvelopeCipher
from byok_bedrock import BedrockAdapter
from byok_config import Settings
from byok_contracts.bedrock import BedrockConfig, BedrockCredentials
from byok_contracts.completions import CompletionRequest
from byok_database import Gateway
from byok_database.model_repository import (
    ModelUnavailableError,
    UnsupportedModelCapability,
    resolve_alias,
)
from byok_provider_core.errors import ProviderError
from byok_provider_core.protocol import ProviderAdapter
from byok_provider_core.types import ChatRequest, ChatResponse
from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from byok_gateway.http_boundary import GatewayError
from byok_gateway.key_auth import authenticate, bearer, get_session

router = APIRouter(prefix="/g/{gateway_slug}/v1", tags=["chat completions"])
AdapterFactory = Callable[[BedrockConfig, BedrockCredentials], ProviderAdapter]


def adapter_factory() -> AdapterFactory:
    return BedrockAdapter


def decrypt_credentials(
    settings: Settings,
    *,
    organization_id: UUID,
    gateway_id: UUID,
    provider_id: UUID,
    envelope: bytes,
) -> BedrockCredentials:
    master = settings.provider_master_key
    try:
        cipher = EnvelopeCipher(master.get_secret_value() if master else None)
        credentials = BedrockCredentials.model_validate_json(
            cipher.decrypt(
                envelope, aad=f"bedrock:{organization_id}:{gateway_id}:{provider_id}".encode()
            )
        )
    except (EncryptionUnavailable, ValueError):
        raise GatewayError(
            503,
            "provider_credentials_unavailable",
            "Provider credentials are unavailable",
            error_type="server_error",
        ) from None
    if (
        credentials.mode == "default_chain"
        and str(organization_id) not in settings.bedrock_default_chain_organizations
    ) or (
        credentials.mode == "assume_role"
        and credentials.role_arn
        not in settings.bedrock_role_arns_by_organization.get(str(organization_id), [])
    ):
        raise GatewayError(
            503,
            "provider_credentials_unavailable",
            "Provider credential mode is not enabled",
            error_type="server_error",
        )
    return credentials


async def invoke(
    request: Request, adapter: ProviderAdapter, payload: ChatRequest, timeout_seconds: float
) -> ChatResponse:
    async def disconnected() -> None:
        while True:
            if (await request.receive())["type"] == "http.disconnect":
                return

    operation = asyncio.create_task(adapter.chat(payload))
    disconnect = asyncio.create_task(disconnected())
    try:
        async with asyncio.timeout(timeout_seconds):
            done, _ = await asyncio.wait(
                {operation, disconnect}, return_when=asyncio.FIRST_COMPLETED
            )
            if disconnect in done:
                raise GatewayError(499, "client_disconnected", "Client disconnected")
            return await operation
    except TimeoutError:
        raise GatewayError(
            504, "provider_timeout", "Provider request timed out", error_type="server_error"
        ) from None
    finally:
        for task in (operation, disconnect):
            if not task.done():
                task.cancel()
        await asyncio.gather(operation, disconnect, return_exceptions=True)


def completion_response(result: ChatResponse, alias: str) -> dict[str, object]:
    if result.stop_reason in {"malformed_model_output", "malformed_tool_use"}:
        raise GatewayError(
            502,
            "provider_invalid_response",
            "Provider returned an invalid completion",
            error_type="server_error",
        )
    filtered = result.guardrail_intervened or result.stop_reason in {
        "content_filtered",
        "guardrail_intervened",
    }
    reason = (
        "content_filter"
        if filtered
        else "tool_calls"
        if result.tool_calls
        else "length"
        if result.stop_reason in {"max_tokens", "model_context_window_exceeded"}
        else "stop"
    )
    message: dict[str, object] = {
        "role": "assistant",
        "content": None if filtered else result.content or None,
    }
    if result.tool_calls and not filtered:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, separators=(",", ":")),
                },
            }
            for call in result.tool_calls
        ]
    return {
        "id": "chatcmpl-" + uuid4().hex,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": alias,
        "choices": [{"index": 0, "message": message, "finish_reason": reason, "logprobs": None}],
        "usage": {
            "prompt_tokens": result.usage.input_tokens,
            "completion_tokens": result.usage.output_tokens,
            "total_tokens": result.usage.total_tokens,
        },
    }


@router.post("/chat/completions")
async def chat_completions(
    gateway_slug: str,
    payload: CompletionRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    factory: Annotated[AdapterFactory, Depends(adapter_factory)],
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    identity = await authenticate(session, gateway_slug, credentials, "inference:read")
    organization_id = UUID(identity.organization_id)
    gateway = await session.scalar(
        select(Gateway).where(
            Gateway.slug == gateway_slug, Gateway.organization_id == organization_id
        )
    )
    if gateway is None:
        raise GatewayError(404, "model_not_found", "Model alias is unavailable", param="model")
    if payload.stream:
        raise GatewayError(
            400, "unsupported_parameter", "Streaming is available in F13", param="stream"
        )
    normalized = payload.to_provider()
    required = (
        frozenset({"json"})
        if payload.response_format and payload.response_format.type != "text"
        else frozenset()
    )
    try:
        resolved = await resolve_alias(
            session,
            organization_id=organization_id,
            gateway_id=gateway.id,
            request=normalized,
            required=required,
        )
    except ModelUnavailableError:
        raise GatewayError(
            404, "model_not_found", "Model alias is unavailable", param="model"
        ) from None
    except UnsupportedModelCapability:
        raise GatewayError(
            400,
            "unsupported_capability",
            "Requested capability or token limit is unsupported",
            param="model",
        ) from None
    settings: Settings = request.app.state.settings
    config = resolved.config
    timeout = min(gateway.timeout_ms, config.timeout_ms, payload.byok.bedrock.timeout_ms or 120000)
    config = config.model_copy(update={"timeout_ms": timeout})
    provider_credentials = decrypt_credentials(
        settings,
        organization_id=organization_id,
        gateway_id=gateway.id,
        provider_id=resolved.connection.id,
        envelope=resolved.connection.credentials_envelope,
    )
    # Release the read transaction/connection before the potentially slow provider request.
    await session.commit()
    try:
        result = await invoke(
            request, factory(config, provider_credentials), normalized, timeout / 1000
        )
    except ProviderError as exc:
        status, code = {
            "timeout": (504, "provider_timeout"),
            "throttled": (429, "provider_rate_limited"),
            "unavailable": (503, "provider_unavailable"),
            "authentication": (502, "provider_authentication_error"),
            "configuration": (502, "provider_configuration_error"),
        }.get(exc.code, (502, "provider_error"))
        raise GatewayError(
            status, code, "Upstream provider request failed", error_type="server_error"
        ) from None
    return completion_response(result, payload.model)

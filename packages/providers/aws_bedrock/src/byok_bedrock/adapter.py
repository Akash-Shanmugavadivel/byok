import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from typing import Any

from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    PartialCredentialsError,
    ReadTimeoutError,
)
from byok_contracts.bedrock import BedrockConfig, BedrockCredentials
from byok_provider_core.errors import ProviderError
from byok_provider_core.types import ChatChunk, ChatRequest, ChatResponse, ToolCall, Usage

from byok_bedrock.clients import make_client


async def close_resource(resource: Any) -> None:
    if resource is not None:
        # Cleanup must not replace a normalized upstream error with raw SDK diagnostics.
        with suppress(Exception):
            await asyncio.to_thread(resource.close)


async def acquire_client(factory: Callable[[], Any]) -> Any:
    pending = asyncio.create_task(asyncio.to_thread(factory))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        # A worker thread cannot be killed. Close a client created after cancellation as well.
        def close_late(task: asyncio.Task[Any]) -> None:
            if not task.cancelled():
                try:
                    client = task.result()
                except Exception:
                    return
                asyncio.create_task(close_resource(client))

        pending.add_done_callback(close_late)
        raise


def classify_error(error: Exception | str) -> ProviderError:
    if isinstance(error, ProviderError):
        return error
    if isinstance(error, (NoCredentialsError, PartialCredentialsError)):
        return ProviderError("authentication", "AWS credentials are missing or incomplete")
    if isinstance(error, (ReadTimeoutError, ConnectTimeoutError)):
        return ProviderError("timeout", "AWS request timed out", retryable=True)
    if isinstance(error, EndpointConnectionError):
        return ProviderError("unavailable", "AWS runtime is unreachable", retryable=True)
    code = (
        error.response.get("Error", {}).get("Code", "")
        if isinstance(error, ClientError)
        else error
        if isinstance(error, str)
        else ""
    )
    lowered = code.lower()
    if lowered in {
        "accessdeniedexception",
        "accessdenied",
        "invalidaccesskeyid",
        "invalidsignatureexception",
        "unrecognizedclientexception",
        "expiredtokenexception",
        "invalidclienttokenid",
        "signaturedoesnotmatch",
        "expiredtoken",
    }:
        return ProviderError(
            "authentication", "Check AWS credentials, model access, and IAM permissions"
        )
    if "throttl" in lowered:
        return ProviderError("throttled", "AWS throttled the request; retry later", retryable=True)
    if "timeout" in lowered:
        return ProviderError("timeout", "AWS model request timed out", retryable=True)
    if lowered in {"validationexception", "resourcenotfoundexception"}:
        return ProviderError(
            "configuration", "Check the model ID, region, and supported model features"
        )
    if lowered in {
        "internalserverexception",
        "serviceunavailableexception",
        "modelnotreadyexception",
        "modelstreamerrorexception",
        "modelerrorexception",
    }:
        return ProviderError("unavailable", "AWS model is temporarily unavailable", retryable=True)
    return ProviderError("provider_error", "AWS request failed; inspect server configuration")


def normalized_usage(value: dict[str, Any]) -> Usage:
    return Usage(
        input_tokens=value.get("inputTokens", 0),
        output_tokens=value.get("outputTokens", 0),
        total_tokens=value.get(
            "totalTokens", value.get("inputTokens", 0) + value.get("outputTokens", 0)
        ),
        cache_read_input_tokens=value.get("cacheReadInputTokens", 0),
        cache_write_input_tokens=value.get("cacheWriteInputTokens", 0),
    )


def bedrock_request(request: ChatRequest, config: BedrockConfig) -> dict[str, Any]:
    system = []
    messages: list[dict[str, Any]] = []
    for message in request.messages:
        if message.role == "system":
            system.append({"text": message.content})
            continue
        content: list[dict[str, Any]] = []
        if message.role == "tool":
            content.append(
                {
                    "toolResult": {
                        "toolUseId": message.tool_call_id,
                        "content": [{"text": message.content}],
                    }
                }
            )
        else:
            if message.content:
                content.append({"text": message.content})
            content.extend(
                {"toolUse": {"toolUseId": tool.id, "name": tool.name, "input": tool.arguments}}
                for tool in message.tool_calls
            )
        if not content:
            raise ProviderError("configuration", "Messages must contain text or tool content")
        role = "user" if message.role == "tool" else message.role
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"].extend(content)
        else:
            messages.append({"role": role, "content": content})
    inference: dict[str, Any] = {"maxTokens": request.max_tokens}
    if request.temperature is not None:
        inference["temperature"] = request.temperature
    if request.top_p is not None:
        inference["topP"] = request.top_p
    if request.stop:
        inference["stopSequences"] = request.stop
    result: dict[str, Any] = {
        "modelId": config.model_id,
        "messages": messages,
        "inferenceConfig": inference,
    }
    if system:
        result["system"] = system
    if request.tools:
        choice = (
            {"any": {}}
            if request.tool_choice == "required"
            else {"tool": {"name": request.tool_choice}}
            if request.tool_choice not in {None, "auto"}
            else {"auto": {}}
        )
        result["toolConfig"] = {
            "tools": [
                {
                    "toolSpec": {
                        "name": tool.name,
                        **({"description": tool.description} if tool.description else {}),
                        "inputSchema": {"json": tool.parameters},
                    }
                }
                for tool in request.tools
            ],
            "toolChoice": choice,
        }
    if config.guardrail:
        result["guardrailConfig"] = {
            "guardrailIdentifier": config.guardrail.identifier,
            "guardrailVersion": config.guardrail.version,
            "trace": "disabled",
        }
    return result


class BedrockAdapter:
    def __init__(
        self,
        config: BedrockConfig,
        credentials: BedrockCredentials,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.config = config
        self.credentials = credentials
        self.client_factory = client_factory or (lambda: make_client(config, credentials))

    async def chat(self, request: ChatRequest) -> ChatResponse:
        client = None
        try:
            args = bedrock_request(request, self.config)
            client = await acquire_client(self.client_factory)
            response = await asyncio.to_thread(client.converse, **args)
            blocks = response["output"]["message"]["content"]
            reason = response.get("stopReason")
            return ChatResponse(
                model=request.model,
                content="".join(block.get("text", "") for block in blocks),
                tool_calls=[
                    ToolCall(
                        id=block["toolUse"]["toolUseId"],
                        name=block["toolUse"]["name"],
                        arguments=block["toolUse"]["input"],
                    )
                    for block in blocks
                    if "toolUse" in block
                ],
                stop_reason=reason,
                usage=normalized_usage(response.get("usage", {})),
                guardrail_intervened=reason == "guardrail_intervened",
            )
        except Exception as exc:
            raise classify_error(exc) from None
        finally:
            await close_resource(client)

    async def chat_stream(self, request: ChatRequest) -> AsyncGenerator[ChatChunk, None]:
        client = stream = None
        try:
            args = bedrock_request(request, self.config)
            if self.config.guardrail:
                args["guardrailConfig"]["streamProcessingMode"] = "sync"
            client = await asyncio.to_thread(self.client_factory)
            response = await asyncio.to_thread(client.converse_stream, **args)
            stream = response["stream"]
            iterator = iter(stream)
            while (event := await asyncio.to_thread(next, iterator, None)) is not None:
                failure = next((key for key in event if key.endswith("Exception")), None)
                if failure:
                    raise classify_error(failure)
                if "contentBlockStart" in event:
                    block = event["contentBlockStart"]
                    tool = block.get("start", {}).get("toolUse")
                    if tool:
                        yield ChatChunk(
                            type="tool_start",
                            index=block["contentBlockIndex"],
                            tool_call_id=tool["toolUseId"],
                            tool_name=tool["name"],
                        )
                if "contentBlockDelta" in event:
                    block = event["contentBlockDelta"]
                    delta = block["delta"]
                    if "text" in delta:
                        yield ChatChunk(
                            type="text", index=block["contentBlockIndex"], text=delta["text"]
                        )
                    if "toolUse" in delta:
                        yield ChatChunk(
                            type="tool_delta",
                            index=block["contentBlockIndex"],
                            text=delta["toolUse"]["input"],
                        )
                if "messageStop" in event:
                    reason = event["messageStop"]["stopReason"]
                    yield ChatChunk(
                        type="stop",
                        stop_reason=reason,
                        guardrail_intervened=reason == "guardrail_intervened",
                    )
                if "metadata" in event:
                    yield ChatChunk(
                        type="usage", usage=normalized_usage(event["metadata"].get("usage", {}))
                    )
        except Exception as exc:
            raise classify_error(exc) from None
        finally:
            await close_resource(stream)
            await close_resource(client)

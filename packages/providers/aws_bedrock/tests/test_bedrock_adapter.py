import asyncio
import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from byok_bedrock import BedrockAdapter
from byok_bedrock.adapter import bedrock_request, classify_error
from byok_bedrock.clients import make_client
from byok_contracts.bedrock import BedrockConfig, BedrockCredentials, GuardrailConfig
from byok_provider_core.errors import ProviderError
from byok_provider_core.types import ChatRequest, Message, ToolCall, ToolDefinition

CONFIG = BedrockConfig(model_id="amazon.nova-lite-v1:0")
CREDENTIALS = BedrockCredentials(mode="static", access_key_id="A" * 20, secret_access_key="s" * 40)


async def test_cancellation_during_client_creation_closes_late_client() -> None:
    started, release, closed = threading.Event(), threading.Event(), threading.Event()
    client = Mock()
    client.close.side_effect = closed.set

    def delayed_factory() -> Mock:
        started.set()
        release.wait(2)
        return client

    task = asyncio.create_task(BedrockAdapter(CONFIG, CREDENTIALS, delayed_factory).chat(request()))
    try:
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert await asyncio.to_thread(closed.wait, 1)
    assert client.close.call_count == 1 and not client.converse.called


def request() -> ChatRequest:
    return ChatRequest(
        model="configured-alias",
        messages=[
            Message(role="system", content="Be helpful"),
            Message(role="user", content="Hello"),
        ],
        max_tokens=16,
    )


async def test_converse_uses_sdk_contract_and_normalizes_response() -> None:
    client = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        aws_access_key_id="A" * 20,
        aws_secret_access_key="s" * 40,
    )
    response = {
        "output": {
            "message": {
                "role": "assistant",
                "content": [
                    {"text": "Hello"},
                    {
                        "toolUse": {
                            "toolUseId": "call-1",
                            "name": "weather",
                            "input": {"city": "Chennai"},
                        }
                    },
                ],
            }
        },
        "stopReason": "tool_use",
        "usage": {"inputTokens": 4, "outputTokens": 5, "totalTokens": 9},
        "metrics": {"latencyMs": 10},
    }
    with Stubber(client) as stub:
        stub.add_response("converse", response, bedrock_request(request(), CONFIG))
        result = await BedrockAdapter(CONFIG, CREDENTIALS, lambda: client).chat(request())
    assert result.content == "Hello" and result.model == "configured-alias"
    assert result.tool_calls[0].arguments == {"city": "Chennai"}
    assert result.usage.total_tokens == 9 and result.stop_reason == "tool_use"


def test_tools_system_results_and_guardrail_conversion() -> None:
    config = BedrockConfig(
        model_id="model", guardrail=GuardrailConfig(identifier="guard-1", version="1")
    )
    payload = ChatRequest(
        model="alias",
        messages=[
            Message(role="system", content="System"),
            Message(
                role="assistant",
                tool_calls=[ToolCall(id="call", name="weather", arguments={"city": "X"})],
            ),
            Message(role="tool", tool_call_id="call", content="Sunny"),
        ],
        tools=[ToolDefinition(name="weather", description="Weather lookup")],
        tool_choice="required",
    )
    args = bedrock_request(payload, config)
    assert args["system"] == [{"text": "System"}]
    assert args["toolConfig"]["toolChoice"] == {"any": {}}
    assert args["messages"][1]["content"][0]["toolResult"]["toolUseId"] == "call"
    assert args["guardrailConfig"]["trace"] == "disabled"
    default_tool = ChatRequest(
        model="alias",
        messages=[Message(role="user", content="Hi")],
        tools=[ToolDefinition(name="weather")],
    )
    assert (
        "description"
        not in bedrock_request(default_tool, CONFIG)["toolConfig"]["tools"][0]["toolSpec"]
    )


class EventStream:
    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.events, self.closed = events, False

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.events)

    def close(self) -> None:
        self.closed = True


async def test_stream_text_tools_usage_and_cleanup() -> None:
    stream = EventStream(
        [
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Hi"}}},
            {
                "contentBlockStart": {
                    "contentBlockIndex": 1,
                    "start": {"toolUse": {"toolUseId": "call", "name": "weather"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 1,
                    "delta": {"toolUse": {"input": '{"city":"X"}'}},
                }
            },
            {"messageStop": {"stopReason": "guardrail_intervened"}},
            {"metadata": {"usage": {"inputTokens": 3, "outputTokens": 4, "totalTokens": 7}}},
        ]
    )
    client = Mock()
    client.converse_stream.return_value = {"stream": stream}
    chunks = [
        chunk
        async for chunk in BedrockAdapter(CONFIG, CREDENTIALS, lambda: client).chat_stream(
            request()
        )
    ]
    assert [chunk.type for chunk in chunks] == ["text", "tool_start", "tool_delta", "stop", "usage"]
    assert chunks[1].tool_call_id == "call" and chunks[2].text == '{"city":"X"}'
    assert chunks[3].guardrail_intervened and chunks[4].usage is not None
    assert chunks[4].usage.total_tokens == 7
    assert stream.closed and client.close.call_count == 1


async def test_midstream_error_and_consumer_cancellation_close_resources() -> None:
    for fail in (False, True):
        stream = EventStream(
            [
                {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "First"}}},
                {"throttlingException": {"message": "raw secret must not appear"}},
            ]
        )
        client = Mock()
        client.converse_stream.return_value = {"stream": stream}
        iterator = BedrockAdapter(CONFIG, CREDENTIALS, Mock(return_value=client)).chat_stream(
            request()
        )
        assert (await anext(iterator)).text == "First"
        if fail:
            with pytest.raises(ProviderError) as error:
                await anext(iterator)
            assert error.value.code == "throttled" and "raw secret" not in str(error.value)
        else:
            await iterator.aclose()
        assert stream.closed and client.close.call_count == 1


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("AccessDeniedException", "authentication"),
        ("AccessDenied", "authentication"),
        ("ThrottlingException", "throttled"),
        ("ValidationException", "configuration"),
        ("ModelTimeoutException", "timeout"),
        ("ServiceUnavailableException", "unavailable"),
    ],
)
def test_error_mapping_never_exposes_aws_message(code: str, expected: str) -> None:
    error = classify_error(
        ClientError({"Error": {"Code": code, "Message": "private-aws-secret"}}, "Converse")
    )
    assert error.code == expected and "private-aws-secret" not in str(error)


def test_role_client_uses_regional_endpoints_and_temporary_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock()
    session.get_available_regions.side_effect = lambda service, partition_name: (
        ["us-east-1"] if service == "bedrock" and partition_name == "aws" else []
    )
    sts, runtime = Mock(), Mock()
    sts.assume_role.return_value = {
        "Credentials": {
            "AccessKeyId": "temp-id",
            "SecretAccessKey": "temp-secret",
            "SessionToken": "temp-token",
        }
    }
    session.client.side_effect = [sts, runtime]
    monkeypatch.setattr("byok_bedrock.clients.boto3.Session", lambda: session)
    credentials = BedrockCredentials(
        mode="assume_role",
        role_arn="arn:aws:iam::123456789012:role/Bedrock",
        external_id="tenant-external",
    )
    assert make_client(CONFIG, credentials) is runtime
    assert sts.assume_role.call_args.kwargs["ExternalId"] == "tenant-external"
    args = session.client.call_args_list[1].kwargs
    assert args["endpoint_url"] == "https://bedrock-runtime.us-east-1.amazonaws.com"
    assert args["aws_session_token"] == "temp-token"
    assert args["config"].ignore_configured_endpoint_urls and args["config"].proxies == {}
    assert sts.close.call_count == 1


@pytest.mark.parametrize("region", ["us-east-1", "ap-south-1", "us-gov-west-1"])
def test_real_sdk_region_metadata_accepts_bedrock_regions(region: str) -> None:
    # Real SDK metadata and client construction, with static fake keys: no AWS requests.
    client = make_client(BedrockConfig(region=region, model_id=CONFIG.model_id), CREDENTIALS)
    try:
        assert client.meta.region_name == region
        assert client.meta.endpoint_url == f"https://bedrock-runtime.{region}.amazonaws.com"
    finally:
        client.close()


def test_unknown_region_is_rejected_before_client_creation(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Mock()
    session.get_available_regions.return_value = []
    monkeypatch.setattr("byok_bedrock.clients.boto3.Session", lambda: session)
    with pytest.raises(ProviderError) as error:
        make_client(BedrockConfig(region="xx-unknown-1", model_id=CONFIG.model_id), CREDENTIALS)
    assert error.value.code == "configuration" and not session.client.called

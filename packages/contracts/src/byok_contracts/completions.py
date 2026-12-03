"""The supported OpenAI Chat Completions wire contract (not the provider contract)."""

import json
from typing import Any, Literal

from byok_provider_core.types import ChatRequest, Message, ToolCall, ToolDefinition
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class TextPart(StrictModel):
    type: Literal["text"]
    text: str


class FunctionCall(StrictModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    arguments: str


class WireToolCall(StrictModel):
    id: str = Field(min_length=1, max_length=256)
    type: Literal["function"] = "function"
    function: FunctionCall


class WireMessage(StrictModel):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    content: str | list[TextPart] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=64)
    tool_calls: list[WireToolCall] = Field(default_factory=list, max_length=128)
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def valid_message(self) -> "WireMessage":
        if self.name is not None:
            raise ValueError("Named message participants are not supported")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("Only assistant messages may contain tool calls")
        if (self.role == "tool") != (self.tool_call_id is not None):
            raise ValueError("Tool messages require tool_call_id; other roles cannot set it")
        if self.content is None and not self.tool_calls:
            raise ValueError("A message needs text or tool calls")
        if not self.tool_calls and (
            not self.content
            or isinstance(self.content, list)
            and not any(part.text for part in self.content)
        ):
            raise ValueError("A message needs non-empty text or tool calls")
        return self


class FunctionDefinition(StrictModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    strict: Literal[False] | None = None


class WireTool(StrictModel):
    type: Literal["function"] = "function"
    function: FunctionDefinition


class FunctionName(StrictModel):
    name: str = Field(min_length=1, max_length=64)


class NamedToolChoice(StrictModel):
    type: Literal["function"]
    function: FunctionName


class ResponseFormat(StrictModel):
    type: Literal["text", "json_object", "json_schema"] = "text"
    json_schema: dict[str, Any] | None = None


class BedrockOptions(StrictModel):
    timeout_ms: int | None = Field(default=None, ge=1000, le=120000, strict=True)


class GatewayOptions(StrictModel):
    bedrock: BedrockOptions = Field(default_factory=BedrockOptions)


class CompletionRequest(StrictModel):
    model: str = Field(min_length=1, max_length=64)
    messages: list[WireMessage] = Field(min_length=1, max_length=256)
    temperature: float | None = Field(default=None, ge=0, le=1)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=65536, strict=True)
    max_completion_tokens: int | None = Field(default=None, ge=1, le=65536, strict=True)
    stop: str | list[str] | None = None
    tools: list[WireTool] = Field(default_factory=list, max_length=128)
    tool_choice: Literal["none", "auto", "required"] | NamedToolChoice | None = None
    response_format: ResponseFormat | None = None
    user: str | None = Field(default=None, max_length=256)
    metadata: dict[str, str] | None = Field(default=None, max_length=16)
    stream: bool = False
    n: Literal[1] = 1
    byok: GatewayOptions = Field(default_factory=GatewayOptions)

    @model_validator(mode="after")
    def valid_options(self) -> "CompletionRequest":
        if self.max_tokens is not None and self.max_completion_tokens is not None:
            raise ValueError("Use max_tokens or max_completion_tokens, not both")
        if self.metadata and any(len(k) > 64 or len(v) > 512 for k, v in self.metadata.items()):
            raise ValueError("Metadata keys/values exceed 64/512 characters")
        if (
            self.response_format
            and self.response_format.type == "text"
            and self.response_format.json_schema
        ):
            raise ValueError("Text response format cannot include a JSON schema")
        # Validate the normalized request before an adapter or credentials are accessed.
        self.to_provider()
        return self

    def to_provider(self) -> ChatRequest:
        messages = []
        pending: set[str] = set()
        seen: set[str] = set()
        for message in self.messages:
            if pending and message.role != "tool":
                raise ValueError("Tool calls require matching tool results before the next message")
            if message.role == "tool":
                if message.tool_call_id not in pending:
                    raise ValueError("Tool result must match an outstanding tool call")
                assert message.tool_call_id is not None
                pending.remove(message.tool_call_id)
            content = message.content
            text = (
                content
                if isinstance(content, str)
                else "".join(part.text for part in content or [])
            )
            calls = []
            for call in message.tool_calls:
                if call.id in seen:
                    raise ValueError("Tool call IDs must be unique")
                seen.add(call.id)
                pending.add(call.id)
                try:
                    arguments = json.loads(call.function.arguments)
                except (ValueError, RecursionError):
                    raise ValueError("Tool-call arguments must be a JSON object") from None
                if not isinstance(arguments, dict):
                    raise ValueError("Tool-call arguments must be a JSON object")
                calls.append(ToolCall(id=call.id, name=call.function.name, arguments=arguments))
            messages.append(
                Message(
                    role="system" if message.role == "developer" else message.role,
                    content=text,
                    tool_calls=calls,
                    tool_call_id=message.tool_call_id,
                )
            )
        if pending:
            raise ValueError("Tool calls require matching tool results")
        choice = self.tool_choice
        tools = [
            ToolDefinition(
                name=tool.function.name,
                description=tool.function.description,
                parameters=tool.function.parameters,
            )
            for tool in self.tools
        ]
        names = {tool.name for tool in tools}
        if isinstance(choice, NamedToolChoice):
            chosen: str | None = choice.function.name
        else:
            chosen = choice
        if chosen not in {None, "none"} and not tools:
            raise ValueError("tool_choice requires tools")
        if chosen not in {None, "none", "auto", "required"} and chosen not in names:
            raise ValueError("Named tool choice must match a declared function")
        stop = [self.stop] if isinstance(self.stop, str) else self.stop or []
        if any(not value for value in stop):
            raise ValueError("Stop sequences must not be empty")
        return ChatRequest(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            top_p=self.top_p,
            max_tokens=self.max_completion_tokens or self.max_tokens or 512,
            stop=stop,
            tools=[] if chosen == "none" else tools,
            tool_choice=None if chosen == "none" else chosen,
        )

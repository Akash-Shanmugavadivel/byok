import pytest
from byok_contracts.completions import CompletionRequest
from pydantic import ValidationError


def test_text_parts_developer_and_tool_history() -> None:
    payload = CompletionRequest.model_validate(
        {
            "model": "fast",
            "messages": [
                {"role": "developer", "content": "Be helpful"},
                {"role": "user", "content": [{"type": "text", "text": "Hello"}]},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": '{"city":"Chennai"}'},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call-1", "content": "Sunny"},
            ],
            "tools": [{"type": "function", "function": {"name": "lookup"}}],
            "tool_choice": "none",
        }
    )
    normalized = payload.to_provider()
    assert normalized.messages[0].role == "system"
    assert normalized.messages[1].content == "Hello"
    assert normalized.messages[2].tool_calls[0].arguments == {"city": "Chennai"}
    assert normalized.messages[3].tool_call_id == "call-1"
    assert normalized.tools == [] and normalized.tool_choice is None


@pytest.mark.parametrize(
    "messages",
    [
        [{"role": "user", "content": ""}],
        [{"role": "tool", "tool_call_id": "missing", "content": "orphan"}],
        [
            {
                "role": "assistant",
                "tool_calls": [{"id": "c", "function": {"name": "f", "arguments": "{}"}}],
            }
        ],
        [
            {
                "role": "assistant",
                "tool_calls": [{"id": "c", "function": {"name": "f", "arguments": "[]"}}],
            },
            {"role": "tool", "tool_call_id": "c", "content": "result"},
        ],
    ],
)
def test_invalid_messages(messages: list[dict[str, object]]) -> None:
    with pytest.raises(ValidationError):
        CompletionRequest.model_validate({"model": "fast", "messages": messages})

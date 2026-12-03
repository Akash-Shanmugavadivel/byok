# F09 — AWS Bedrock adapter

Implemented on `feature/f09-aws-bedrock-provider`; F05 connection management builds on this branch.
Other provider adapters remain deferred. Shared credential/configuration and encryption contracts
are included here as the foundation for F05.

## Adapter contract

`byok_bedrock.BedrockAdapter(config, credentials)` implements the shared `ProviderAdapter` protocol.
It uses Boto3's `bedrock-runtime` client with Converse and ConverseStream. It always targets the
model or inference-profile ID in the connection configuration; the request's model field is a
client-facing identifier carried into normalized responses.

- Text/system messages, token/temperature/top-p/stop settings, tools, tool choices, and tool results.
- Responses normalize text, tool calls, usage (including cache token counters), and stop reasons.
  Stop reasons retain AWS's values, such as `end_turn`, `tool_use`, and `guardrail_intervened`.
- Streaming yields typed `text`, `tool_start`, `tool_delta`, `stop`, and `usage` chunks.
  Tool JSON argument fragments are emitted as strings for the caller to assemble.
- Guardrail identifiers/versions pass through to AWS; intervention is exposed as a boolean.
  Raw guardrail traces are disabled because they may contain sensitive prompt data. Streaming
  requests use synchronous AWS guardrail processing. Generic gateway guardrails are later features.
- Tools are described and returned, never executed by this adapter. Tool support depends on the model.
- Unsupported multimodal/structured-output request fields are rejected by the common schema.

SDK operations run in worker threads so the FastAPI event loop remains responsive. Each stream
pull consumes at most one upstream event; there is no unbounded buffering queue. Iterator closure,
cancellation, and upstream failures close the SDK stream/client. SDK connect/read timeouts are
bounded; they are not an end-to-end routing deadline. SDK automatic retries are disabled.
Fallback and request-wide resilience belong to F15. Consumers stopping early should close the
async generator (for example, using `contextlib.aclosing`).
An in-flight blocking SDK call may take until its socket timeout to finish after task
cancellation; closing the client does not recall model work already accepted by AWS.

## AWS credentials and endpoints

Credential modes are supplied access-key credentials (including optional session token), the
AWS SDK default chain, and STS AssumeRole using the server's credential chain. AssumeRole uses
15-minute temporary credentials, acquired for each client, so they are not stored as long-lived
provider secrets. ECS/task roles, instance roles, environment credentials, and configured profiles
can be sources for the SDK chain. Hosted applications can therefore avoid stored AWS access keys.

For management APIs, default-chain and role access require explicit **per-organization** operator
approval (see F05). The adapter itself is an internal, trusted-code interface, not an authorization
boundary. There is no public chat-completions route yet: F11/F12 will connect model routing and
inference to this adapter. The current `/models` data-plane route remains an empty F04 placeholder.

Regions must appear in the installed SDK's Bedrock regional catalog. AWS, GovCloud, and China
partitions use their official regional HTTPS endpoints. Arbitrary endpoint URLs, proxy overrides,
and configured endpoint overrides are not accepted. AssumeRole's ARN partition must match the
region. SDK debug loggers are held at WARNING to avoid credential/prompt-bearing SDK traces.

Errors normalize to `authentication`, `configuration`, `throttled`, `timeout`, `unavailable`, or
`provider_error`, with a retryable flag. Raw AWS error messages, credentials, and HTTP payloads
are not returned. A retryable streaming error does not automatically replay output.

## Verification

```powershell
uv sync --all-packages --all-groups --frozen
uv run pytest packages/providers/aws_bedrock/tests packages/auth/tests/test_encryption.py packages/contracts/tests/test_bedrock_contracts.py
uv run mypy apps packages
```

Tests use a Boto3 Stubber and fake streams/STS clients: text/tool responses, system/tool-result
conversion, usage, guardrails, stream errors, early closure, safe error classification, and regional
role/client configuration. They make no real AWS calls. A live validation requires your AWS
account, permitted model/profile, and explicit manual connection test. Model availability and
IAM permissions have not been verified against a live account in this implementation session.

AWS references: [Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html),
[ConverseStream](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_ConverseStream.html),
[Converse guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-use-converse-api.html).

Learning point: adapters translate provider protocols into common messages and events. They
should not own organization permissions, credential storage, routing, or application tool execution.

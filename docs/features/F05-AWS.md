# F05 — AWS Bedrock connection management

Implemented on `feature/f05-aws-bedrock-connections`, based on the F09 adapter branch.
Only `aws_bedrock` connections are accepted. OpenAI, Azure, Anthropic, and GCP remain deferred.
See [F09 adapter details](F09-AWS.md) for Converse/ConverseStream, tools, usage, errors, and limits.

## Configure encryption before saving credentials

Provider credentials use envelope encryption: each record has a random AES-256 data key;
that key is wrapped by the operator's AES-256 master key. AES-GCM authenticates both layers
using organization, gateway, and connection IDs as associated data. Moving ciphertext to a
different tenant/record or changing its bytes fails authentication. Read/list APIs never return
plaintext secrets, encrypted blobs, AWS access key IDs, session tokens, or external IDs.

Set `BYOK_PROVIDER_MASTER_KEY` to a base64-encoded random 32-byte key. Generate it **once**,
store it securely, and reuse it for subsequent starts. For a local PowerShell session:

```powershell
$env:BYOK_PROVIDER_MASTER_KEY = uv run python -c "import base64,secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
uv run --package byok-control-api uvicorn byok_control_api.main:app --reload --port 8001
```

The command captures the key without printing it. For persistent deployment inject a stable
key from a secret manager, or configure the ignored root `.env` locally. Keep a secure backup:
changing/losing the master key makes existing stored credentials unreadable. Automatic master-key
rotation, historical key versions, and KMS wrapping are future enhancements. Replacing a
connection's credentials encrypts fresh data under the currently configured master key.
Never put the key in frontend variables or commit it. Docker Compose reads the optional root
`.env` into the control API while retaining container-specific PostgreSQL/Redis settings.

Missing/wrong encryption configuration produces a safe `503`, without making an AWS call.
The rest of the application can start without an encryption key. Apply migration `20261203_0005`:

```powershell
uv sync --all-packages --all-groups --frozen
uv run alembic -c packages/database/alembic.ini upgrade head
uv run alembic -c packages/database/alembic.ini check
```

## Connection APIs

All routes require a dashboard session and `X-Organization-ID`; mutations also need the
session's `X-CSRF-Token`. Viewers read metadata; admins/owners configure, test, and delete.
Every lookup is scoped to both organization and gateway. Composite foreign keys enforce
gateway ownership in PostgreSQL. Unknown and foreign connection IDs return `404`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/gateways/{id}/providers` | Store an encrypted AWS connection; `201` |
| GET | `/api/gateways/{id}/providers` | List safe metadata; `limit` 1–100, `offset` >= 0 |
| GET | `/api/gateways/{id}/providers/{provider_id}` | Read safe metadata |
| PATCH | `/api/gateways/{id}/providers/{provider_id}` | Replace configuration/credentials, rename, enable/disable |
| DELETE | `/api/gateways/{id}/providers/{provider_id}` | Delete the connection and stored credential record; `204` |
| POST | `/api/gateways/{id}/providers/{provider_id}/test` | Explicit small model request; result stored in connection status |

Create example (substitute your actual AWS credentials, never commit them):

```json
{
  "provider_type": "aws_bedrock",
  "name": "Production Bedrock",
  "config": {
    "region": "us-east-1",
    "model_id": "MODEL_OR_INFERENCE_PROFILE_ID",
    "timeout_ms": 30000
  },
  "credentials": {
    "mode": "static",
    "access_key_id": "AWS_ACCESS_KEY_ID",
    "secret_access_key": "AWS_SECRET_ACCESS_KEY",
    "session_token": "OPTIONAL_TEMPORARY_SESSION_TOKEN"
  }
}
```

Omit `session_token` for non-session credentials. `config.guardrail` optionally accepts
`{identifier, version}`. Model/profile IDs must come from your permitted AWS account/region;
arbitrary endpoint URLs are not accepted. Supplied credentials are validated structurally and
encrypted, not automatically sent to AWS at creation time.

PATCH accepts `name`, complete replacement `config`, complete replacement `credentials`, and/or
`enabled`. Omitted credentials stay unchanged; they cannot be recovered through reads. Editing
configuration/credentials clears prior test results and returns an enabled connection to `pending`.
Disabled connections stay disabled until explicitly enabled. Archive blocks create/update/test,
but read/delete remain available for cleanup. Deletion removes the database record; it does
not claim secure erasure of backups/storage media.

Statuses describe the last explicit test, not continuous health monitoring:

- `pending`: saved or changed; not tested using the current configuration.
- `healthy`: the configured Converse probe succeeded.
- `invalid`: credentials/IAM/model configuration failed, or a configured guardrail blocked the probe.
- `degraded`: throttling, timeout, temporary runtime failure, or another normalized upstream failure.
- `disabled`: intentionally excluded; enable it before testing.

## Default-chain and AssumeRole modes

Server identity delegation is denied by default and approved **per organization**. Static supplied
credentials do not need these approvals. For default-chain mode configure:

```text
BYOK_BEDROCK_DEFAULT_CHAIN_ORGANIZATIONS='["ORGANIZATION_UUID"]'
```

Then send `credentials: {"mode":"default_chain"}`. The SDK can use the operator's ECS/task,
EC2 instance, environment, or profile identity without storing long-lived AWS access keys.

For an assumed role, configure the exact approved role for that organization:

```text
BYOK_BEDROCK_ROLE_ARNS_BY_ORGANIZATION='{"ORGANIZATION_UUID":["arn:aws:iam::123456789012:role/BedrockGateway"]}'
```

Use `credentials: {"mode":"assume_role","role_arn":"...","external_id":"..."}`. Omit
external ID only if your role's trust policy permits it. The source server identity needs
`sts:AssumeRole` on that role; the target trust policy must permit the source and should
restrict the expected external ID. The target role needs the Bedrock permissions below.
Role approvals do not carry over to other organizations. Configuration changes require restarting
the process because settings are cached. Approvals are rechecked before each connection test.

## Least-privilege IAM setup

For the chosen model, grant `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream`.
Use exact model/profile ARNs rather than `Resource: "*"`, for example after replacing placeholders:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
    "Resource": ["arn:aws:bedrock:REGION::foundation-model/MODEL_ID"]
  }]
}
```

Inference profiles/cross-region routing can require permissions for the profile plus every
destination model resource; follow your selected profile's AWS guidance. Guardrail configuration
also needs `bedrock:ApplyGuardrail` on the selected guardrail ARN. Confirm model access and any
required AWS/Marketplace terms in your own account. These steps do not require granting broad
AWS administrator permissions to the gateway.

## Manual testing and UI

In the dashboard select a gateway, then open **AWS Bedrock connections**. Add a connection,
replace credentials without revealing old values, edit its configuration, enable/disable, or delete.
Delete requires confirmation. The UI never saves secrets to localStorage; password fields are
cleared after successful saves. Server credential modes display the operator-approval requirement.

**Test connection** requires confirmation because it sends `Reply OK.` with `maxTokens=1` to
the configured model and can incur AWS charges. The response is `{success,status,code,message}`.
AWS error messages are sanitized; use code-guided advice without exposing credentials. No model
listing or permission-only API is treated as proof that model invocation works.

Automated tests use SDK stubs/fakes, make no live AWS calls, and incur no model charges. The UI
has been linted/type-checked and built. Live AWS connection validation still requires your actual
account, credentials/role, model/profile ID, and an explicit manual probe. No credentials were
provided for a real AWS validation during this implementation.

## Verification

Run the backend commands in the README with both test database/Redis environment variables set.
`test_bedrock_connections.py` covers credential replacement, safe reads, tenant and role/CSRF
boundaries, status changes, and organization-bound role approvals. Encryption tests detect
tampering/ciphertext movement; F09 SDK tests cover tools and streaming. The existing migration
roundtrip test now also applies/rolls back the provider table.

References: [AWS Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html),
[Converse streaming](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_ConverseStream.html),
[STS regional endpoints](https://docs.aws.amazon.com/us_en/IAM/latest/UserGuide/id_credentials_temp_enable-regions.html).

Learning point: encryption protects saved credentials, IAM limits what AWS permits, tenant checks
limit which connection a caller can manage, and the adapter translates model requests. These
are separate responsibilities. Other providers and the public chat endpoint remain later work.

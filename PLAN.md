# BYOK — Unified AI Gateway

## 1. Project objective

Build a multi-tenant AI gateway where a user can:

1. Create a named gateway and receive a stable base URL.
2. issue, rotate, scope, and revoke gateway API keys.
3. connect their own credentials for OpenAI, Azure OpenAI, Anthropic, AWS Bedrock, and Google Vertex AI.
4. route requests across providers and models using configurable policies.
5. enforce input and output guardrails.
6. inspect latency, token usage, cost, errors, routing decisions, and guardrail events.

The product should be usable through both a dashboard and APIs, while the inference API should be compatible with common OpenAI SDK usage.

Example result after gateway creation:

```text
Gateway name: production-support
Base URL:     https://api.byok.dev/g/production-support/v1
API key:      byok_live_<one-time-secret>
```

The client changes only its base URL and API key:

```ts
const client = new OpenAI({
  baseURL: "https://api.byok.dev/g/production-support/v1",
  apiKey: process.env.BYOK_API_KEY,
});
```

## 2. Scope decisions

### MVP

- Organizations, users, and gateways.
- Gateway URL generation using a globally unique slug.
- Gateway API key creation, one-time display, hashing, rotation, revocation, expiry, and scopes.
- Provider credential configuration and connection testing.
- Five provider adapters: OpenAI, Azure OpenAI, Anthropic, AWS Bedrock, and Google Vertex AI.
- OpenAI-compatible `POST /chat/completions`, including streaming.
- Model aliases, weighted routing, priority fallback, timeouts, retries, and circuit breakers.
- Input/output guardrail policies with block, redact, warn, or log-only actions.
- Request traces, metrics, structured logs, cost/token analytics, and a dashboard.
- Docker Compose local environment, CI, automated tests, and deployable containers.

### Post-MVP

- `/responses`, embeddings, image, audio, and batch APIs.
- Semantic caching, budget-aware routing, model quality scoring, and A/B experiments.
- SSO/RBAC, per-team budgets and quotas, audit export, webhooks, and billing.
- Managed secret stores/KMS, multi-region deployment, and Kubernetes/Helm.

Keeping these out of the MVP is important: a polished chat gateway with reliable streaming, security, guardrails, and observability is more impressive than many incomplete endpoint types.

## 3. Proposed architecture

```text
                       CONTROL PLANE
 Dashboard / CLI ---> Management API ---> PostgreSQL
                            |              (metadata, policies,
                            |               keys, audit events)
                            +-----------> Encrypted credential store

                         DATA PLANE
 OpenAI SDK ---> Gateway API ---> Auth / rate limit / quota
                                  ---> input guardrails
                                  ---> router + resilience
                                       | OpenAI
                                       | Azure OpenAI
                                       | Anthropic
                                       | AWS Bedrock
                                       | Google Vertex AI
                                  <--- normalized stream/result
                                  <--- output guardrails
                                  ---> usage + telemetry pipeline

 OpenTelemetry Collector ---> Prometheus / Tempo / Loki ---> Grafana
```

### Recommended implementation stack

- **Frontend:** Next.js, TypeScript, Tailwind CSS, and shadcn/ui.
- **Backend:** Python 3.12+, FastAPI, Pydantic v2, Uvicorn, and HTTPX.
- **AI/provider integration:** official provider SDKs behind the project's own adapter contract. LangChain/LlamaIndex integrations may be added later, but are not part of the latency-sensitive gateway core.
- **Python dependency management:** `uv` with a workspace/shared lockfile.
- **Frontend dependency management:** pnpm.
- **Database:** PostgreSQL with async SQLAlchemy 2 and Alembic migrations.
- **Fast state:** Redis for rate limits, circuit state, idempotency, and short-lived cache.
- **Telemetry:** OpenTelemetry SDK/Collector, Prometheus, Grafana, Tempo, and optional Loki.
- **Testing:** pytest, pytest-asyncio, Testcontainers for Python, Playwright, and k6.
- **Infrastructure:** Docker, Docker Compose, and GitHub Actions; deployable containers for the public demo.

Do not build the gateway as a thin wrapper around an AI framework if the goal is to demonstrate engineering depth. Provider SDKs may be used, but authentication, normalization, routing, guardrails, and telemetry should be first-class Python project code.

## 4. Repository layout

```text
apps/
  gateway/             # Python/FastAPI latency-sensitive inference data plane
  control_api/         # Python/FastAPI management and analytics API
  dashboard/           # Next.js administration and observability UI
packages/
  contracts/           # Pydantic schemas and generated OpenAPI client types
  provider_core/       # Python provider protocol and normalization
  providers/           # OpenAI, Azure, Anthropic, Bedrock, Vertex adapters
  router/              # selection, fallback, retry, circuit-breaker logic
  guardrails/          # policy engine and built-in rules
  auth/                # key generation, hashing, scopes, quotas
  telemetry/           # traces, metrics, log redaction, usage events
  database/            # SQLAlchemy models, repositories, Alembic migrations
infra/
  docker/              # local observability stack
  deployment/          # cloud manifests/IaC added after MVP
docs/
  architecture/
  api/
  runbooks/
```

## 5. Core domain model

| Entity | Important fields |
|---|---|
| Organization | id, name, plan, status |
| User / Membership | user_id, organization_id, role |
| Gateway | id, organization_id, name, slug, status, default_route_id |
| GatewayKey | id, gateway_id, prefix, secret_hash, scopes, expires_at, revoked_at, last_used_at |
| ProviderConnection | id, gateway_id, type, display_name, encrypted_credentials, region, status |
| ModelDeployment | id, connection_id, public_alias, provider_model, capabilities, enabled |
| Route | id, gateway_id, alias, strategy, timeout_ms, retry_policy |
| RouteTarget | route_id, deployment_id, priority, weight, health_state |
| GuardrailPolicy | id, gateway_id, stage, rules, action, version, enabled |
| RequestTrace | trace_id, gateway_id, key_id, model_alias, provider, latency, TTFT, tokens, cost, status |
| GuardrailEvent | trace_id, policy_id, rule, stage, action, safe metadata |
| AuditEvent | actor, action, resource, before/after metadata, timestamp |

Provider secrets must never be returned by read APIs. Encrypt them with envelope encryption; use a local development master key only for local runs and a cloud KMS/secret manager in production. Gateway API secrets should be generated with a cryptographic RNG, shown once, and stored only as an Argon2id or HMAC-SHA-256 digest with a non-secret lookup prefix.

## 6. API design

### Control plane

```text
POST   /api/gateways
GET    /api/gateways/:id
PATCH  /api/gateways/:id
DELETE /api/gateways/:id

POST   /api/gateways/:id/keys
GET    /api/gateways/:id/keys
POST   /api/gateways/:id/keys/:keyId/rotate
DELETE /api/gateways/:id/keys/:keyId

POST   /api/gateways/:id/providers
POST   /api/gateways/:id/providers/:providerId/test
PATCH  /api/gateways/:id/providers/:providerId
DELETE /api/gateways/:id/providers/:providerId

PUT    /api/gateways/:id/routes/:alias
PUT    /api/gateways/:id/guardrails
GET    /api/gateways/:id/analytics
GET    /api/gateways/:id/traces/:traceId
```

`POST /api/gateways` returns the immutable ID, unique slug, and ready-to-use base URL. `POST .../keys` returns the full secret exactly once.

### Data plane

```text
GET  /g/:gatewaySlug/v1/models
POST /g/:gatewaySlug/v1/chat/completions
GET  /health/live
GET  /health/ready
```

Support the important OpenAI request fields first: messages, model, temperature, top_p, max_tokens/max_completion_tokens, stop, tools, tool_choice, response format, user metadata, and stream. Preserve provider-specific options under a documented extension object instead of weakening the common contract.

Every response should include a request ID. Errors should use one normalized structure and distinguish authentication, validation, guardrail, rate-limit, provider, timeout, and internal failures.

## 7. Provider abstraction

Define an adapter contract rather than spreading provider branches through handlers:

```python
from collections.abc import AsyncIterator
from typing import Protocol


class ProviderAdapter(Protocol):
    async def validate_credentials(self, config: SecretConfig) -> ConnectionCheck: ...
    async def list_models(self, context: ProviderContext) -> list[ModelInfo]: ...
    async def chat(
        self, request: NormalizedChatRequest, context: ProviderContext
    ) -> NormalizedChatResponse: ...
    def chat_stream(
        self, request: NormalizedChatRequest, context: ProviderContext
    ) -> AsyncIterator[NormalizedChunk]: ...
    def classify_error(self, error: Exception) -> NormalizedProviderError: ...
    def estimate_cost(self, usage: NormalizedUsage, model: str) -> Money | None: ...
```

Provider-specific choices:

- **OpenAI:** API key and optional organization/project metadata.
- **Azure OpenAI:** endpoint, deployment name, API version, and either key or managed identity.
- **Anthropic:** native Messages API with conversion to/from the common chat schema.
- **AWS:** Bedrock Runtime Converse/ConverseStream, region, and IAM role/default credentials; avoid storing long-lived AWS keys in the hosted version when role assumption is available.
- **GCP:** Vertex AI through the Google Gen AI SDK/current supported API, project, location, and workload identity/service account.

Maintain a capability matrix because streaming, tool calls, JSON output, images, and token accounting differ by model. Reject unsupported combinations before calling a provider.

## 8. Routing and resilience

Routing pipeline:

1. Resolve the gateway and authenticate its API key.
2. Enforce key scope, quota, concurrency, and rate limit.
3. Validate and normalize the request.
4. Run input guardrails.
5. Resolve the public model alias to eligible targets.
6. Select by strategy: priority fallback initially; weighted random as the second strategy.
7. Call the adapter with an overall deadline.
8. Retry only transient, retry-safe failures with exponential backoff and jitter.
9. Update per-target circuit breaker state.
10. Normalize the result, run output guardrails, and emit usage/telemetry.

Never retry validation/authentication failures. Be conservative when retrying a streaming request after bytes have reached the client. Record the selected target and every fallback attempt on the trace.

## 9. Guardrails

Build a composable policy pipeline with versioned rules and four actions: `block`, `redact`, `warn`, and `log_only`.

### Input rules

- Request size, message count, and token estimate limits.
- Allow/deny regex and keyword rules.
- PII detection/redaction for email, phone, payment card, and configurable identifiers.
- Secret detection for common API key/token patterns.
- Prompt-injection heuristic with an optional classifier interface.
- Model/tool allowlists and JSON Schema validation.

### Output rules

- PII and secret leakage detection/redaction.
- Denied topic/toxicity classifier interface.
- Required JSON Schema validation.
- Maximum output and blocked phrase rules.
- Tool-call name and argument schema enforcement.

Deterministic rules should ship first because they are testable and cheap. Classifier-based rules should be pluggable and explicitly record their model, version, latency, and confidence. Do not log blocked prompt contents by default; store rule IDs, spans or hashes, and sanitized metadata.

Streaming output needs special treatment: buffer small chunks into sentences or a bounded window, scan before release, and document the latency/safety tradeoff. A strict policy may disable streaming or buffer the whole response.

## 10. Observability

### Metrics

- Request rate, success/error rate, p50/p95/p99 latency, and time-to-first-token.
- Provider/model/fallback/circuit-breaker counts.
- Input/output tokens and estimated cost.
- Guardrail matches and actions.
- Rate-limit/quota rejections and active streams.

Keep high-cardinality identifiers such as request IDs out of metric labels; put them in traces/logs.

### Traces

One end-to-end trace with spans for authentication, input guardrails, routing, each provider attempt, streaming first byte, output guardrails, and usage persistence. Propagate W3C trace context and return `x-request-id`.

### Logs and privacy

Use structured JSON logs with trace correlation. Redact authorization headers, gateway keys, provider credentials, prompts, and completions by default. Allow opt-in content logging with retention controls and a clear warning.

### Dashboard views

- Overview: traffic, error rate, latency, tokens, and estimated spend.
- Provider health: success, latency, throttles, and circuit state.
- Trace explorer: sanitized request lifecycle and fallback attempts.
- Guardrails: matched rule, stage, action, and trend.
- Keys: last used, usage, scope, expiry, and revoke action.

## 11. Security baseline

- TLS only; strict security headers and CORS policy.
- Separate dashboard identity/session auth from gateway API-key auth.
- Tenant ID included in every query boundary and tested for cross-tenant access.
- Constant-time digest comparison, key prefixes for lookup, and configurable expiration.
- Per-key token bucket rate limits and concurrency limits using atomic Redis operations.
- Envelope-encrypted provider secrets with rotation support.
- No secrets or raw prompt content in logs, traces, exceptions, or analytics events.
- SSRF-safe endpoint configuration: allow only supported HTTPS provider hosts or explicit admin allowlists.
- Dependency/container scanning, locked dependencies, non-root containers, and minimal runtime images.
- Immutable audit events for key, provider, route, and policy changes.
- Threat model covering credential theft, tenant escape, replay, quota bypass, prompt exfiltration, and denial of service.

## 12. Delivery plan

### Phase 0 — Design and foundation (2–3 days)

- Write architecture decision records for the common API, credential handling, and telemetry privacy.
- Initialize the monorepo, lint/typecheck/test commands, Dockerfiles, Compose, and CI.
- Define shared schemas, normalized errors, and database migrations.
- **Exit:** all services boot locally; CI validates a sample endpoint and migration.

### Phase 1 — Gateway and key lifecycle (3–4 days)

- Implement organization/gateway records and unique slug generation.
- Return a stable base URL on creation.
- Implement one-time gateway key issuance, authentication, scopes, expiry, rotation, revocation, and audit events.
- Add tenant-isolation and auth tests.
- **Exit:** create gateway → create key → call authenticated echo/mock inference URL.

### Phase 2 — Provider abstraction and first vertical slice (4–5 days)

- Implement normalized chat contracts and error types.
- Add OpenAI and Anthropic adapters with streaming.
- Configure/test provider credentials through the control API.
- Add model aliases and a mock provider for deterministic tests.
- **Exit:** the same OpenAI SDK call works through either provider without client code changes.

### Phase 3 — Remaining cloud providers (4–5 days)

- Implement Azure OpenAI, AWS Bedrock, and Google Vertex AI adapters.
- Add capability checks, connection health tests, tool-call conversion, token normalization, and adapter contract tests.
- **Exit:** five providers pass recorded/mock contract tests; at least two pass optional live smoke tests in CI or a manual demo.

### Phase 4 — Routing and reliability (3–4 days)

- Add priority fallback, weighted routing, timeouts, safe retries, and circuit breakers.
- Implement Redis-backed rate limits, quotas, concurrency, and idempotency where applicable.
- Test provider failure, timeout, throttle, stream interruption, and recovery scenarios.
- **Exit:** a forced primary failure visibly falls back to a secondary provider and is captured in one trace.

### Phase 5 — Guardrails (4–5 days)

- Build the versioned policy engine and deterministic input/output rules.
- Add PII/secret redaction, schemas, allowlists, block responses, and streaming scan modes.
- Add policy simulation/dry-run endpoint and adversarial test corpus.
- **Exit:** policies reliably block/redact both non-streaming and streaming examples without leaking sensitive content to telemetry.

### Phase 6 — Observability and cost (3–4 days)

- Instrument gateway spans, metrics, and structured logs.
- Deploy the local Collector/Grafana/Prometheus/Tempo/Loki stack.
- Add normalized usage and versioned model price data with `unknown` rather than fabricated costs.
- Build overview, provider health, trace, and guardrail views.
- **Exit:** one request can be followed from API key authentication through guardrails, route selection, provider call, token/cost record, and response.

### Phase 7 — Dashboard and developer experience (4–5 days)

- Build gateway creation, key management, provider setup, route editor, policy editor, analytics, and trace explorer.
- Generate OpenAPI docs, curl examples, SDK examples, seed/demo data, and onboarding instructions.
- **Exit:** a new user completes the happy path from an empty account without database or config-file edits.

### Phase 8 — Hardening and portfolio release (4–5 days)

- Add integration/E2E tests, k6 load tests, fault injection, threat model, backup/restore notes, and runbooks.
- Set performance targets and publish measured results rather than unverified claims.
- Deploy a public demo with a restricted mock/free provider path and record a short architecture/demo video.
- Polish README with diagram, screenshots, tradeoffs, benchmark method, roadmap, and sample requests.
- **Exit:** tagged release, green CI, live demo, reproducible local setup, and documented limitations.

Estimated focused effort: **5–7 weeks part-time** or **3–4 weeks full-time**.

## 13. Test strategy and acceptance criteria

### Required automated tests

- Unit: normalization, routing selection, retry classification, pricing, key handling, every guardrail rule.
- Contract: each adapter must pass the same request/response/stream/error suite using mocks or recordings with secrets removed.
- Integration: PostgreSQL, Redis, auth, encryption, fallback, telemetry export, and audit trail via Testcontainers for Python.
- E2E: dashboard happy path and OpenAI SDK call through a created gateway.
- Security: cross-tenant access, revoked/expired keys, log redaction, SSRF attempts, malformed streams, and oversized inputs.
- Load: steady state, bursts, streaming connections, provider latency, and Redis/database degradation.

### Definition of done

- A user can create `gateway-name` and immediately copy its URL.
- A user can create a gateway key, view it once, use it, rotate it, and revoke it.
- All five providers are configurable without exposing stored credentials.
- A public model alias can route to two providers and fall back on a simulated outage.
- Input and output guardrails demonstrably block and redact configured content.
- Every request has a correlated trace, metrics, safe logs, token usage, cost when known, and routing/guardrail metadata.
- Streaming and non-streaming behavior are both covered.
- Local setup works from a clean clone with documented commands.
- CI runs lint, typecheck, tests, migrations, image build, and security checks.

## 14. Resume and portfolio framing

Suggested project description:

> Built a multi-tenant, OpenAI-compatible BYOK AI gateway with Python/FastAPI and Next.js that unified OpenAI, Azure OpenAI, Anthropic, AWS Bedrock, and Google Vertex AI behind a single API. Implemented encrypted credential management, scoped key rotation, resilient multi-provider routing, streaming guardrails, and end-to-end OpenTelemetry observability with token/cost analytics.

Add only measured claims after benchmarking, for example:

- sustained request/stream concurrency at a stated p95 gateway overhead;
- successful fallback time during injected provider failures;
- test count/coverage for adapter contracts and tenant security;
- percentage of sensitive test fixtures redacted by deterministic guardrails.

The strongest demo flow is: create gateway → add two providers → map one public model alias → issue a key → call it with the standard OpenAI SDK → force primary failure → show fallback trace and cost → enable a PII policy → show input/output redaction.

## 15. Key risks and mitigations

| Risk | Mitigation |
|---|---|
| Provider schemas and features differ | normalized core plus capability matrix and provider extension field |
| Streaming guardrails leak partial output | bounded pre-release buffer; strict non-streaming mode for high-safety policies |
| Retries duplicate work/cost | retry only classified transient failures and never restart after response bytes are emitted |
| Credential compromise | envelope encryption, KMS in production, role/workload identity, redacted telemetry |
| Cost data becomes stale | versioned price catalog with effective dates and explicit unknown cost |
| Telemetry cardinality/cost grows | low-cardinality metric labels, sampling, retention, trace/log separation |
| Scope grows too quickly | ship chat completions and five adapters before adding additional modalities |

## 16. First implementation milestone

Start with one vertical slice, not five disconnected integrations:

1. Bootstrap monorepo, PostgreSQL, Redis, and CI.
2. Create a gateway and return `/g/:slug/v1`.
3. Create and authenticate a one-time API key.
4. Route `chat/completions` to a deterministic mock adapter.
5. Replace/add OpenAI as the first live adapter.
6. Emit a trace and metrics for the request.
7. Add one input secret rule and one output PII redaction rule.
8. Demonstrate the full flow through the OpenAI SDK.

This milestone proves the architecture end-to-end before multiplying provider-specific work.

# BYOK Unified AI Gateway — Feature Breakdown

This document splits the application into independently implementable feature areas. Each feature has a clear outcome, backend work, dashboard work, and completion criteria.

Priority labels:

- **P0:** required for the first usable release.
- **P1:** required for the portfolio-ready MVP.
- **P2:** valuable production enhancement after the MVP.

## Feature map

| ID | Feature | Priority | Depends on |
|---|---|---:|---|
| F01 | Project foundation | P0 | — |
| F02 | User and organization tenancy | P0 | F01 |
| F03 | Gateway lifecycle | P0 | F02 |
| F04 | Gateway API keys | P0 | F03 |
| F05 | Provider connection management | P0 | F02, F03 |
| F06 | OpenAI provider adapter | P0 | F05 |
| F07 | Anthropic provider adapter | P1 | F05 |
| F08 | Azure OpenAI provider adapter | P1 | F05 |
| F09 | AWS Bedrock provider adapter | P1 | F05 |
| F10 | Google Vertex AI provider adapter | P1 | F05 |
| F11 | Model catalog and aliases | P0 | F05, F06 |
| F12 | OpenAI-compatible inference API | P0 | F04, F06, F11 |
| F13 | Streaming responses | P0 | F12 |
| F14 | Routing policies | P1 | F07–F11 |
| F15 | Reliability and fallback | P1 | F12, F14 |
| F16 | Rate limits, quotas, and concurrency | P1 | F04, F12 |
| F17 | Guardrail policy management | P1 | F03 |
| F18 | Input guardrails | P1 | F12, F17 |
| F19 | Output and streaming guardrails | P1 | F13, F17 |
| F20 | Usage and cost tracking | P1 | F12, F13 |
| F21 | Logs, metrics, and traces | P1 | F12 |
| F22 | Analytics and trace explorer | P1 | F20, F21 |
| F23 | Audit log and security controls | P1 | F02–F05, F17 |
| F24 | Dashboard onboarding | P1 | F02–F05, F11 |
| F25 | Gateway operations dashboard | P1 | F14–F23 |
| F26 | Developer experience and documentation | P1 | F12, F24 |
| F27 | Testing, CI/CD, and release | P0/P1 | all MVP features |
| F28 | Advanced platform capabilities | P2 | portfolio MVP |

---

## F01 — Project foundation

**Goal:** Establish a repeatable local and CI development environment.

### Components

- Python 3.12+ workspace managed with `uv` for backend packages and services.
- pnpm-managed Next.js/TypeScript frontend.
- FastAPI, Pydantic v2, Uvicorn, and HTTPX backend foundation.
- `gateway`, `control_api`, and `dashboard` applications.
- Shared contracts, database, authentication, telemetry, and provider packages.
- PostgreSQL access through async SQLAlchemy 2 with Alembic migrations.
- PostgreSQL and Redis through Docker Compose.
- Environment validation and secret-safe configuration loader.
- Ruff formatting/linting, mypy or Pyright type checking, pytest, migrations, frontend checks, and build commands.
- Health endpoints: `/health/live` and `/health/ready`.

### Done when

- A clean clone starts all services with documented commands.
- Database migrations run automatically or through one explicit command.
- CI verifies formatting, types, tests, migrations, and container builds.

---

## F02 — User and organization tenancy

**Goal:** Isolate every resource under an organization.

### Backend

- User, organization, and membership entities.
- Initial roles: `owner`, `admin`, `viewer`.
- Dashboard session authentication.
- Tenant context resolved for every control-plane request.
- Repository/query layer that always requires `organization_id`.

### Dashboard

- Sign-in/sign-out flow.
- Organization selector and organization settings.
- Member list; invitations can remain P2.

### Done when

- Users can access only resources belonging to their organization.
- Cross-tenant access tests cover reads, updates, and deletes.

---

## F03 — Gateway lifecycle

**Goal:** Create a named gateway and immediately return its stable inference URL.

**Progress:** Backend subtasks F03.1–F03.10 are implemented on
`feature/f03-gateway-lifecycle`. See [backend handoff](docs/features/F03.md).
Gateway dashboard controls remain pending; disabled/archived inference rejection belongs to
the later inference feature, since no inference route is served yet.

### Backend

- Create, read, update, archive, and list gateways.
- Human-readable, globally unique slug generation.
- Gateway states: `active`, `disabled`, `archived`.
- Stable URL: `https://<host>/g/<gateway-slug>/v1`.
- Default timeout, routing, logging, and privacy settings.
- Gateway name may change without changing its immutable ID; slug changes should be explicit.

### API

```text
POST   /api/gateways
GET    /api/gateways
GET    /api/gateways/:id
PATCH  /api/gateways/:id
DELETE /api/gateways/:id
```

### Dashboard

- Gateway list with status and usage summary.
- Create-gateway form.
- Gateway detail/settings page with copyable base URL.

### Done when

- Creating `production-support` returns its ID, slug, status, and base URL.
- Duplicate names cannot cause URL collisions.
- Disabled gateways reject inference requests.

---

## F04 — Gateway API keys

**Goal:** Securely authenticate clients calling a particular gateway.

**Progress:** Backend and minimal dashboard implemented on `feature/f04-gateway-api-keys`.
See [F04 handoff](docs/features/F04.md). Authentication can be checked without a provider call;
chat inference and model registration remain later features.

### Backend

- Cryptographically random keys using the format `byok_live_<secret>`.
- Store only a lookup prefix and secure digest; show the full key once.
- Key name, scopes, expiry, status, and last-used timestamp.
- Initial scopes: `inference:read` and `models:read`.
- Create, list metadata, rotate, revoke, and authenticate.
- Constant-time validation and immutable audit events.

### API

```text
POST   /api/gateways/:id/keys
GET    /api/gateways/:id/keys
POST   /api/gateways/:id/keys/:keyId/rotate
DELETE /api/gateways/:id/keys/:keyId
```

### Dashboard

- Key list without secrets.
- One-time secret modal with copy and download-warning states.
- Rotate and revoke confirmations.

### Done when

- A new key authenticates only against its gateway.
- Expired, revoked, malformed, and cross-gateway keys are rejected.
- Rotation provides a configurable overlap period or immediately revokes the old key.

---

## F05 — Provider connection management

**Goal:** Let users connect their own cloud/provider credentials safely.

**Progress:** AWS Bedrock-only slice implemented on `feature/f05-aws-bedrock-connections`,
based on F09. See [AWS connection handoff](docs/features/F05-AWS.md). Other provider types
are deferred. Live AWS validation requires operator setup and an explicit manual test.

### Backend

- Provider connection CRUD for `openai`, `azure_openai`, `anthropic`, `aws_bedrock`, and `google_vertex`.
- Provider-specific validated configuration schemas.
- Envelope-encrypted credentials; secrets never returned from read APIs.
- Connection test with a sanitized success/error result.
- Status: `pending`, `healthy`, `degraded`, `invalid`, `disabled`.
- Credential replacement and deletion.
- Endpoint/host allowlisting to prevent SSRF.

### Dashboard

- Provider gallery and provider-specific setup forms.
- Masked credential state, test-connection action, and status badge.
- Setup instructions for required cloud roles and permissions.

### Done when

- Stored secrets cannot be recovered through the API or logs.
- A user can add, test, update, disable, and delete each connection type.
- Connection failures return useful sanitized guidance.

---

## F06 — OpenAI provider adapter

**Goal:** Deliver the first live provider integration and reference adapter.

### Work

- API-key authentication and optional project/organization metadata.
- Chat-completion request conversion.
- Non-streaming and streaming response normalization.
- Tool calls, JSON response format, usage, finish reasons, and errors.
- Model listing or configured model allowlist.
- Timeout and cancellation propagation.

### Done when

- The common adapter contract suite passes.
- The gateway returns normalized responses and errors without leaking provider credentials.

---

## F07 — Anthropic provider adapter

**Goal:** Map the common chat contract to Anthropic Messages.

### Work

- System-message and message-content conversion.
- Streaming event conversion.
- Tool definition, tool use, and tool result conversion.
- Token usage and stop-reason normalization.
- Capability validation for unsupported request combinations.

### Done when

- The same client request can target OpenAI or Anthropic by changing only the model alias.
- Adapter contract and stream-interruption tests pass.

---

## F08 — Azure OpenAI provider adapter

**Goal:** Support Azure-hosted OpenAI model deployments.

### Work

- Endpoint, deployment, and API-version configuration.
- API-key authentication first; managed identity as a production enhancement.
- Deployment-name to public-alias mapping.
- Streaming, tools, usage, and Azure error normalization.

### Done when

- Multiple Azure deployments can be configured without exposing Azure-specific naming to clients.

---

## F09 — AWS Bedrock provider adapter

**Goal:** Support Bedrock models through a consistent AWS runtime interface.

**Progress:** Adapter implemented on `feature/f09-aws-bedrock-provider`; see
[AWS adapter handoff](docs/features/F09-AWS.md). SDK/stub tests pass; live AWS model access
must be tested using your credentials. Public chat inference remains F12.

### Work

- Region, model/inference-profile ID, and credential/role configuration.
- Converse and ConverseStream conversion.
- AWS SDK default credential chain and role assumption.
- Tool use, guardrail metadata, usage, throttling, and error normalization.
- IAM setup documentation using least privilege.

### Done when

- At least one Bedrock model passes chat, streaming, error, and tool-call tests.
- Hosted deployments can use role-based credentials instead of long-lived access keys.

---

## F10 — Google Vertex AI provider adapter

**Goal:** Support Gemini models hosted through Google Cloud.

### Work

- Project, location, model, and service-account/workload-identity configuration.
- Google Gen AI request and response conversion.
- Streaming, tools, structured output, safety metadata, usage, and errors.
- Least-privilege IAM setup documentation.

### Done when

- At least one Vertex model passes the shared adapter contract suite.
- Workload identity is supported for hosted deployments.

---

## F11 — Model catalog and aliases

**Goal:** Decouple client-visible model names from provider deployment names.

**Status:** Implemented for AWS Bedrock on `codex/f11-model-catalog-aliases`.
See the [F11 learning guide](docs/features/F11.md). F09 supplies the current provider adapter;
other providers remain deferred. Alias resolution is ready for F12's inference endpoint.

### Backend

- Provider deployment registry.
- Public aliases such as `fast`, `balanced`, or `support-model`.
- Capability metadata: streaming, tools, vision, JSON, context window.
- Enable/disable models without removing connections.
- `GET /g/:gatewaySlug/v1/models` filtered to available aliases.

### Dashboard

- Provider model/deployment list.
- Alias creation and capability display.

### Done when

- Clients use aliases without knowing the underlying provider.
- Unsupported capabilities are rejected before a provider call.

---

## F12 — OpenAI-compatible inference API

**Goal:** Allow standard OpenAI clients to call the gateway.

**Status:** Implemented for AWS Bedrock on `codex/f12-chat-completions`.
See the [F12 learning guide](docs/features/F12.md). Text and function tools work through the
official OpenAI SDK; vision/JSON mode are explicitly rejected by the current adapter's capabilities.
Streaming remains F13.

### Backend

- `POST /g/:gatewaySlug/v1/chat/completions`.
- Request schema and payload-size validation.
- Support messages, model, temperature, top-p, token limits, stop, tools, tool choice, response format, and user metadata.
- Normalized completion response and error envelope.
- `x-request-id` on every response.
- Cancellation when the client disconnects.
- Provider-specific advanced settings under a documented extension object.

### Done when

- The official OpenAI SDK works by changing only `baseURL` and `apiKey`.
- Invalid input, authentication failures, provider errors, and timeouts have stable error codes.

---

## F13 — Streaming responses

**Goal:** Stream normalized completion events with low gateway overhead.

### Backend

- Server-Sent Events compatible with OpenAI clients.
- Normalized content deltas, tool-call deltas, usage, finish reason, and `[DONE]`.
- Backpressure, cancellation, deadline, and disconnect handling.
- Accurate time-to-first-token telemetry.
- No automatic retry after bytes have been emitted.

### Done when

- OpenAI SDK streaming works for every adapter that advertises streaming.
- Disconnect and partial-provider-failure tests leave no leaked connections.

---

## F14 — Routing policies

**Goal:** Route a public model alias to one or more provider targets.

### Strategies

- Direct/single target.
- Ordered priority targets.
- Weighted random distribution.
- Health-aware exclusion.

### Backend

- Route and route-target CRUD.
- Target priority, weight, timeout, and enabled state.
- Deterministic seeded selection in tests.
- Record the selection reason on the trace.

### Dashboard

- Route editor with drag-to-prioritize and weight validation.
- Human-readable route summary and simulation.

### Done when

- Traffic follows configured weights within a statistically documented tolerance.
- Disabled or unhealthy targets are excluded.

---

## F15 — Reliability and fallback

**Goal:** Continue serving requests through transient provider failures.

### Backend

- Overall request deadline plus per-attempt timeout.
- Classified retry rules with exponential backoff and jitter.
- Circuit breaker per provider target.
- Priority fallback to another eligible target.
- Provider health state and recovery probes.
- Full attempt history in the request trace.

### Done when

- Forced timeout, throttle, 5xx, and unavailable scenarios use the configured fallback.
- Authentication and validation errors are never retried.
- Streaming is never silently replayed after client-visible bytes.

---

## F16 — Rate limits, quotas, and concurrency

**Goal:** Protect gateway capacity and control usage per API key.

### Backend

- Redis-backed atomic token-bucket request limits.
- Requests-per-minute and tokens-per-minute limits.
- Maximum concurrent request/stream count.
- Optional daily/monthly token or cost quota.
- Standard retry headers and stable `rate_limit_exceeded` error.
- Limits configurable at gateway and key levels.

### Dashboard

- Limit configuration and current utilization.
- Rejection and quota trend display.

### Done when

- Concurrent gateway instances enforce the same limits correctly.
- Limits fail safely under Redis degradation according to documented policy.

---

## F17 — Guardrail policy management

**Goal:** Define reusable, versioned safety policies.

### Backend

- Policy stages: `input` and `output`.
- Actions: `block`, `redact`, `warn`, and `log_only`.
- Ordered rules, enabled state, version, and audit history.
- Draft, validate, simulate, and publish workflow.
- Policy simulator that never calls a paid model unless explicitly requested.

### Dashboard

- Policy/rule editor.
- Test text panel showing matches and transformed output.
- Published version and change history.

### Done when

- Invalid policies cannot be published.
- Existing requests retain traceable policy-version metadata.

---

## F18 — Input guardrails

**Goal:** Inspect requests before they reach a provider.

### Rules

- Request size, message count, and estimated-token limits.
- Allow/deny keyword and regular-expression rules.
- PII detection/redaction for email, phone, payment card, and custom identifiers.
- Common API key and secret detection.
- Model and tool allowlists.
- Tool argument and structured input JSON Schema validation.
- Pluggable prompt-injection classifier interface.

### Done when

- Blocked inputs produce a stable safe error without calling the provider.
- Redacted inputs sent to providers and guardrail telemetry contain no original secret.
- Rule fixtures include both positive and negative cases.

---

## F19 — Output and streaming guardrails

**Goal:** Prevent unsafe provider output from reaching clients.

### Rules

- PII and secret leakage detection/redaction.
- Denied keyword/topic and optional toxicity classifier.
- JSON Schema output validation.
- Maximum output and blocked phrase enforcement.
- Tool name and tool-argument validation.

### Streaming modes

- `off`: no output inspection.
- `windowed`: hold bounded chunks/sentences, scan, then release.
- `strict`: buffer the full response before release.

### Done when

- Non-streaming and every streaming mode have explicit tests.
- Block/redact behavior does not leak the matched content through logs or traces.
- The dashboard explains the safety-versus-latency tradeoff.

---

## F20 — Usage and cost tracking

**Goal:** Attribute tokens and estimated provider cost to a gateway and key.

### Backend

- Normalize input, output, cached, reasoning, and total tokens when supplied.
- Estimate tokens only when provider usage is unavailable and mark estimates clearly.
- Versioned price catalog with model, region/currency, and effective dates.
- Per-request usage and estimated cost records.
- Aggregations by time, gateway, key, alias, provider, and model.
- Store `unknown` rather than inventing a cost.

### Done when

- Usage totals reconcile with trace records.
- Historical cost does not change when the current pricing table changes.

---

## F21 — Logs, metrics, and traces

**Goal:** Make every inference request diagnosable without exposing sensitive data.

### Traces

- Spans for authentication, rate limiting, input guardrails, routing, each provider attempt, time-to-first-token, output guardrails, and persistence.
- W3C trace-context propagation.

### Metrics

- Request/error rate, p50/p95/p99 latency, and time to first token.
- Tokens, estimated cost, fallback, retry, throttle, and circuit state.
- Guardrail actions, quota rejections, and active streams.

### Logs

- Structured JSON with request/trace correlation.
- Central redaction of authorization, credentials, prompts, and completions.
- Optional content logging with explicit opt-in and retention setting.

### Done when

- One request is correlated across logs, metrics, traces, and usage.
- High-cardinality request IDs are excluded from metric labels.
- Automated tests prove sensitive fixtures do not appear in telemetry.

---

## F22 — Analytics and trace explorer

**Goal:** Present operational and business signals in the product.

### Dashboard

- Overview: requests, errors, latency, tokens, and spend.
- Breakdown by provider, model alias, gateway key, and time range.
- Provider health, throttles, fallbacks, and circuit state.
- Trace list and sanitized request lifecycle.
- Guardrail event trends.

### Backend

- Time-bucket analytics API.
- Pagination/filtering for traces.
- Retention and deletion jobs.
- Export of sanitized CSV/JSON as P2.

### Done when

- Dashboard totals match seeded/requested traffic.
- Trace access is tenant-scoped and never exposes stored secrets.

---

## F23 — Audit log and security controls

**Goal:** Make sensitive configuration changes accountable and defensible.

### Backend

- Immutable audit events for gateway, key, provider, routing, policy, and privacy changes.
- Actor, action, target, timestamp, request ID, and safe before/after metadata.
- Secret-safe serialization shared by audit and application logs.
- TLS enforcement, security headers, strict CORS, payload limits, and SSRF controls.
- Credential/key rotation workflows.

### Dashboard

- Filterable audit timeline.
- Security and privacy settings page.

### Done when

- Every sensitive mutation has an audit record.
- Secret fields never appear in audit metadata.
- A documented threat model covers tenant escape, credential theft, quota bypass, replay, exfiltration, and denial of service.

---

## F24 — Dashboard onboarding

**Goal:** Take a new user from sign-in to a successful API call without editing files or the database.

### Flow

1. Create organization or use the default one.
2. Create and name a gateway.
3. Copy the generated gateway URL.
4. Add and test a provider connection.
5. Select/configure a model and public alias.
6. Create a gateway API key and copy its one-time secret.
7. Run a generated curl/OpenAI SDK example.
8. Confirm the successful request and open its trace.

### Done when

- A first-time user completes the flow without documentation assistance.
- Progress survives refresh and clearly identifies incomplete steps.

---

## F25 — Gateway operations dashboard

**Goal:** Manage a gateway after onboarding.

### Pages

- Gateway overview.
- Keys and limits.
- Providers and deployments.
- Models and routes.
- Guardrails and simulator.
- Analytics and cost.
- Traces and guardrail events.
- Audit history and settings.

### Done when

- Every P1 control-plane feature can be operated from the dashboard.
- Destructive actions clearly identify the target and require confirmation.

---

## F26 — Developer experience and documentation

**Goal:** Make integration and contribution straightforward.

### Deliverables

- OpenAPI specification and interactive API documentation.
- curl, TypeScript, Python, and standard OpenAI SDK examples.
- Error-code reference and provider capability matrix.
- Local setup, environment, migrations, tests, and deployment guide.
- Architecture diagram and decision records.
- Provider IAM/credential setup guides.
- Operational runbooks for provider outage, key compromise, and telemetry failure.

### Done when

- A new developer can run the system and make a successful request from a clean clone.
- API examples are executed as documentation tests in CI where practical.

---

## F27 — Testing, CI/CD, and release

**Goal:** Prove correctness, isolation, resilience, and deployability.

### Test layers

- Unit tests for normalization, routing, retry classification, key handling, pricing, and rules.
- Shared provider adapter contract suite.
- PostgreSQL/Redis integration tests using disposable containers.
- End-to-end onboarding and OpenAI SDK tests.
- Cross-tenant and telemetry-redaction security tests.
- k6 steady-state, burst, latency, and streaming tests.
- Fault injection for throttles, timeouts, broken streams, Redis failure, and database failure.

### Pipeline

- Format/lint, typecheck, unit/integration tests, migration check, dashboard E2E, image build, dependency scan, and release artifacts.
- Optional provider live-smoke job using protected credentials; mocks remain the default.
- Staging deployment before a tagged production/demo release.

### Done when

- Main is protected by a green pipeline.
- Release notes, migration strategy, rollback steps, and measured benchmark results are published.

---

## F28 — Advanced platform capabilities (post-MVP)

Treat each of the following as a separate feature after the portfolio MVP is stable:

- Responses API and additional modalities: embeddings, image, audio, and batch.
- Semantic and exact-response caching with privacy-safe cache keys.
- Budget-aware, latency-aware, and quality-aware routing.
- A/B experiments and automatic provider quality scoring.
- Per-team budgets, chargeback, and billing.
- SSO, SCIM, fine-grained RBAC, and user invitations.
- Webhooks for quota, provider health, and guardrail events.
- Config import/export and infrastructure-as-code provider.
- Multi-region data plane and regional data residency.
- Kubernetes/Helm deployment and horizontal autoscaling.
- Customer-managed encryption keys and external secret managers.

---

## Recommended build sequence

### Release 0 — Engineering skeleton

`F01 → F02`

Outcome: services, database, tenancy, and CI work.

### Release 1 — First usable gateway

`F03 → F04 → F05 → F06 → F11 → F12 → F13`

Outcome: create a gateway and key, connect OpenAI, and call chat completions through the standard OpenAI SDK.

### Release 2 — Multi-provider gateway

`F07 + F08 + F09 + F10 → F14 → F15`

Outcome: five providers, aliases, weighted routing, and visible fallback.

### Release 3 — Safe and controlled gateway

`F16 → F17 → F18 → F19 → F23`

Outcome: limits, quotas, input/output guardrails, and auditable configuration.

### Release 4 — Observable portfolio MVP

`F20 → F21 → F22 → F24 → F25 → F26 → F27`

Outcome: analytics, traces, complete dashboard onboarding, documentation, benchmarks, and deployable release.

## Suggested issue structure

Create one epic per feature ID. Break each epic into these issue types:

1. **Contract/schema** — domain types, validation, database migration, and API contract.
2. **Backend implementation** — service logic and security boundaries.
3. **Dashboard implementation** — forms, states, errors, and accessibility.
4. **Observability** — spans, metrics, logs, and audit events.
5. **Tests** — unit, integration, E2E, security, and failure cases.
6. **Documentation** — user instructions, examples, and operational notes.

Do not start all features simultaneously. Complete one release as a working vertical slice before starting the next.

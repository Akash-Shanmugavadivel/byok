# BYOK Unified AI Gateway

A learning-focused, multi-provider AI gateway built with FastAPI and Next.js.

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Node.js 22+
- pnpm 11+
- Docker with Docker Compose

## Start everything with Docker

```bash
docker compose up --build
```

Services:

- Gateway: http://localhost:8000/health/live
- Control API: http://localhost:8001/health/live
- Dashboard: http://localhost:3000
- Prometheus: http://localhost:9090

## Run locally during development

Start only PostgreSQL, Redis, and telemetry:

```bash
docker compose up -d postgres redis otel-collector prometheus
```

Install dependencies:

```bash
uv sync --all-packages --all-groups
pnpm install --frozen-lockfile
```

Copy `.env.example` to `.env`, then run each process in a separate terminal:

```bash
uv run --package byok-gateway uvicorn byok_gateway.main:app --reload --port 8000
uv run --package byok-control-api uvicorn byok_control_api.main:app --reload --port 8001
pnpm dev:dashboard
```

## Database migrations

```bash
uv run alembic -c packages/database/alembic.ini upgrade head
```

Create a future migration with:

```bash
uv run alembic -c packages/database/alembic.ini revision --autogenerate -m "describe change"
```

## Quality checks

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy apps packages
uv run pytest
pnpm lint:dashboard
pnpm typecheck:dashboard
pnpm build:dashboard
docker compose config --quiet
```

## Why two health endpoints?

- `/health/live` answers: “Is the process running?” It must not depend on PostgreSQL or Redis.
- `/health/ready` answers: “Can this process serve traffic?” It checks required dependencies and returns `503` if either is unavailable.

This distinction lets an orchestrator restart a dead process without restarting a healthy process merely because a dependency is temporarily unavailable.

## F02.1–F02.3: identity backend

The database now contains `users`, `organizations`, and `memberships`. A membership links
one user to one organization and assigns `owner`, `admin`, or `viewer`. Foreign keys prevent
orphan memberships; a unique constraint prevents duplicate membership of the same organization.
Roles describe the data model here; enforcement comes in F02.8.

Apply the schema with the migration command above, then open
http://localhost:8001/docs to try `POST /api/auth/register`:

```json
{
  "email": "learner@example.com",
  "display_name": "Learner",
  "password": "a-long-learning-password"
}
```

Registration returns `201` and public user fields. Passwords must contain 12–128 characters.
Emails are trimmed and lowercased as the application's identity policy. Passwords are stored
as salted Argon2id hashes, and hashing runs in a worker thread to keep the async server responsive.
Invalid requests return `422` without echoing submitted values; duplicate emails return `409`.

`authenticate_user()` verifies credentials and returns the same `401` message for an unknown
email or incorrect password. Unknown emails still undergo password-hash verification.
The session endpoints below use this internal service. Registration creates the user, first
organization, and owner membership in one transaction.

To run PostgreSQL integration tests in PowerShell:

```powershell
$env:BYOK_TEST_POSTGRES_DSN = 'postgresql+asyncpg://byok:byok@localhost:5432/byok'
uv run pytest
```

Integration tests create and remove a unique test schema, leaving development tables alone.
Without this variable, the PostgreSQL tests are skipped. CI supplies it automatically.

Learning exercise: why is `role` stored on `memberships` instead of `users`?

## F02.4: dashboard sessions

| Endpoint | Behavior |
|---|---|
| `POST /api/auth/sign-in` | Accepts JSON email/password, sets the session cookie, returns `{user, csrf_token}` |
| `GET /api/auth/me` | Returns the current user and CSRF token; returns `401` without a valid session |
| `POST /api/auth/sign-out` | Deletes the Redis session and clears the cookie; returns `204` |

The cookie contains a random 256-bit secret. Redis stores its SHA-256 digest as the lookup key,
with the user ID and a separate random CSRF token. Session lifetime is fixed (eight hours by
default), rather than extended by reads. Signing in again replaces the current browser session;
other devices keep their own sessions. Sign-out immediately invalidates the current session.
Deleting a user also makes their sessions unusable when `/me` checks the database.

Cookies use `HttpOnly`, `SameSite=Lax`, and `Path=/`. In production they also use `Secure`
and the `__Host-byok_session` name, which requires HTTPS and forbids a cookie domain.
Set `BYOK_ENVIRONMENT=production` and `BYOK_DASHBOARD_ORIGINS` to your exact HTTPS dashboard
and API origins when deployed. The development cookie is named `byok_session`.

The frontend will send `credentials: "include"` on requests and keep the returned `csrf_token`
in memory. Every POST/PATCH/PUT/DELETE carrying a valid session cookie must also include
`X-CSRF-Token`. `/me` lets the dashboard recover that token after refresh. Mutation requests
with an untrusted `Origin` are rejected even before sign-in. CORS permits credentials only
from configured origins. Requests without `Origin` remain available to command-line clients;
cookie-authenticated mutations still require CSRF validation. Redis failures return a safe `503`.

PowerShell example after starting the control API and registering a user:

```powershell
$login = Invoke-RestMethod -Method Post -Uri http://localhost:8001/api/auth/sign-in `
  -ContentType application/json `
  -Body '{"email":"learner@example.com","password":"a-long-learning-password"}' `
  -SessionVariable browserSession
Invoke-RestMethod http://localhost:8001/api/auth/me -WebSession $browserSession
Invoke-WebRequest -Method Post -Uri http://localhost:8001/api/auth/sign-out `
  -WebSession $browserSession -Headers @{ 'X-CSRF-Token' = $login.csrf_token }
```

For session integration tests, also set `$env:BYOK_TEST_REDIS_URL = 'redis://localhost:6379/0'`.
Tests use unique Redis key prefixes and clean up their own keys. CI runs against PostgreSQL
and Redis. Tenant dependencies and permissions are described below.

Learning exercise: `HttpOnly` stops JavaScript reading the session cookie. Why do mutations
still need CSRF protection? Because the browser attaches that cookie automatically.

## F02.5–F02.8: organization bootstrap and tenant authorization

Registration accepts an optional `organization_name` (defaults to `My organization`). The user,
organization, and initial owner membership commit together. Any failure rolls back all three.
The response retains the existing public-user shape. Use the organization listing API below
to discover the new organization after signing in.

Tenant API handlers depend on `Tenant`, which resolves the session user and requires a
UUID `X-Organization-ID` header. The dependency checks current database membership on every
request; the header alone never grants access. Missing/malformed headers return `422`, absent
authentication returns `401`, and unknown organizations/non-members both return `404`.
Global authentication and health endpoints do not require a tenant header.

`TenantRepository(session, organization_id=...)` requires an explicit organization for reads,
updates, and deletes. Membership operations filter by both user and organization IDs. A user ID
from another tenant cannot select or modify that user's membership through the wrong repository.
User identity lookup is global for authentication; tenant-owned resources must use scoped queries.

`TenantService` supplies the authorization boundary for mutations. HTTP handlers use
the service and commit the request transaction; repository methods only flush. On failures the
request session is rolled back/closed. Direct repository access is internal persistence code,
not an authorization boundary.

| Operation | Viewer | Admin | Owner |
|---|---|---|---|
| Read organization and members | Yes | Yes | Yes |
| Update organization settings | No | Yes | Yes |
| Remove a viewer | No | Yes | Yes |
| Change roles or manage admins/owners | No | No | Yes |
| Delete organization | No | No | Yes |

Owners may promote an existing member to owner, then demote themselves. The last owner cannot
be removed or demoted (`409`). Explicit organization deletion is still allowed for an owner.
The service locks the organization row before membership changes and re-reads the actor's role.
This serializes simultaneous ownership changes and rejects permissions revoked since tenant
context resolution. Organization deletion cascades memberships only within that organization.

These subtasks provide dependencies, repositories, and services. Public organization and member
HTTP routes are listed below. The test suite verifies both dependencies and actual HTTP routes.

Learning exercise: why is checking the last-owner count alone insufficient? Two transactions
could both see two owners and each remove one. Locking the same organization row makes those
decisions happen in order, so the second transaction sees the first transaction's committed change.

## F02.9–F02.10: organization and member APIs

All endpoints require the dashboard session cookie. The listing endpoint discovers organizations
before selection; every other endpoint requires `X-Organization-ID` to match the organization
UUID in the URL. Mutation endpoints additionally require `X-CSRF-Token`.

| Method | Path | Result |
|---|---|---|
| GET | `/api/organizations` | Your organizations and your role in each |
| GET | `/api/organizations/{organization_id}` | Organization details |
| PATCH | `/api/organizations/{organization_id}` | Update settings with `{"name":"New name"}` |
| DELETE | `/api/organizations/{organization_id}` | Owner-only deletion; `204` |
| GET | `/api/organizations/{organization_id}/members` | Member IDs, emails, display names, and roles |
| PATCH | `/api/organizations/{organization_id}/members/{user_id}` | Owner changes a role with `{"role":"admin"}` |
| DELETE | `/api/organizations/{organization_id}/members/{user_id}` | Remove membership; `204` |

Member mutation paths use the **user ID**, not the membership record ID. They operate only on
existing memberships. Member removal leaves the user account and memberships in other
organizations intact. Invitations and adding users to organizations remain deferred.

Lists accept `limit` (1–100, default 100) and `offset` (zero or greater), with stable ordering.
Sensitive read responses include `Cache-Control: no-store`. `404` hides organizations you do
not belong to; `403` indicates insufficient permissions; `409` protects the last owner.

Using the session from the sign-in example, before signing out:

```powershell
$organizations = Invoke-RestMethod http://localhost:8001/api/organizations -WebSession $browserSession
$organizationId = $organizations[0].id
$tenantHeaders = @{ 'X-Organization-ID' = $organizationId; 'X-CSRF-Token' = $login.csrf_token }
Invoke-RestMethod "http://localhost:8001/api/organizations/$organizationId/members" `
  -WebSession $browserSession -Headers $tenantHeaders
Invoke-RestMethod -Method Patch "http://localhost:8001/api/organizations/$organizationId" `
  -WebSession $browserSession -Headers $tenantHeaders -ContentType application/json `
  -Body '{"name":"Learning organization"}'
```

Learning point: the organization list is scoped by **authenticated user**, because no tenant
has been selected yet. Once selected, resource endpoints scope queries by **organization ID**
and verify that user's membership. Changing the header alone cannot grant access.

## F02 backend completion (F02.11–F02.12)

Backend subtasks F02.1–F02.12 are implemented on `feature/f02-user-organization-tenancy`.
The minimal frontend below provides sign-in, organization selection, settings, and member controls.

The security suite covers cross-tenant reads/updates/deletes, privilege escalation, stale roles,
last-owner races, registration rollback, expired/revoked sessions, origin checks, and CSRF.
`test_session_security.py` adds one focused regression test: another session's CSRF token is
rejected, and a revoked cookie cannot read or mutate resources even with its original CSRF token.

Run the complete backend checks against the local infrastructure:

```powershell
docker compose up -d postgres redis
uv sync --all-packages --all-groups --frozen
uv run alembic -c packages/database/alembic.ini upgrade head
uv run alembic -c packages/database/alembic.ini check
$env:BYOK_TEST_POSTGRES_DSN = 'postgresql+asyncpg://byok:byok@localhost:5432/byok'
$env:BYOK_TEST_REDIS_URL = 'redis://localhost:6379/0'
uv run ruff format --check .
uv run ruff check .
uv run mypy apps packages
uv run pytest
```

Both test environment variables are required to exercise the integration suite rather than skip
its database/session tests. Tests use isolated schemas and Redis prefixes. GitHub Actions supplies
PostgreSQL and Redis and runs these tests; its migration job also tests upgrade/downgrade/upgrade.

API schemas are available at http://localhost:8001/docs and http://localhost:8001/openapi.json
when the control API is running. Use the session cookie, matching organization header, and CSRF
token as shown above. Organization creation currently happens during registration; invitations
remain deferred.

## Minimal F02 test dashboard

Run PostgreSQL/Redis and apply migrations using the commands above. Start these in two terminals:

```powershell
uv run --package byok-control-api uvicorn byok_control_api.main:app --reload --port 8001
pnpm dev:dashboard
```

Open http://localhost:3000 using `localhost` consistently for the API and frontend. Create an
account to provision its organization and owner membership, then try saving the organization
name, refreshing the browser, and signing out. The session is restored through `/api/auth/me`.
The UI displays API failures, including attempts to demote/remove the last owner.

The dashboard includes organization selection, a member table with role/remove controls,
role-aware settings, and confirmed organization deletion. It displays up to 100 memberships
and organizations. Invitations remain deferred, so testing multiple roles requires memberships
in seeded test data; registering another account gives it a separate organization.

Browser checks verified registration, automatic sign-in, organization rename, refresh/session
restoration, and sign-out. One local test account/workspace was created for that smoke test.

The API defaults to `http://localhost:8001`. For a different endpoint set
`NEXT_PUBLIC_CONTROL_API_URL` in `apps/dashboard/.env.local` before starting/building Next.js,
and configure the corresponding allowed dashboard origin in the backend. For production,
use HTTPS and the production session settings described above.

Learning point: `credentials: "include"` sends the HttpOnly cookie without JavaScript reading
it. The CSRF token stays in React memory and is recovered from `/me` after a page refresh.

## F03.1–F03.3: gateway foundation

Implemented on `feature/f03-gateway-lifecycle` (based on the completed F02 branch).
This slice adds the database model, API contracts, and atomic slug-claim helper.
Management routes and permissions are implemented in F03.8 below. Dashboard controls and
gateway inference endpoints remain subsequent work.

Apply migration `20261203_0003` with:

```powershell
uv run alembic -c packages/database/alembic.ini upgrade head
uv run alembic -c packages/database/alembic.ini check
```

The `gateways` table belongs to an organization and stores a UUID, display name, globally unique
slug, status, settings, and timestamps. Allowed states are `active`, `disabled`, and `archived`.
Database constraints enforce valid names, slug format, statuses, timeout bounds, and ownership.
An organization deletion cascades its gateway rows. Archiving a gateway will retain its row
and therefore its slug reservation. ORM updates refresh `updated_at`; direct SQL writers must
set that timestamp themselves. UUID/organization ownership cannot be changed through the contracts.

| Setting | Default | Accepted values |
|---|---|---|
| `timeout_ms` | `30000` | Integer, 1000–120000 |
| `routing.strategy` | `priority` | `priority` (other strategies arrive later) |
| `logging.enabled` | `true` | Boolean |
| `privacy.log_content` | `false` | Boolean |
| `privacy.retention_days` | `7` | Integer, 1–365 |

These settings are persisted configuration; execution, logging, and retention enforcement
are implemented by later gateway/observability features.

Contracts live in `byok_contracts.gateways`: `GatewayCreate`, `GatewayUpdate`, `GatewayDetail`,
and `GatewayList`. Names are trimmed and limited to 100 characters. Create starts active;
update accepts active/disabled, with archiving reserved for the future DELETE endpoint.
Unknown fields, explicit null updates, empty patches, and attempts to change identity fields
are rejected. Nested settings provided in an update replace that settings object (omitted
nested fields take their documented defaults). Omitted top-level fields remain unchanged.
An explicit `slug` field represents a deliberate URL change; a name-only patch omits it.
The detail contract includes its configured inference URL through F03.4 below.

Slug rules:

- 1–63 lowercase ASCII letters/digits, with single hyphens between segments.
- `Production Support` becomes `production-support`; `Café & Help` becomes `cafe-help`.
- Names without ASCII characters fall back to `workspace`.
- Reserved slugs: `api`, `admin`, `auth`, `docs`, `health`, `metrics`, `v1`, `gateway`, `gateways`.
  Generated names add `-gateway` for reserved words; explicit reserved slugs are rejected.
- Automatic collisions retry with a random ten-hex-character suffix (up to ten attempts).
  A conflicting explicit slug raises `SlugUnavailableError` without silently changing the request.

`create_gateway_with_slug(session, organization_id=..., payload=GatewayCreate(...))` uses
PostgreSQL `INSERT ... ON CONFLICT` against the global slug constraint, not a preflight lookup.
It does not commit or perform authorization: HTTP dependencies validate tenant permissions,
and handlers own the transaction. Slug collisions do not abort the surrounding transaction;
unrelated database errors propagate. This helper only implements creation, not tenant CRUD.

Tests cover schema validation, normalization, reserved names, defaults, database constraints,
cross-organization collisions, archived slug reservations, simultaneous creation, and migration
upgrade/downgrade/upgrade in an isolated test schema. Run the backend checks above with both
test connection environment variables set.

Learning point: a uniqueness lookup can succeed in two concurrent requests. A database unique
constraint decides who actually owns the slug; the losing request safely chooses another.

## F03.4: stable inference URL builder

Set `BYOK_PUBLIC_GATEWAY_BASE_URL` to the public gateway origin:

```text
# Local development (default)
BYOK_PUBLIC_GATEWAY_BASE_URL=http://localhost:8000
# Deployed gateway, including an optional port
BYOK_PUBLIC_GATEWAY_BASE_URL=https://api.example.com
```

The resulting URL is `https://api.example.com/g/production-support/v1`. This is a client base
URL; the later inference feature will implement requests beneath it. Generating the URL does
not provision DNS, TLS, hosting, or a working inference route.

The origin is validated when settings load. A trailing slash is normalized. Only HTTPS public
origins are accepted; HTTP is allowed for `localhost`, `127.0.0.1`, and IPv6 loopback. Credentials,
URL path prefixes, query strings, and fragments are rejected. Configure the public origin,
not the Docker service name or internal API address. Compose passes this setting to the backend.

`build_inference_url(settings.public_gateway_base_url, slug)` validates the slug and appends
`/g/{slug}/v1`. It does not use a request's Host or forwarded headers, so clients cannot influence
the returned public hostname. Changing the gateway name leaves the URL unchanged; changing its
slug or the configured public origin changes the URL. Keep that origin stable after deployment.

Gateway routes share `byok_control_api.gateway_responses.gateway_detail()`, which adds
the required `inference_url` field to `GatewayDetail`. `GatewayList` embeds those same detail
objects. `GatewayRecord` is the internal ORM-compatible shape without deployment configuration.
No URL is stored in the database, and this subtask requires no migration.

Learning point: database data identifies the gateway, while deployment configuration tells
clients where it is reachable. Keeping them separate avoids storing environment-specific URLs.

## F03.5–F03.6: tenant repository and lifecycle service

`GatewayRepository(session, organization_id=...)` implements create, get, list, update, and
archive. Every resource read/update/archive includes the organization ID in its SQL predicate.
The request cannot change a gateway's ID or organization through the update contract.
HTTP routes and the prerequisite membership/role authorization are implemented in F03.8 below.

`GatewayService(session, organization_id=...)` exposes these operations for a trusted tenant
context. The caller owns commit/rollback and must authorize that context before using it.
Creation starts active. `GatewayUpdate(status="disabled")` disables a gateway, and
`GatewayUpdate(status="active")` re-enables it. These are configuration state changes; inference
enforcement comes with the later inference routes.

- Renaming leaves both the UUID and slug unchanged.
- Explicit slug updates validate the requested value and fail with `SlugUnavailableError`
  if occupied globally. Successful slug changes release the old slug; callers must update
  their client URLs. Archived gateways keep their current slug reserved.
- Nested settings replace that settings object with validated values/defaults. Other fields
  stay unchanged. For example, changing privacy retention alone resets `log_content` to false.
- Archive retains the row. Repeating archive returns the existing record without touching its
  timestamp. Archived records remain readable but reject all updates with `GatewayArchivedError`.
- Unknown IDs and IDs belonging to another organization both raise `GatewayNotFoundError`.
- Lists default to excluding archived records. Use `include_archived=True` for all states or
  `status=GatewayStatus.ARCHIVED` for archived records only. Pagination uses `limit` (1–100) and
  non-negative `offset`, ordered by creation timestamp and UUID descending.

Mutations lock the gateway row before checking its state. A competing update waits for archive
to commit, re-reads the row, and rejects the archived state. Explicit slug updates use a database
savepoint so uniqueness conflicts roll back just that attempted update, not the surrounding
transaction. Neither the repository nor service commits on behalf of its caller.

Focused tests are in `apps/control_api/tests/test_gateway_lifecycle.py`: tenant isolation,
rollback ownership, lifecycle transitions, nested settings, slug conflict recovery, pagination,
and archive/update concurrency. Run with `BYOK_TEST_POSTGRES_DSN` set:

```powershell
uv run pytest apps/control_api/tests/test_gateway_lifecycle.py
```

Learning point: the repository decides **which rows** a query can touch; the lifecycle service
decides **which state changes** are allowed. The authorization layer decides **who**
may perform those operations.

## F03.8: gateway management APIs (including F03.7 role prerequisites)

All gateway management endpoints require a dashboard session and `X-Organization-ID`.
POST/PATCH/DELETE also require the session's `X-CSRF-Token`. The gateway ID in the path is
its immutable UUID, not its slug. No inference requests or gateway API keys are implemented here.

| Method | Path | Allowed roles | Success |
|---|---|---|---|
| POST | `/api/gateways` | Admin, owner | `201`, gateway detail with `inference_url` |
| GET | `/api/gateways` | Viewer, admin, owner | `200`, `{items, limit, offset}` |
| GET | `/api/gateways/{id}` | Viewer, admin, owner | `200`, gateway detail |
| PATCH | `/api/gateways/{id}` | Admin, owner | `200`, updated gateway detail |
| DELETE | `/api/gateways/{id}` | Owner | `204`, archives gateway |

Create returns a `Location` header pointing to the management resource. Successful responses
use `Cache-Control: no-store`. Lists accept `limit` (1–100), `offset` (non-negative), optional
`status` (`active`, `disabled`, `archived`), and `include_archived` (default false).
An explicit status filter takes precedence over `include_archived`.

The routes reuse the lifecycle service and response serializer. Write authorization locks the
organization row and rechecks current membership/role before touching a gateway, following the
same lock order as organization membership changes. Handlers serialize validated response data
and commit on success; failure closes and rolls back the request's database session.

| Failure | HTTP status | Domain error code when applicable |
|---|---|---|
| Missing/expired session | 401 | — |
| Role, CSRF, or origin rejected | 403 | — |
| Gateway missing or belongs to another tenant | 404 | `gateway_not_found` |
| Archived gateway updated | 409 | `gateway_archived` |
| Explicit slug already occupied | 409 | `gateway_slug_unavailable` |
| Invalid payload, UUID, tenant header, or pagination | 422 | — |

Domain errors return `{code, detail}`. Unknown organizations and non-members are rejected by
the existing tenant dependency with `404` before gateway access. DELETE is idempotent for
an already archived gateway in your organization; archived gateway details remain readable.

After signing in and defining `$browserSession` and `$tenantHeaders` as above:

```powershell
$gateway = Invoke-RestMethod -Method Post http://localhost:8001/api/gateways `
  -WebSession $browserSession -Headers $tenantHeaders -ContentType application/json `
  -Body '{"name":"Production support"}'
$gateway.inference_url
Invoke-RestMethod http://localhost:8001/api/gateways -WebSession $browserSession -Headers $tenantHeaders
Invoke-RestMethod -Method Patch "http://localhost:8001/api/gateways/$($gateway.id)" `
  -WebSession $browserSession -Headers $tenantHeaders -ContentType application/json `
  -Body '{"name":"Support v2","status":"disabled"}'
```

Inspect route schemas in `/docs`; use the PowerShell examples to send the CSRF header enforced
by middleware for mutations. API integration tests cover all three roles,
cross-tenant reads/updates/archive, CSRF, slug conflict rollback, validation, archive filtering,
stable URLs, and role rechecks. No database migration or frontend changes are needed for this slice.

Learning point: authentication proves the caller's identity, the tenant header selects their
organization, and role authorization controls the operation. All three are required at the API boundary.

## F03.9–F03.10: verification and backend handoff

F03 backend subtasks are complete. The [F03 handoff](docs/features/F03.md) records the validation
commands, test coverage, API behavior, and remaining dashboard/inference work. The final
regression file checks archived global slug reservations, removed-member sessions, and bounded
slug retry exhaustion. No frontend changes or additional migrations are required for this step.

## F04: gateway API keys

Gateway API-key creation, metadata listing, rotation/overlap, revocation, scope checks, expiry,
last-used tracking, append-only audit events, and the minimal management dashboard are implemented.
See [F04 setup and handoff](docs/features/F04.md) for migration `20261203_0004`, endpoints,
one-time secret handling, authentication examples, and tests.

The dashboard has a **Gateway API keys** panel under the selected organization. Create/select
a gateway, issue a key, save the one-time secret, then rotate/revoke using the confirmation controls.
The gateway service provides `/g/{slug}/v1/auth/check` and a scope-protected `/models` list.
F11 populates that list with available aliases. These endpoints do not call AWS or perform chat inference.

## F09: AWS Bedrock adapter

The AWS-only adapter implements Converse/ConverseStream, tools, usage, guardrail metadata,
safe errors, and static/default-chain/AssumeRole credentials. See the
[F09 handoff](docs/features/F09-AWS.md). Tests use SDK stubs and fake streams; real AWS access
is not exercised automatically. Other providers remain deferred; F12 adds public chat inference.

## F05: AWS Bedrock connections only

AWS connection CRUD, envelope-encrypted credentials, tenant/role boundaries, manual connection
tests, status tracking, and a minimal dashboard form are implemented. See
[F05 AWS setup](docs/features/F05-AWS.md) for the required provider encryption key, IAM/model
configuration, organization-specific role approvals, and migration `20261203_0005`.

In the dashboard select a gateway and use **AWS Bedrock connections**. Saving does not call AWS;
the test button makes a small, billable model request after confirmation. Automated tests use
stubs/fakes; no live AWS credentials/model access were verified. Other providers remain deferred.

## F11: model catalog and aliases

Register gateway-scoped aliases such as `fast` against a Bedrock connection and model/profile ID.
The dashboard supports creating, editing, disabling, and deleting aliases with declared capabilities.
The public `/g/{slug}/v1/models` endpoint exposes enabled aliases on healthy connections, without
revealing AWS model IDs. See the [F11 learning guide](docs/features/F11.md) for setup, endpoints,
capability limits, and tests. Apply migration `20261203_0006` with the normal upgrade command.

Alias resolution and capability preflight are connected to the F12 chat completions endpoint.

## F12: OpenAI-compatible chat completions

`POST /g/{slug}/v1/chat/completions` accepts non-streaming text and function-tool requests
using a gateway key with `inference:read`. Configure the same provider master key and operator
approvals on the gateway and control API. Docker Compose loads `.env` for both services.

```python
import os
from openai import OpenAI

client = OpenAI(base_url=os.environ["INFERENCE_URL"], api_key=os.environ["GATEWAY_KEY"])
result = client.chat.completions.create(
    model="fast",
    messages=[{"role": "user", "content": "Explain API gateways briefly."}],
    max_completion_tokens=128,
)
print(result.choices[0].message.content)
```

Use the inference URL returned by gateway creation (ending in `/g/<slug>/v1`) and an available
F11 alias. This call uses AWS and can incur charges. See the [F12 learning guide](docs/features/F12.md)
for supported options, errors, deadlines, payload limits, and cancellation behavior. Streaming is F13.


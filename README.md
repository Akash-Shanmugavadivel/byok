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
It is an internal service at this stage: the sign-in endpoint, session cookies, current-user
endpoint, and sign-out will arrive with F02.4. Registration creates only a user until the
organization bootstrap transaction in F02.5. No tenant endpoints are exposed yet.

To run PostgreSQL integration tests in PowerShell:

```powershell
$env:BYOK_TEST_POSTGRES_DSN = 'postgresql+asyncpg://byok:byok@localhost:5432/byok'
uv run pytest
```

Integration tests create and remove a unique test schema, leaving development tables alone.
Without this variable, the PostgreSQL tests are skipped. CI supplies it automatically.

Learning exercise: why is `role` stored on `memberships` instead of `users`?


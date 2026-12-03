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


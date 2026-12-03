from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from byok_config import Settings, get_settings
from byok_contracts import HealthResponse, HealthStatus
from byok_database import check_database, create_database_engine
from byok_telemetry import configure_logging, configure_telemetry
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from starlette.exceptions import HTTPException

from byok_gateway.completions import router as completion_router
from byok_gateway.http_boundary import (
    GatewayError,
    GatewayHTTPMiddleware,
    gateway_error_handler,
    http_error_handler,
    validation_error_handler,
)
from byok_gateway.key_auth import router as key_router

SERVICE_NAME = "gateway"
VERSION = "0.1.0"
ReadinessCheck = Callable[[FastAPI], Awaitable[dict[str, HealthStatus]]]


async def default_readiness_check(app: FastAPI) -> dict[str, HealthStatus]:
    components: dict[str, HealthStatus] = {}
    try:
        await check_database(app.state.database_engine)
        components["postgres"] = HealthStatus.HEALTHY
    except Exception:
        components["postgres"] = HealthStatus.UNHEALTHY
    try:
        await app.state.redis.ping()
        components["redis"] = HealthStatus.HEALTHY
    except Exception:
        components["redis"] = HealthStatus.UNHEALTHY
    return components


def create_app(
    settings: Settings | None = None, readiness_check: ReadinessCheck | None = None
) -> FastAPI:
    settings = settings or get_settings()
    readiness_check = readiness_check or default_readiness_check
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.database_engine = create_database_engine(settings.postgres_dsn.get_secret_value())
        app.state.redis = Redis.from_url(settings.redis_url.get_secret_value())
        yield
        await app.state.redis.aclose()
        await app.state.database_engine.dispose()

    app = FastAPI(title="BYOK Gateway", version=VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(GatewayHTTPMiddleware, max_body_bytes=settings.inference_max_body_bytes)
    app.add_exception_handler(GatewayError, gateway_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(HTTPException, http_error_handler)
    configure_telemetry(app, SERVICE_NAME, settings.otel_exporter_otlp_endpoint)
    app.include_router(key_router)
    app.include_router(completion_router)

    @app.get("/health/live", response_model=HealthResponse, tags=["health"])
    async def liveness() -> HealthResponse:
        return HealthResponse(status=HealthStatus.HEALTHY, service=SERVICE_NAME, version=VERSION)

    @app.get("/health/ready", response_model=HealthResponse, tags=["health"])
    async def readiness() -> Any:
        components = await readiness_check(app)
        status = (
            HealthStatus.HEALTHY
            if all(item is HealthStatus.HEALTHY for item in components.values())
            else HealthStatus.UNHEALTHY
        )
        response = HealthResponse(
            status=status,
            service=SERVICE_NAME,
            version=VERSION,
            components=components,
        )
        return JSONResponse(
            status_code=200 if status is HealthStatus.HEALTHY else 503,
            content=response.model_dump(mode="json"),
        )

    return app


app = create_app()

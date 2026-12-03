from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from byok_auth.encryption import EncryptionUnavailable
from byok_auth.sessions import SessionStore
from byok_config import Settings, get_settings
from byok_contracts import HealthResponse, HealthStatus
from byok_database import check_database, create_database_engine
from byok_database.gateway_creation import SlugUnavailableError
from byok_database.model_repository import AliasConflictError
from byok_telemetry import configure_logging, configure_telemetry
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError

from byok_control_api.gateway_service import GatewayArchivedError, GatewayNotFoundError
from byok_control_api.gateways import router as gateway_router
from byok_control_api.identity import router as identity_router
from byok_control_api.key_service import KeyNotFoundError, KeyStateError
from byok_control_api.keys import router as key_router
from byok_control_api.model_service import ModelNotFoundError
from byok_control_api.models import router as model_router
from byok_control_api.organizations import router as organization_router
from byok_control_api.provider_service import ProviderNotFoundError, ProviderStateError
from byok_control_api.providers import router as provider_router
from byok_control_api.session_auth import router as session_router
from byok_control_api.session_auth import validate_mutation

SERVICE_NAME = "control-api"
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
        app.state.session_store = SessionStore(app.state.redis, settings.session_ttl_seconds)
        yield
        await app.state.redis.aclose()
        await app.state.database_engine.dispose()

    app = FastAPI(title="BYOK Control API", version=VERSION, lifespan=lifespan)
    app.state.settings = settings
    configure_telemetry(app, SERVICE_NAME, settings.otel_exporter_otlp_endpoint)
    app.include_router(identity_router)
    app.include_router(session_router)
    app.include_router(organization_router)
    app.include_router(gateway_router)
    app.include_router(key_router)
    app.include_router(provider_router)
    app.include_router(model_router)

    async def model_error_handler(request: Request, exc: Exception) -> JSONResponse:
        status = 404 if isinstance(exc, ModelNotFoundError) else 409
        code = "model_not_found" if status == 404 else "model_alias_conflict"
        return JSONResponse(
            status_code=status,
            content={"code": code, "detail": str(exc)},
            headers={"Cache-Control": "no-store"},
        )

    for model_exception in (ModelNotFoundError, AliasConflictError):
        app.add_exception_handler(model_exception, model_error_handler)

    async def provider_error_handler(request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, ProviderNotFoundError):
            status, code, detail = 404, "provider_not_found", "Provider connection not found"
        elif isinstance(exc, ProviderStateError):
            status, code, detail = 409, "provider_state", str(exc)
        else:
            status, code, detail = (
                503,
                "provider_encryption_unavailable",
                "Provider encryption is not configured or credentials cannot be decrypted",
            )
        return JSONResponse(
            status_code=status,
            content={"code": code, "detail": detail},
            headers={"Cache-Control": "no-store"},
        )

    for provider_exception in (ProviderNotFoundError, ProviderStateError, EncryptionUnavailable):
        app.add_exception_handler(provider_exception, provider_error_handler)

    async def gateway_error_handler(request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, KeyNotFoundError):
            status, code, detail = 404, "gateway_key_not_found", "Gateway key not found"
        elif isinstance(exc, KeyStateError):
            status, code, detail = 409, "gateway_key_state", str(exc)
        elif isinstance(exc, GatewayNotFoundError):
            status, code, detail = 404, "gateway_not_found", "Gateway not found"
        elif isinstance(exc, GatewayArchivedError):
            status, code, detail = 409, "gateway_archived", "Archived gateways cannot be modified"
        else:
            status, code, detail = 409, "gateway_slug_unavailable", "Gateway slug is unavailable"
        return JSONResponse(
            status_code=status,
            content={"code": code, "detail": detail},
            headers={"Cache-Control": "no-store"},
        )

    for exception in (
        GatewayNotFoundError,
        GatewayArchivedError,
        SlugUnavailableError,
        KeyNotFoundError,
        KeyStateError,
    ):
        app.add_exception_handler(exception, gateway_error_handler)

    @app.middleware("http")
    async def session_security(request: Request, call_next: Any) -> Response:
        try:
            rejection = await validate_mutation(request)
            if rejection is not None:
                return rejection
            return await call_next(request)
        except RedisError:
            return JSONResponse(status_code=503, content={"detail": "Session service unavailable"})

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.dashboard_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Organization-ID"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Any, exc: RequestValidationError) -> JSONResponse:
        # FastAPI normally echoes invalid input. Never return password input to a client/log.
        errors = [
            {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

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

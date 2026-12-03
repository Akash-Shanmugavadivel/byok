from functools import lru_cache
from typing import Literal

from byok_contracts.gateway_urls import GatewayOrigin
from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated configuration loaded from BYOK_* environment variables.

    SecretStr prevents connection strings from being printed accidentally in logs or errors.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="BYOK_",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["development", "test", "production"] = "development"
    public_gateway_base_url: GatewayOrigin = Field(default=AnyHttpUrl("http://localhost:8000"))
    log_level: str = "INFO"
    postgres_dsn: SecretStr = Field(
        default=SecretStr("postgresql+asyncpg://byok:byok@localhost:5432/byok")
    )
    redis_url: SecretStr = Field(default=SecretStr("redis://localhost:6379/0"))
    otel_exporter_otlp_endpoint: str | None = None
    session_ttl_seconds: int = Field(default=28800, ge=60, le=604800)
    provider_master_key: SecretStr | None = None
    inference_max_body_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    bedrock_default_chain_organizations: list[str] = []
    bedrock_role_arns_by_organization: dict[str, list[str]] = {}
    dashboard_origins: list[str] = ["http://localhost:3000", "http://localhost:8001"]

    @property
    def session_cookie_name(self) -> str:
        return "__Host-byok_session" if self.environment == "production" else "byok_session"


@lru_cache
def get_settings() -> Settings:
    """Return one immutable-by-convention settings object per process."""

    return Settings()

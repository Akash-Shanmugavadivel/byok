from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StrictInt,
    StringConstraints,
    model_validator,
)

from byok_contracts.gateway_slugs import validate_slug

GatewayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
GatewaySlug = Annotated[str, AfterValidator(validate_slug)]
Timeout = Annotated[StrictInt, Field(ge=1000, le=120000)]
GatewayState = Literal["active", "disabled", "archived"]


class StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class RoutingSettings(StrictContract):
    strategy: Literal["priority"] = "priority"


class LoggingSettings(StrictContract):
    enabled: bool = True


class PrivacySettings(StrictContract):
    log_content: bool = False
    retention_days: Annotated[StrictInt, Field(ge=1, le=365)] = 7


class GatewayCreate(StrictContract):
    name: GatewayName
    slug: GatewaySlug | None = None
    timeout_ms: Timeout = 30000
    routing: RoutingSettings = Field(default_factory=RoutingSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)


class GatewayUpdate(StrictContract):
    name: GatewayName | None = None
    slug: GatewaySlug | None = None
    status: Literal["active", "disabled"] | None = None
    timeout_ms: Timeout | None = None
    routing: RoutingSettings | None = None
    logging: LoggingSettings | None = None
    privacy: PrivacySettings | None = None

    @model_validator(mode="after")
    def require_changes(self) -> "GatewayUpdate":
        if not self.model_fields_set:
            raise ValueError("Provide at least one gateway update")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Explicit null values are not supported")
        return self


class GatewayRecord(StrictContract):
    id: UUID
    organization_id: UUID
    name: str
    slug: str
    status: GatewayState
    timeout_ms: int
    routing: RoutingSettings
    logging: LoggingSettings
    privacy: PrivacySettings
    created_at: datetime
    updated_at: datetime


class GatewayDetail(GatewayRecord):
    inference_url: HttpUrl


class GatewayList(StrictContract):
    items: list[GatewayDetail]
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)

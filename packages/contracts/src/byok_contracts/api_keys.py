from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

KeyScope = Literal["inference:read", "models:read"]


def default_scopes() -> list[KeyScope]:
    return ["inference:read", "models:read"]


class KeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    scopes: list[KeyScope] = Field(default_factory=default_scopes, min_length=1, max_length=2)
    expires_at: datetime | None = None

    @field_validator("scopes")
    @classmethod
    def unique_scopes(cls, value: list[KeyScope]) -> list[KeyScope]:
        if len(set(value)) != len(value):
            raise ValueError("Duplicate scopes are not allowed")
        return value

    @field_validator("expires_at")
    @classmethod
    def future_expiry(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value <= datetime.now(UTC)):
            raise ValueError("Expiry must be a timezone-aware future timestamp")
        return value


class KeyRotate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    overlap_seconds: int = Field(default=0, ge=0, le=3600, strict=True)


class KeyMetadata(BaseModel):
    id: UUID
    gateway_id: UUID
    name: str
    prefix: str
    scopes: list[KeyScope]
    status: Literal["active", "retiring", "expired", "revoked"]
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    retire_at: datetime | None
    last_used_at: datetime | None


class KeyIssued(BaseModel):
    key: KeyMetadata
    secret: str = Field(repr=False)

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from byok_contracts.bedrock import BedrockConfig

Alias = Annotated[
    str,
    StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$"),
]


class ModelCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    streaming: bool = False
    tools: bool = False
    vision: Literal[False] = False
    json_output: Literal[False] = Field(default=False, alias="json")
    context_window: int | None = Field(default=None, ge=1, le=10000000, strict=True)


class DeploymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: Alias
    provider_id: UUID
    provider_model: str = Field(min_length=1, max_length=2048)
    capabilities: ModelCapabilities = Field(default_factory=ModelCapabilities)
    enabled: bool = True

    @field_validator("provider_model")
    @classmethod
    def model_identifier(cls, value: str) -> str:
        return BedrockConfig(model_id=value).model_id


class DeploymentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: Alias | None = None
    provider_id: UUID | None = None
    provider_model: str | None = Field(default=None, min_length=1, max_length=2048)
    capabilities: ModelCapabilities | None = None
    enabled: bool | None = None

    @field_validator("provider_model")
    @classmethod
    def model_identifier(cls, value: str | None) -> str | None:
        return BedrockConfig(model_id=value).model_id if value is not None else None

    @model_validator(mode="after")
    def require_changes(self) -> "DeploymentUpdate":
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Provide at least one non-null model update")
        return self


class DeploymentRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    gateway_id: UUID
    alias: str
    provider_id: UUID
    provider_model: str
    capabilities: ModelCapabilities
    enabled: bool
    created_at: datetime
    updated_at: datetime


class DeploymentMetadata(DeploymentRecord):
    available: bool
    unavailable_reason: str | None


class PublicModel(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: Literal["byok"] = "byok"
    capabilities: ModelCapabilities


class PublicModelList(BaseModel):
    object: Literal["list"] = "list"
    data: list[PublicModel]

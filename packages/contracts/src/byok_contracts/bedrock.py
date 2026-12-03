from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class GuardrailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: str = Field(min_length=1, max_length=256, pattern=r"^[a-zA-Z0-9:/._-]+$")
    version: str = Field(pattern=r"^(DRAFT|[1-9][0-9]*)$")


class BedrockConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: str = Field(default="us-east-1", pattern=r"^[a-z]{2}-(?:gov-)?[a-z]+-[0-9]+$")
    model_id: str = Field(min_length=1, max_length=2048, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9:/._-]*$")
    timeout_ms: int = Field(default=30000, ge=1000, le=120000, strict=True)
    guardrail: GuardrailConfig | None = None

    @field_validator("model_id")
    @classmethod
    def model_identifier(cls, value: str) -> str:
        if "://" in value or any(part in {".", ".."} for part in value.split("/")):
            raise ValueError("Use a Bedrock model or inference-profile ID, not a URL/path")
        return value


class BedrockCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    mode: Literal["static", "default_chain", "assume_role"]
    access_key_id: SecretStr | None = Field(default=None, min_length=16, max_length=128)
    secret_access_key: SecretStr | None = Field(default=None, min_length=16, max_length=256)
    session_token: SecretStr | None = Field(default=None, min_length=1, max_length=16000)
    role_arn: str | None = Field(
        default=None,
        pattern=r"^arn:(aws|aws-us-gov|aws-cn):iam::[0-9]{12}:role/[a-zA-Z0-9+=,.@_/-]+$",
        max_length=2048,
    )
    external_id: SecretStr | None = Field(default=None, min_length=1, max_length=1224)

    @model_validator(mode="after")
    def check_mode(self) -> "BedrockCredentials":
        if self.mode == "static":
            if self.access_key_id is None or self.secret_access_key is None:
                raise ValueError("Static mode requires access key ID and secret access key")
            if self.role_arn is not None or self.external_id is not None:
                raise ValueError("Role fields require AssumeRole mode")
        elif (
            self.access_key_id is not None
            or self.secret_access_key is not None
            or self.session_token is not None
        ):
            raise ValueError("Key fields require static mode")
        if self.mode == "assume_role" and self.role_arn is None:
            raise ValueError("AssumeRole requires a role ARN")
        if self.mode == "default_chain" and (
            self.role_arn is not None or self.external_id is not None
        ):
            raise ValueError("Default chain mode does not accept role fields")
        return self

    def secret_json(self) -> str:
        import json

        return json.dumps(
            {
                name: value.get_secret_value() if isinstance(value, SecretStr) else value
                for name, value in self.__dict__.items()
            }
        )


class ProviderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_type: Literal["aws_bedrock"] = "aws_bedrock"
    name: Name
    config: BedrockConfig
    credentials: BedrockCredentials


class ProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    config: BedrockConfig | None = None
    credentials: BedrockCredentials | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def changes(self) -> "ProviderUpdate":
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in self.model_fields_set
        ):
            raise ValueError("Provide at least one non-null update")
        return self


class ProviderMetadata(BaseModel):
    id: UUID
    gateway_id: UUID
    name: str
    provider_type: Literal["aws_bedrock"]
    config: BedrockConfig
    auth_mode: Literal["static", "default_chain", "assume_role"]
    credentials_configured: bool = True
    status: Literal["pending", "healthy", "degraded", "invalid", "disabled"]
    last_tested_at: datetime | None
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class ProviderTestResult(BaseModel):
    success: bool
    status: Literal["healthy", "degraded", "invalid"]
    code: str
    message: str

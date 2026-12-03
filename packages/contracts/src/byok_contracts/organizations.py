from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from byok_contracts.identity import MembershipResponse, OrganizationResponse


class OrganizationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Name must not be blank")
        return value.strip()


class OrganizationSummary(OrganizationResponse):
    role: Literal["owner", "admin", "viewer"]


class MembershipDetail(MembershipResponse):
    email: EmailStr
    display_name: str


class MembershipUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["owner", "admin", "viewer"]

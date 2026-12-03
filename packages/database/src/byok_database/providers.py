import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from byok_database.base import Base


class ProviderConnection(Base):
    __tablename__ = "provider_connections"
    __table_args__ = (
        UniqueConstraint("id", "gateway_id", "organization_id", name="uq_provider_id_gateway_org"),
        ForeignKeyConstraint(
            ["gateway_id", "organization_id"],
            ["gateways.id", "gateways.organization_id"],
            ondelete="CASCADE",
            name="fk_provider_gateway_tenant",
        ),
        CheckConstraint("provider_type = 'aws_bedrock'", name="ck_provider_type"),
        CheckConstraint(
            "status IN ('pending','healthy','degraded','invalid','disabled')",
            name="ck_provider_status",
        ),
        CheckConstraint(
            "auth_mode IN ('static','default_chain','assume_role')", name="ck_provider_auth_mode"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    gateway_id: Mapped[uuid.UUID] = mapped_column(index=True)
    provider_type: Mapped[str] = mapped_column(
        String(16), default="aws_bedrock", server_default="aws_bedrock"
    )
    name: Mapped[str] = mapped_column(String(100))
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    auth_mode: Mapped[str] = mapped_column(String(16))
    credentials_envelope: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

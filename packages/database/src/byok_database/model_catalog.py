import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from byok_database.base import Base


class ModelDeployment(Base):
    __tablename__ = "model_deployments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_id", "gateway_id", "organization_id"],
            [
                "provider_connections.id",
                "provider_connections.gateway_id",
                "provider_connections.organization_id",
            ],
            ondelete="CASCADE",
            name="fk_model_provider_tenant",
        ),
        ForeignKeyConstraint(
            ["gateway_id", "organization_id"],
            ["gateways.id", "gateways.organization_id"],
            ondelete="CASCADE",
            name="fk_model_gateway_tenant",
        ),
        UniqueConstraint("gateway_id", "alias", name="uq_model_alias_gateway"),
        CheckConstraint(
            "length(alias) BETWEEN 1 AND 64 AND alias ~ '^[a-z][a-z0-9]*([-_][a-z0-9]+)*$'",
            name="ck_model_alias",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    gateway_id: Mapped[uuid.UUID] = mapped_column(index=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(index=True)
    alias: Mapped[str] = mapped_column(String(64))
    provider_model: Mapped[str] = mapped_column(String(2048))
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

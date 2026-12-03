import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from byok_database.base import Base


class GatewayStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    ARCHIVED = "archived"


class Gateway(Base):
    __tablename__ = "gateways"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_gateways_slug"),
        UniqueConstraint("id", "organization_id", name="uq_gateways_id_organization"),
        CheckConstraint("length(trim(name)) BETWEEN 1 AND 100", name="ck_gateways_name"),
        CheckConstraint(
            "length(slug) BETWEEN 1 AND 63 AND slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name="ck_gateways_slug",
        ),
        CheckConstraint("timeout_ms BETWEEN 1000 AND 120000", name="ck_gateways_timeout"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(63))
    status: Mapped[GatewayStatus] = mapped_column(
        Enum(
            GatewayStatus,
            values_callable=lambda enum: [item.value for item in enum],
            native_enum=False,
            create_constraint=True,
            name="gateway_status",
        ),
        default=GatewayStatus.ACTIVE,
        server_default="active",
    )
    timeout_ms: Mapped[int] = mapped_column(default=30000, server_default="30000")
    routing: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=lambda: {"strategy": "priority"},
        server_default='{"strategy":"priority"}',
    )
    logging: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=lambda: {"enabled": True}, server_default='{"enabled":true}'
    )
    privacy: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=lambda: {"log_content": False, "retention_days": 7},
        server_default='{"log_content":false,"retention_days":7}',
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from byok_database.api_keys import GatewayKey


def key_status(key: GatewayKey, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    if key.revoked_at is not None or (key.retire_at is not None and key.retire_at <= now):
        return "revoked"
    if key.expires_at is not None and key.expires_at <= now:
        return "expired"
    return "retiring" if key.retire_at is not None else "active"


class KeyRepository:
    def __init__(self, session: AsyncSession, *, organization_id: UUID, gateway_id: UUID) -> None:
        self.session = session
        self.organization_id = organization_id
        self.gateway_id = gateway_id

    async def get(self, key_id: UUID, *, lock: bool = False) -> GatewayKey | None:
        query = (
            select(GatewayKey)
            .where(
                GatewayKey.organization_id == self.organization_id,
                GatewayKey.gateway_id == self.gateway_id,
                GatewayKey.id == key_id,
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def list(self, *, limit: int, offset: int) -> list[GatewayKey]:
        rows = await self.session.scalars(
            select(GatewayKey)
            .where(
                GatewayKey.organization_id == self.organization_id,
                GatewayKey.gateway_id == self.gateway_id,
            )
            .order_by(GatewayKey.created_at.desc(), GatewayKey.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(rows)

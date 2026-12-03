from uuid import UUID

from byok_contracts.gateways import GatewayCreate, GatewayUpdate
from byok_database import Gateway, GatewayStatus
from byok_database.gateway_repository import GatewayRepository
from sqlalchemy.ext.asyncio import AsyncSession


class GatewayNotFoundError(LookupError):
    """Same result for an unknown gateway and another organization's gateway."""


class GatewayArchivedError(ValueError):
    """Archived gateways are read-only and cannot be reactivated."""


class GatewayService:
    """Gateway lifecycle within a trusted organization context.

    HTTP handlers use gateway_access() for role authorization before calling this service.
    Callers commit on success or rollback on failure. Mutations lock the row so archive
    and update cannot race past the archived-state check.
    """

    def __init__(self, session: AsyncSession, *, organization_id: UUID) -> None:
        self.repository = GatewayRepository(session, organization_id=organization_id)

    async def create(self, payload: GatewayCreate) -> Gateway:
        return await self.repository.create(payload)

    async def get(self, gateway_id: UUID, *, lock: bool = False) -> Gateway:
        gateway = await self.repository.get(gateway_id, lock=lock)
        if gateway is None:
            raise GatewayNotFoundError("Gateway not found")
        return gateway

    async def list(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        status: GatewayStatus | None = None,
        include_archived: bool = False,
    ) -> list[Gateway]:
        return await self.repository.list(
            limit=limit, offset=offset, status=status, include_archived=include_archived
        )

    async def update(self, gateway_id: UUID, payload: GatewayUpdate) -> Gateway:
        gateway = await self.get(gateway_id, lock=True)
        if gateway.status == GatewayStatus.ARCHIVED:
            raise GatewayArchivedError("Archived gateways cannot be modified")
        updated = await self.repository.update(gateway_id, payload)
        if updated is None:
            raise GatewayNotFoundError("Gateway not found")
        return updated

    async def archive(self, gateway_id: UUID) -> Gateway:
        gateway = await self.get(gateway_id, lock=True)
        if gateway.status == GatewayStatus.ARCHIVED:
            return gateway  # Repeated archive is idempotent and preserves updated_at.
        archived = await self.repository.archive(gateway_id)
        if archived is None:
            raise GatewayNotFoundError("Gateway not found")
        return archived

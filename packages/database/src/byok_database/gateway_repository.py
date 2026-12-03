from uuid import UUID

from byok_contracts.gateways import GatewayCreate, GatewayUpdate
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from byok_database.gateway_creation import SlugUnavailableError, create_gateway_with_slug
from byok_database.gateways import Gateway, GatewayStatus


class GatewayRepository:
    """Tenant-scoped persistence. Callers authorize access and own the transaction."""

    def __init__(self, session: AsyncSession, *, organization_id: UUID) -> None:
        self.session = session
        self.organization_id = organization_id

    async def create(self, payload: GatewayCreate) -> Gateway:
        return await create_gateway_with_slug(
            self.session, organization_id=self.organization_id, payload=payload
        )

    async def get(self, gateway_id: UUID, *, lock: bool = False) -> Gateway | None:
        query = (
            select(Gateway)
            .where(Gateway.id == gateway_id, Gateway.organization_id == self.organization_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def list(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        status: GatewayStatus | None = None,
        include_archived: bool = False,
    ) -> list[Gateway]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Limit must be 1–100 and offset must be non-negative")
        query = select(Gateway).where(Gateway.organization_id == self.organization_id)
        if status is not None:
            query = query.where(Gateway.status == status)
        elif not include_archived:
            query = query.where(Gateway.status != GatewayStatus.ARCHIVED)
        result = await self.session.scalars(
            query.order_by(Gateway.created_at.desc(), Gateway.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return list(result)

    async def update(self, gateway_id: UUID, payload: GatewayUpdate) -> Gateway | None:
        # Select only provided top-level fields, but retain defaults inside replacement settings.
        changes = {
            key: value
            for key, value in payload.model_dump().items()
            if key in payload.model_fields_set
        }
        # Keep uniqueness failures inside a savepoint so the request transaction stays usable.
        try:
            async with self.session.begin_nested():
                return await self.session.scalar(
                    update(Gateway)
                    .where(
                        Gateway.id == gateway_id,
                        Gateway.organization_id == self.organization_id,
                        Gateway.status != GatewayStatus.ARCHIVED,
                    )
                    .values(**changes)
                    .returning(Gateway)
                    .execution_options(populate_existing=True)
                )
        except IntegrityError as exc:
            cause = getattr(exc.orig, "__cause__", None)
            if getattr(cause, "constraint_name", None) == "uq_gateways_slug":
                raise SlugUnavailableError("Gateway slug is already in use") from exc
            raise

    async def archive(self, gateway_id: UUID) -> Gateway | None:
        return await self.session.scalar(
            update(Gateway)
            .where(
                Gateway.id == gateway_id,
                Gateway.organization_id == self.organization_id,
                Gateway.status != GatewayStatus.ARCHIVED,
            )
            .values(status=GatewayStatus.ARCHIVED)
            .returning(Gateway)
            .execution_options(populate_existing=True)
        )

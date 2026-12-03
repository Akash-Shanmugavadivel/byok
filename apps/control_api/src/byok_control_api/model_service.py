from uuid import UUID

from byok_contracts.model_catalog import (
    DeploymentCreate,
    DeploymentMetadata,
    DeploymentRecord,
    DeploymentUpdate,
)
from byok_database import GatewayStatus, ModelDeployment, ProviderConnection
from byok_database.gateway_repository import GatewayRepository
from byok_database.model_repository import ModelRepository, availability
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from byok_control_api.gateway_service import GatewayArchivedError, GatewayNotFoundError


class ModelNotFoundError(LookupError):
    pass


class ModelService:
    def __init__(self, session: AsyncSession, *, organization_id: UUID, gateway_id: UUID) -> None:
        self.session, self.organization_id, self.gateway_id = session, organization_id, gateway_id
        self.repository = ModelRepository(
            session, organization_id=organization_id, gateway_id=gateway_id
        )

    async def gateway(self, *, mutable: bool = False) -> None:
        gateway = await GatewayRepository(self.session, organization_id=self.organization_id).get(
            self.gateway_id, lock=mutable
        )
        if gateway is None:
            raise GatewayNotFoundError("Gateway not found")
        if mutable and gateway.status == GatewayStatus.ARCHIVED:
            raise GatewayArchivedError("Archived gateway models cannot be modified")

    async def provider(self, provider_id: UUID) -> ProviderConnection:
        provider = await self.session.scalar(
            select(ProviderConnection).where(
                ProviderConnection.id == provider_id,
                ProviderConnection.organization_id == self.organization_id,
                ProviderConnection.gateway_id == self.gateway_id,
            )
        )
        if provider is None:
            raise ModelNotFoundError("Model provider connection not found")
        return provider

    async def get(self, identifier: UUID, *, lock: bool = False) -> ModelDeployment:
        model = await self.repository.get(identifier, lock=lock)
        if model is None:
            raise ModelNotFoundError("Model deployment not found")
        return model

    async def metadata(self, model: ModelDeployment) -> DeploymentMetadata:
        provider = await self.provider(model.provider_id)
        gateway = await GatewayRepository(self.session, organization_id=self.organization_id).get(
            self.gateway_id
        )
        if gateway is None:
            raise GatewayNotFoundError("Gateway not found")
        reason = availability(model, provider.status, gateway.status)
        return DeploymentMetadata(
            **DeploymentRecord.model_validate(model).model_dump(by_alias=True),
            available=reason is None,
            unavailable_reason=reason,
        )

    async def create(self, payload: DeploymentCreate) -> DeploymentMetadata:
        await self.gateway(mutable=True)
        await self.provider(payload.provider_id)
        return await self.metadata(await self.repository.create(payload))

    async def list(self, *, limit: int, offset: int) -> list[DeploymentMetadata]:
        await self.gateway()
        return await self.repository.list(limit=limit, offset=offset)

    async def read(self, identifier: UUID) -> DeploymentMetadata:
        await self.gateway()
        return await self.metadata(await self.get(identifier))

    async def update(self, identifier: UUID, payload: DeploymentUpdate) -> DeploymentMetadata:
        await self.gateway(mutable=True)
        await self.get(identifier, lock=True)
        if payload.provider_id is not None:
            await self.provider(payload.provider_id)
        model = await self.repository.update(identifier, payload)
        if model is None:
            raise ModelNotFoundError("Model deployment not found")
        return await self.metadata(model)

    async def delete(self, identifier: UUID) -> None:
        await self.gateway(mutable=True)
        await self.session.delete(await self.get(identifier, lock=True))
        await self.session.flush()

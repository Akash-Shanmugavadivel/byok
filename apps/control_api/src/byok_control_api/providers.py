from typing import Annotated
from uuid import UUID

from byok_bedrock import BedrockAdapter
from byok_contracts.bedrock import (
    ProviderCreate,
    ProviderMetadata,
    ProviderTestResult,
    ProviderUpdate,
)
from fastapi import APIRouter, Depends, Query, Request

from byok_control_api.gateway_permissions import GatewayAction, gateway_access
from byok_control_api.gateway_service import GatewayService
from byok_control_api.identity import Session
from byok_control_api.provider_service import AdapterFactory, ProviderService, provider_metadata
from byok_control_api.tenancy import Tenant

router = APIRouter(prefix="/api/gateways/{id}/providers", tags=["AWS Bedrock connections"])
Reader = Annotated[GatewayService, Depends(gateway_access(GatewayAction.READ))]
Writer = Annotated[GatewayService, Depends(gateway_access(GatewayAction.UPDATE))]


def adapter_factory() -> AdapterFactory:
    return BedrockAdapter


def service(
    session: Session, tenant: Tenant, identifier: UUID, request: Request
) -> ProviderService:
    return ProviderService(
        session,
        organization_id=tenant.organization_id,
        gateway_id=identifier,
        settings=request.app.state.settings,
    )


@router.post("", response_model=ProviderMetadata, status_code=201)
async def create_provider(
    id: UUID,
    payload: ProviderCreate,
    authorized: Writer,
    session: Session,
    tenant: Tenant,
    request: Request,
) -> ProviderMetadata:
    connection = await service(session, tenant, id, request).create(payload)
    result = provider_metadata(connection)
    await session.commit()
    return result


@router.get("", response_model=list[ProviderMetadata])
async def list_providers(
    id: UUID,
    authorized: Reader,
    session: Session,
    tenant: Tenant,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ProviderMetadata]:
    return [
        provider_metadata(row)
        for row in await service(session, tenant, id, request).list(limit=limit, offset=offset)
    ]


@router.get("/{provider_id}", response_model=ProviderMetadata)
async def read_provider(
    id: UUID,
    provider_id: UUID,
    authorized: Reader,
    session: Session,
    tenant: Tenant,
    request: Request,
) -> ProviderMetadata:
    provider_service = service(session, tenant, id, request)
    await provider_service.gateway()
    return provider_metadata(await provider_service.get(provider_id))


@router.patch("/{provider_id}", response_model=ProviderMetadata)
async def update_provider(
    id: UUID,
    provider_id: UUID,
    payload: ProviderUpdate,
    authorized: Writer,
    session: Session,
    tenant: Tenant,
    request: Request,
) -> ProviderMetadata:
    result = provider_metadata(
        await service(session, tenant, id, request).update(provider_id, payload)
    )
    await session.commit()
    return result


@router.delete("/{provider_id}", status_code=204)
async def delete_provider(
    id: UUID,
    provider_id: UUID,
    authorized: Writer,
    session: Session,
    tenant: Tenant,
    request: Request,
) -> None:
    await service(session, tenant, id, request).delete(provider_id)
    await session.commit()


@router.post("/{provider_id}/test", response_model=ProviderTestResult)
async def test_provider(
    id: UUID,
    provider_id: UUID,
    authorized: Writer,
    session: Session,
    tenant: Tenant,
    request: Request,
    factory: Annotated[AdapterFactory, Depends(adapter_factory)],
) -> ProviderTestResult:
    result = await service(session, tenant, id, request).test(provider_id, factory)
    await session.commit()
    return result

from typing import Annotated
from uuid import UUID

from byok_contracts.model_catalog import DeploymentCreate, DeploymentMetadata, DeploymentUpdate
from fastapi import APIRouter, Depends, Query

from byok_control_api.gateway_permissions import GatewayAction, gateway_access
from byok_control_api.gateway_service import GatewayService
from byok_control_api.identity import Session
from byok_control_api.model_service import ModelService
from byok_control_api.tenancy import Tenant

router = APIRouter(prefix="/api/gateways/{id}/models", tags=["model catalog"])
Reader = Annotated[GatewayService, Depends(gateway_access(GatewayAction.READ))]
Writer = Annotated[GatewayService, Depends(gateway_access(GatewayAction.UPDATE))]


def service(session: Session, tenant: Tenant, gateway_id: UUID) -> ModelService:
    return ModelService(session, organization_id=tenant.organization_id, gateway_id=gateway_id)


@router.post("", response_model=DeploymentMetadata, status_code=201)
async def register_model(
    id: UUID, payload: DeploymentCreate, authorized: Writer, session: Session, tenant: Tenant
) -> DeploymentMetadata:
    result = await service(session, tenant, id).create(payload)
    await session.commit()
    return result


@router.get("", response_model=list[DeploymentMetadata])
async def list_models(
    id: UUID,
    authorized: Reader,
    session: Session,
    tenant: Tenant,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[DeploymentMetadata]:
    return await service(session, tenant, id).list(limit=limit, offset=offset)


@router.get("/{model_id}", response_model=DeploymentMetadata)
async def read_model(
    id: UUID, model_id: UUID, authorized: Reader, session: Session, tenant: Tenant
) -> DeploymentMetadata:
    return await service(session, tenant, id).read(model_id)


@router.patch("/{model_id}", response_model=DeploymentMetadata)
async def update_model(
    id: UUID,
    model_id: UUID,
    payload: DeploymentUpdate,
    authorized: Writer,
    session: Session,
    tenant: Tenant,
) -> DeploymentMetadata:
    result = await service(session, tenant, id).update(model_id, payload)
    await session.commit()
    return result


@router.delete("/{model_id}", status_code=204)
async def delete_model(
    id: UUID, model_id: UUID, authorized: Writer, session: Session, tenant: Tenant
) -> None:
    await service(session, tenant, id).delete(model_id)
    await session.commit()

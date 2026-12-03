from typing import Annotated
from uuid import UUID

from byok_contracts.api_keys import KeyCreate, KeyIssued, KeyMetadata, KeyRotate
from fastapi import APIRouter, Depends, Query

from byok_control_api.gateway_permissions import GatewayAction, gateway_access
from byok_control_api.gateway_service import GatewayService
from byok_control_api.identity import Session
from byok_control_api.key_service import KeyService
from byok_control_api.tenancy import Tenant

router = APIRouter(prefix="/api/gateways/{id}/keys", tags=["gateway keys"])
Reader = Annotated[GatewayService, Depends(gateway_access(GatewayAction.READ))]
Writer = Annotated[GatewayService, Depends(gateway_access(GatewayAction.UPDATE))]


def service(session: Session, tenant: Tenant, gateway_id: UUID) -> KeyService:
    return KeyService(
        session,
        organization_id=tenant.organization_id,
        gateway_id=gateway_id,
        actor_id=tenant.user_id,
    )


@router.post("", response_model=KeyIssued, status_code=201)
async def create_key(
    id: UUID, payload: KeyCreate, authorized: Writer, session: Session, tenant: Tenant
) -> KeyIssued:
    result = await service(session, tenant, id).create(payload)
    await session.commit()
    return result


@router.get("", response_model=list[KeyMetadata])
async def list_keys(
    id: UUID,
    authorized: Reader,
    session: Session,
    tenant: Tenant,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[KeyMetadata]:
    return await service(session, tenant, id).list(limit=limit, offset=offset)


@router.post("/{key_id}/rotate", response_model=KeyIssued)
async def rotate_key(
    id: UUID, key_id: UUID, payload: KeyRotate, authorized: Writer, session: Session, tenant: Tenant
) -> KeyIssued:
    result = await service(session, tenant, id).rotate(
        key_id, overlap_seconds=payload.overlap_seconds
    )
    await session.commit()
    return result


@router.delete("/{key_id}", status_code=204)
async def revoke_key(
    id: UUID, key_id: UUID, authorized: Writer, session: Session, tenant: Tenant
) -> None:
    await service(session, tenant, id).revoke(key_id)
    await session.commit()

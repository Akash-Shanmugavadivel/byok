from typing import Annotated
from uuid import UUID

from byok_contracts.gateways import GatewayCreate, GatewayDetail, GatewayList, GatewayUpdate
from byok_database import GatewayStatus
from fastapi import APIRouter, Depends, Query, Request, Response

from byok_control_api.gateway_permissions import GatewayAction, gateway_access
from byok_control_api.gateway_responses import gateway_detail
from byok_control_api.gateway_service import GatewayService
from byok_control_api.identity import Session

router = APIRouter(prefix="/api/gateways", tags=["gateways"])
Reader = Annotated[GatewayService, Depends(gateway_access(GatewayAction.READ))]
Creator = Annotated[GatewayService, Depends(gateway_access(GatewayAction.CREATE))]
Writer = Annotated[GatewayService, Depends(gateway_access(GatewayAction.UPDATE))]
Archiver = Annotated[GatewayService, Depends(gateway_access(GatewayAction.ARCHIVE))]


@router.post("", response_model=GatewayDetail, status_code=201)
async def create_gateway(
    payload: GatewayCreate, service: Creator, session: Session, request: Request, response: Response
) -> GatewayDetail:
    gateway = await service.create(payload)
    result = gateway_detail(gateway, request.app.state.settings)
    await session.commit()
    response.headers["Location"] = f"/api/gateways/{result.id}"
    return result


@router.get("", response_model=GatewayList)
async def list_gateways(
    service: Reader,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: GatewayStatus | None = None,
    include_archived: bool = False,
) -> GatewayList:
    rows = await service.list(
        limit=limit, offset=offset, status=status, include_archived=include_archived
    )
    return GatewayList(
        items=[gateway_detail(row, request.app.state.settings) for row in rows],
        limit=limit,
        offset=offset,
    )


@router.get("/{id}", response_model=GatewayDetail)
async def read_gateway(id: UUID, service: Reader, request: Request) -> GatewayDetail:
    return gateway_detail(await service.get(id), request.app.state.settings)


@router.patch("/{id}", response_model=GatewayDetail)
async def update_gateway(
    id: UUID, payload: GatewayUpdate, service: Writer, session: Session, request: Request
) -> GatewayDetail:
    result = gateway_detail(await service.update(id, payload), request.app.state.settings)
    await session.commit()
    return result


@router.delete("/{id}", status_code=204)
async def archive_gateway(id: UUID, service: Archiver, session: Session) -> None:
    await service.archive(id)
    await session.commit()

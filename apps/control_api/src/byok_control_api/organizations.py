from typing import Annotated
from uuid import UUID

from byok_contracts.identity import MembershipResponse, OrganizationResponse
from byok_contracts.organizations import (
    MembershipDetail,
    MembershipUpdate,
    OrganizationSummary,
    OrganizationUpdate,
)
from byok_database import MembershipRole
from byok_database.tenancy import TenantRepository, organizations_for_user
from fastapi import APIRouter, Depends, HTTPException, Query, Response

from byok_control_api.identity import Session
from byok_control_api.session_auth import CurrentUser
from byok_control_api.tenancy import (
    Permission,
    Tenant,
    TenantContext,
    TenantService,
    require_permission,
)

router = APIRouter(prefix="/api/organizations", tags=["organizations"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


async def selected_organization(organization_id: UUID, tenant: Tenant) -> TenantContext:
    if organization_id != tenant.organization_id:
        raise HTTPException(status_code=404, detail="Organization not found")
    require_permission(tenant, Permission.READ)
    return tenant


SelectedTenant = Annotated[TenantContext, Depends(selected_organization)]


@router.get("", response_model=list[OrganizationSummary])
async def list_organizations(
    user: CurrentUser, session: Session, response: Response, limit: Limit = 100, offset: Offset = 0
) -> list[OrganizationSummary]:
    response.headers["Cache-Control"] = "no-store"
    rows = await organizations_for_user(session, user_id=user.id, limit=limit, offset=offset)
    return [
        OrganizationSummary(
            **OrganizationResponse.model_validate(organization).model_dump(), role=role
        )
        for organization, role in rows
    ]


@router.get("/{organization_id}", response_model=OrganizationResponse)
async def read_organization(
    tenant: SelectedTenant, session: Session, response: Response
) -> OrganizationResponse:
    response.headers["Cache-Control"] = "no-store"
    organization = await TenantRepository(
        session, organization_id=tenant.organization_id
    ).organization()
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return OrganizationResponse.model_validate(organization)


@router.patch("/{organization_id}", response_model=OrganizationResponse)
async def update_organization(
    payload: OrganizationUpdate, tenant: SelectedTenant, session: Session, response: Response
) -> OrganizationResponse:
    response.headers["Cache-Control"] = "no-store"
    service = TenantService(session, tenant)
    await service.rename(payload.name)
    result = OrganizationResponse.model_validate(await service.repository.organization())
    await session.commit()
    return result


@router.delete("/{organization_id}", status_code=204)
async def delete_organization(tenant: SelectedTenant, session: Session) -> None:
    await TenantService(session, tenant).delete()
    await session.commit()


@router.get("/{organization_id}/members", response_model=list[MembershipDetail])
async def list_members(
    tenant: SelectedTenant,
    session: Session,
    response: Response,
    limit: Limit = 100,
    offset: Offset = 0,
) -> list[MembershipDetail]:
    response.headers["Cache-Control"] = "no-store"
    rows = await TenantRepository(session, organization_id=tenant.organization_id).member_details(
        limit=limit, offset=offset
    )
    return [
        MembershipDetail(
            **MembershipResponse.model_validate(membership).model_dump(),
            email=user.email,
            display_name=user.display_name,
        )
        for membership, user in rows
    ]


@router.patch("/{organization_id}/members/{user_id}", response_model=MembershipResponse)
async def update_membership(
    user_id: UUID,
    payload: MembershipUpdate,
    tenant: SelectedTenant,
    session: Session,
    response: Response,
) -> MembershipResponse:
    response.headers["Cache-Control"] = "no-store"
    service = TenantService(session, tenant)
    await service.change_member(user_id, MembershipRole(payload.role))
    result = MembershipResponse.model_validate(await service.repository.membership(user_id=user_id))
    await session.commit()
    return result


@router.delete("/{organization_id}/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, tenant: SelectedTenant, session: Session) -> None:
    await TenantService(session, tenant).change_member(user_id, None)
    await session.commit()

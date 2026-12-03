from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from byok_database import MembershipRole
from byok_database.tenancy import TenantRepository
from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from byok_control_api.identity import Session
from byok_control_api.session_auth import CurrentUser


class Permission(StrEnum):
    READ = "read"
    UPDATE_SETTINGS = "update_settings"
    MANAGE_MEMBERS = "manage_members"
    DELETE_ORGANIZATION = "delete_organization"


ROLE_PERMISSIONS = {
    MembershipRole.VIEWER: frozenset({Permission.READ}),
    MembershipRole.ADMIN: frozenset(
        {Permission.READ, Permission.UPDATE_SETTINGS, Permission.MANAGE_MEMBERS}
    ),
    MembershipRole.OWNER: frozenset(Permission),
}


@dataclass(frozen=True)
class TenantContext:
    organization_id: UUID
    user_id: UUID
    role: MembershipRole


async def resolve_tenant(
    user: CurrentUser,
    session: Session,
    selected_organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
) -> TenantContext:
    repository = TenantRepository(session, organization_id=selected_organization_id)
    membership = await repository.membership(user_id=user.id)
    if membership is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return TenantContext(selected_organization_id, user.id, membership.role)


Tenant = Annotated[TenantContext, Depends(resolve_tenant)]


def require_permission(context: TenantContext, permission: Permission) -> None:
    if permission not in ROLE_PERMISSIONS[context.role]:
        raise HTTPException(status_code=403, detail="Insufficient organization permissions")


class TenantService:
    """Authorization boundary for tenant mutations; rechecks roles while holding an org lock.

    Serialize membership mutations on the organization row to protect the last owner.
    Callers commit/rollback the request transaction after using this service.
    """

    def __init__(self, session: AsyncSession, context: TenantContext) -> None:
        self.repository = TenantRepository(session, organization_id=context.organization_id)
        self.context = context

    async def authorize(self, permission: Permission) -> TenantContext:
        if await self.repository.organization(lock=True) is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        membership = await self.repository.membership(user_id=self.context.user_id)
        if membership is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        current = TenantContext(self.context.organization_id, self.context.user_id, membership.role)
        require_permission(current, permission)
        return current

    async def rename(self, name: str) -> None:
        await self.authorize(Permission.UPDATE_SETTINGS)
        if not 1 <= len(name.strip()) <= 100:
            raise HTTPException(status_code=422, detail="Name must contain 1–100 characters")
        await self.repository.rename(name=name.strip())

    async def change_member(self, user_id: UUID, role: MembershipRole | None) -> None:
        actor = await self.authorize(Permission.MANAGE_MEMBERS)
        target = await self.repository.membership(user_id=user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Member not found")
        if actor.role != MembershipRole.OWNER and (
            target.role != MembershipRole.VIEWER or role not in {MembershipRole.VIEWER, None}
        ):
            raise HTTPException(status_code=403, detail="Only owners may manage elevated roles")
        if (
            target.role == MembershipRole.OWNER
            and role != MembershipRole.OWNER
            and await self.repository.owner_count() <= 1
        ):
            raise HTTPException(status_code=409, detail="Organization must retain an owner")
        if role is None:
            await self.repository.remove_member(user_id=user_id)
        else:
            await self.repository.change_role(user_id=user_id, role=role)

    async def delete(self) -> None:
        await self.authorize(Permission.DELETE_ORGANIZATION)
        await self.repository.delete_organization()

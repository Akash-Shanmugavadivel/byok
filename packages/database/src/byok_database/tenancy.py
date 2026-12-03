from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from byok_database.models import Membership, MembershipRole, Organization, User


async def organizations_for_user(
    session: AsyncSession, *, user_id: UUID, limit: int, offset: int
) -> list[tuple[Organization, MembershipRole]]:
    """Authenticated organization discovery, before a tenant can be selected."""
    rows = await session.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == user_id)
        .order_by(Organization.name, Organization.id)
        .limit(limit)
        .offset(offset)
    )
    return [(organization, role) for organization, role in rows]


class TenantRepository:
    """Every tenant query is scoped to an explicitly supplied organization ID.

    Authentication/global user identity queries are separate from tenant-owned data.
    Methods flush changes; application services own transaction commit/rollback.
    """

    def __init__(self, session: AsyncSession, *, organization_id: UUID) -> None:
        self.session = session
        self.organization_id = organization_id

    async def organization(self, *, lock: bool = False) -> Organization | None:
        query = select(Organization).where(Organization.id == self.organization_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(query)

    async def membership(self, *, user_id: UUID) -> Membership | None:
        return await self.session.scalar(
            select(Membership)
            .where(
                Membership.organization_id == self.organization_id,
                Membership.user_id == user_id,
            )
            .execution_options(populate_existing=True)
        )

    async def members(self) -> list[Membership]:
        result = await self.session.scalars(
            select(Membership).where(Membership.organization_id == self.organization_id)
        )
        return list(result)

    async def owner_count(self) -> int:
        return int(
            await self.session.scalar(
                select(func.count())
                .select_from(Membership)
                .where(
                    Membership.organization_id == self.organization_id,
                    Membership.role == MembershipRole.OWNER,
                )
            )
            or 0
        )

    async def member_details(self, *, limit: int, offset: int) -> list[tuple[Membership, User]]:
        rows = await self.session.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.organization_id == self.organization_id)
            .order_by(Membership.created_at, Membership.id)
            .limit(limit)
            .offset(offset)
        )
        return [(membership, user) for membership, user in rows]

    async def rename(self, *, name: str) -> Organization | None:
        organization = await self.organization()
        if organization:
            organization.name = name
            await self.session.flush()
        return organization

    async def change_role(self, *, user_id: UUID, role: MembershipRole) -> Membership | None:
        membership = await self.membership(user_id=user_id)
        if membership:
            membership.role = role
            await self.session.flush()
        return membership

    async def remove_member(self, *, user_id: UUID) -> bool:
        membership = await self.membership(user_id=user_id)
        if membership is None:
            return False
        await self.session.delete(membership)
        await self.session.flush()
        return True

    async def delete_organization(self) -> bool:
        organization = await self.organization()
        if organization is None:
            return False
        await self.session.delete(organization)
        await self.session.flush()
        return True

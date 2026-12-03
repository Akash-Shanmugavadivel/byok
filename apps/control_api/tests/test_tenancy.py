import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from byok_control_api.identity import get_session
from byok_control_api.main import create_app
from byok_control_api.session_auth import get_current_user
from byok_control_api.tenancy import (
    Permission,
    Tenant,
    TenantContext,
    TenantService,
    require_permission,
)
from byok_database import Membership, MembershipRole, Organization, User
from byok_database.tenancy import TenantRepository
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session


@pytest.fixture
async def tenant_data(database_session: AsyncSession) -> tuple[list[User], list[Organization]]:
    users = [
        User(email=f"{role}@example.com", display_name=role, password_hash="test-only")
        for role in ("owner", "admin", "viewer", "outsider")
    ]
    orgs = [Organization(name="A"), Organization(name="B")]
    database_session.add_all([*users, *orgs])
    await database_session.flush()
    for user, role in zip(users[:3], MembershipRole, strict=True):
        database_session.add(Membership(user_id=user.id, organization_id=orgs[0].id, role=role))
    database_session.add(
        Membership(user_id=users[3].id, organization_id=orgs[1].id, role=MembershipRole.OWNER)
    )
    await database_session.commit()
    return users, orgs


async def test_bootstrap_rollback(database_session: AsyncSession) -> None:
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield database_session

    def reject_membership(*args: Any) -> None:
        raise IntegrityError("forced membership failure", {}, Exception("test"))

    app.dependency_overrides[get_session] = override_session
    event.listen(Membership, "before_insert", reject_membership)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            result = await client.post(
                "/api/auth/register",
                json={
                    "email": "atomic@example.com",
                    "display_name": "Atomic",
                    "password": "long-secret-password",
                    "organization_name": "Atomic org",
                },
            )
            assert result.status_code == 409
    finally:
        event.remove(Membership, "before_insert", reject_membership)
    for model in (User, Organization, Membership):
        assert await database_session.scalar(select(func.count()).select_from(model)) == 0


async def test_tenant_boundary(
    database_session: AsyncSession, tenant_data: tuple[list[User], list[Organization]]
) -> None:
    users, orgs = tenant_data
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield database_session

    async def current_user() -> User:
        return users[0]

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = current_user

    # Test routes exercise the dependency that F02.9 tenant APIs will share.
    @app.api_route("/_test/tenant", methods=["GET", "PATCH", "DELETE"])
    async def tenant_probe(tenant: Tenant) -> dict[str, str]:
        return {"organization_id": str(tenant.organization_id), "role": tenant.role}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/_test/tenant")).status_code == 422
        assert (
            await client.get("/_test/tenant", headers={"X-Organization-ID": "bad"})
        ).status_code == 422
        for method in ("GET", "PATCH", "DELETE"):
            for target in (orgs[1].id, uuid4()):
                result = await client.request(
                    method, "/_test/tenant", headers={"X-Organization-ID": str(target)}
                )
                assert result.status_code == 404
        allowed = await client.get("/_test/tenant", headers={"X-Organization-ID": str(orgs[0].id)})
        assert allowed.json()["role"] == "owner"
    repository = TenantRepository(database_session, organization_id=orgs[0].id)
    assert await repository.membership(user_id=users[3].id) is None
    assert not await repository.remove_member(user_id=users[3].id)
    assert await repository.change_role(user_id=users[3].id, role=MembershipRole.VIEWER) is None
    assert {member.user_id for member in await repository.members()} == {
        user.id for user in users[:3]
    }


@pytest.mark.parametrize("role", list(MembershipRole))
@pytest.mark.parametrize("permission", list(Permission))
def test_permissions(role: MembershipRole, permission: Permission) -> None:
    context = TenantContext(uuid4(), uuid4(), role)
    allowed = (
        role == MembershipRole.OWNER
        or permission == Permission.READ
        or (role == MembershipRole.ADMIN and permission != Permission.DELETE_ORGANIZATION)
    )
    if allowed:
        require_permission(context, permission)
    else:
        with pytest.raises(HTTPException) as error:
            require_permission(context, permission)
        assert error.value.status_code == 403


async def test_mutation_permissions_and_owner_protection(
    database_session: AsyncSession, tenant_data: tuple[list[User], list[Organization]]
) -> None:
    users, orgs = tenant_data

    def service(index: int, role: MembershipRole) -> TenantService:
        return TenantService(database_session, TenantContext(orgs[0].id, users[index].id, role))

    viewer = service(2, MembershipRole.VIEWER)
    for operation in (
        viewer.rename("Forbidden"),
        viewer.delete(),
        viewer.change_member(users[2].id, MembershipRole.ADMIN),
    ):
        with pytest.raises(HTTPException) as error:
            await operation
        assert error.value.status_code == 403
    admin = service(1, MembershipRole.ADMIN)
    await admin.rename("Updated")
    organization = await admin.repository.organization()
    assert organization is not None and organization.name == "Updated"
    for target, role in (
        (users[0].id, None),
        (users[1].id, MembershipRole.OWNER),
        (users[2].id, MembershipRole.ADMIN),
    ):
        with pytest.raises(HTTPException) as error:
            await admin.change_member(target, role)
        assert error.value.status_code == 403
    with pytest.raises(HTTPException):
        await admin.delete()
    owner = service(0, MembershipRole.OWNER)
    for role in (None, MembershipRole.ADMIN):
        with pytest.raises(HTTPException) as error:
            await owner.change_member(users[0].id, role)
        assert error.value.status_code == 409
    outsider = service(3, MembershipRole.OWNER)
    for operation in (outsider.rename("Breach"), outsider.delete()):
        with pytest.raises(HTTPException) as error:
            await operation
        assert error.value.status_code == 404
    await owner.change_member(users[1].id, MembershipRole.OWNER)
    await owner.change_member(users[0].id, MembershipRole.VIEWER)
    # The original context says owner but authorization must use the current database role.
    with pytest.raises(HTTPException) as error:
        await owner.rename("Stale permission")
    assert error.value.status_code == 403
    promoted = service(1, MembershipRole.OWNER)
    await promoted.change_member(users[2].id, None)
    await database_session.commit()
    assert await promoted.repository.membership(user_id=users[2].id) is None
    await promoted.delete()
    await database_session.commit()
    assert await promoted.repository.organization() is None
    other = TenantRepository(database_session, organization_id=orgs[1].id)
    other_org = await other.organization()
    assert other_org is not None and other_org.name == "B"
    assert await other.owner_count() == 1


async def test_concurrent_owner_demotions(
    database_session: AsyncSession, tenant_data: tuple[list[User], list[Organization]]
) -> None:
    users, orgs = tenant_data
    repository = TenantRepository(database_session, organization_id=orgs[0].id)
    await repository.change_role(user_id=users[1].id, role=MembershipRole.OWNER)
    await database_session.commit()
    organization_id = orgs[0].id
    user_ids = [users[0].id, users[1].id]

    async def demote(user_id: UUID) -> int:
        async with AsyncSession(database_session.bind, expire_on_commit=False) as session:
            service = TenantService(
                session, TenantContext(organization_id, user_id, MembershipRole.OWNER)
            )
            try:
                await service.change_member(user_id, MembershipRole.VIEWER)
                await session.commit()
                return 200
            except HTTPException as error:
                await session.rollback()
                return error.status_code

    assert sorted(await asyncio.gather(*(demote(user_id) for user_id in user_ids))) == [200, 409]
    assert await repository.owner_count() == 1

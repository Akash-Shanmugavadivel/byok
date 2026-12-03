import asyncio
from uuid import uuid4

import pytest
from byok_config import Settings
from byok_contracts.gateways import GatewayCreate, GatewayUpdate, PrivacySettings
from byok_control_api.gateway_responses import gateway_detail
from byok_control_api.gateway_service import (
    GatewayArchivedError,
    GatewayNotFoundError,
    GatewayService,
)
from byok_database import GatewayStatus, Organization
from byok_database.gateway_creation import SlugUnavailableError
from byok_database.gateway_repository import GatewayRepository
from sqlalchemy.ext.asyncio import AsyncSession
from test_identity_api import database_session as database_session


@pytest.fixture
async def services(database_session: AsyncSession) -> tuple[GatewayService, GatewayService]:
    organizations = [Organization(name="A"), Organization(name="B")]
    database_session.add_all(organizations)
    await database_session.flush()
    return (
        GatewayService(database_session, organization_id=organizations[0].id),
        GatewayService(database_session, organization_id=organizations[1].id),
    )


async def test_tenant_scoped_gateway_operations(
    database_session: AsyncSession,
    services: tuple[GatewayService, GatewayService],
) -> None:
    own, foreign = services
    gateway = await own.create(GatewayCreate(name="Support"))
    foreign_gateway = await foreign.create(GatewayCreate(name="Foreign"))
    repository = foreign.repository
    assert await repository.get(gateway.id) is None
    assert await repository.update(gateway.id, GatewayUpdate(name="Breach")) is None
    assert await repository.archive(gateway.id) is None
    assert [row.id for row in await foreign.list()] == [foreign_gateway.id]
    for gateway_id in (gateway.id, uuid4()):
        with pytest.raises(GatewayNotFoundError):
            await foreign.get(gateway_id)
        with pytest.raises(GatewayNotFoundError):
            await foreign.update(gateway_id, GatewayUpdate(status="disabled"))
        with pytest.raises(GatewayNotFoundError):
            await foreign.archive(gateway_id)
    unchanged = await own.get(gateway.id)
    assert unchanged.name == "Support" and unchanged.status == GatewayStatus.ACTIVE
    # The service never commits: callers can roll back creation and all changes.
    organization_id = own.repository.organization_id
    await database_session.rollback()
    assert await GatewayRepository(database_session, organization_id=organization_id).list() == []


async def test_gateway_lifecycle(services: tuple[GatewayService, GatewayService]) -> None:
    service, _ = services
    gateway = await service.create(GatewayCreate(name="Production Support"))
    identifier, original_slug = gateway.id, gateway.slug
    settings = Settings(public_gateway_base_url="https://api.example.com")
    original_url = gateway_detail(gateway, settings).inference_url
    changed = await service.update(
        identifier,
        GatewayUpdate(
            name="Renamed",
            timeout_ms=45000,
            logging={"enabled": False},
            privacy=PrivacySettings(log_content=True, retention_days=30),
        ),
    )
    assert changed.id == identifier and changed.slug == original_slug
    assert gateway_detail(changed, settings).inference_url == original_url
    assert changed.timeout_ms == 45000 and changed.logging == {"enabled": False}
    # Nested settings replace the object, including defaults omitted from the patch.
    changed = await service.update(identifier, GatewayUpdate(privacy={"retention_days": 10}))
    assert changed.privacy == {"log_content": False, "retention_days": 10}
    assert changed.timeout_ms == 45000 and changed.logging == {"enabled": False}
    for state in ("disabled", "active"):
        changed = await service.update(identifier, GatewayUpdate(status=state))
        assert changed.status == state
    changed = await service.update(identifier, GatewayUpdate(slug="explicit-new-slug"))
    assert changed.id == identifier and changed.name == "Renamed"
    assert str(gateway_detail(changed, settings).inference_url).endswith("/g/explicit-new-slug/v1")
    archived = await service.archive(identifier)
    assert archived.status == GatewayStatus.ARCHIVED
    updated_at = archived.updated_at
    assert (await service.archive(identifier)).updated_at == updated_at
    assert await service.list() == []
    assert [row.id for row in await service.list(include_archived=True)] == [identifier]
    assert [row.id for row in await service.list(status=GatewayStatus.ARCHIVED)] == [identifier]
    for patch in (
        GatewayUpdate(name="No"),
        GatewayUpdate(status="active"),
        GatewayUpdate(slug="cannot-change"),
    ):
        with pytest.raises(GatewayArchivedError):
            await service.update(identifier, patch)
    with pytest.raises(SlugUnavailableError):
        await service.create(GatewayCreate(name="Reserved", slug="explicit-new-slug"))
    assert (await service.get(identifier)).slug == "explicit-new-slug"


async def test_slug_conflict_preserves_transaction(
    services: tuple[GatewayService, GatewayService],
) -> None:
    own, foreign = services
    gateway = await own.create(GatewayCreate(name="Support"))
    taken = await foreign.create(GatewayCreate(name="Taken"))
    identifier = gateway.id
    with pytest.raises(SlugUnavailableError):
        await own.update(identifier, GatewayUpdate(name="Should rollback", slug=taken.slug))
    unchanged = await own.get(identifier)
    assert unchanged.name == "Support" and unchanged.slug == "support"
    assert (await own.update(identifier, GatewayUpdate(name="Still usable"))).name == "Still usable"
    assert (await foreign.get(taken.id)).name == "Taken"


async def test_pagination_and_filtering(services: tuple[GatewayService, GatewayService]) -> None:
    service, _ = services
    first = await service.create(GatewayCreate(name="First"))
    second = await service.create(GatewayCreate(name="Second"))
    await service.update(second.id, GatewayUpdate(status="disabled"))
    rows = await service.list()
    assert {row.id for row in rows} == {first.id, second.id}
    assert (await service.list(limit=1, offset=0))[0].id == rows[0].id
    assert (await service.list(limit=1, offset=1))[0].id == rows[1].id
    assert await service.list(offset=100) == []
    assert [row.id for row in await service.list(status=GatewayStatus.DISABLED)] == [second.id]
    for limit, offset in ((0, 0), (101, 0), (1, -1)):
        with pytest.raises(ValueError):
            await service.list(limit=limit, offset=offset)


async def test_archive_serializes_with_update(
    database_session: AsyncSession,
    services: tuple[GatewayService, GatewayService],
) -> None:
    service, _ = services
    gateway = await service.create(GatewayCreate(name="Concurrent"))
    gateway_id = gateway.id
    organization_id = service.repository.organization_id
    await database_session.commit()
    archived = asyncio.Event()
    update_started = asyncio.Event()

    async def archive() -> None:
        async with AsyncSession(database_session.bind, expire_on_commit=False) as session:
            lifecycle = GatewayService(session, organization_id=organization_id)
            await lifecycle.archive(gateway_id)  # Holds row lock until commit.
            archived.set()
            await update_started.wait()
            await session.commit()

    async def update_gateway() -> None:
        await archived.wait()
        async with AsyncSession(database_session.bind, expire_on_commit=False) as session:
            lifecycle = GatewayService(session, organization_id=organization_id)
            update_started.set()
            with pytest.raises(GatewayArchivedError):
                await lifecycle.update(gateway_id, GatewayUpdate(status="active"))
            await session.rollback()

    await asyncio.wait_for(asyncio.gather(archive(), update_gateway()), timeout=15)
    assert (await service.get(gateway_id)).status == GatewayStatus.ARCHIVED

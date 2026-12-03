import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from byok_config import Settings
from byok_contracts.gateways import GatewayCreate, GatewayList
from byok_control_api.gateway_responses import gateway_detail
from byok_database import Base, Gateway, GatewayStatus, Organization
from byok_database.gateway_creation import SlugUnavailableError, create_gateway_with_slug
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_identity_api import database_session as database_session

ALEMBIC_CONFIG = Path(__file__).resolve().parents[3] / "packages/database/alembic.ini"


async def test_gateway_defaults_and_global_slug_ownership(database_session: AsyncSession) -> None:
    organizations = [Organization(name="A"), Organization(name="B")]
    database_session.add_all(organizations)
    await database_session.flush()
    first = await create_gateway_with_slug(
        database_session,
        organization_id=organizations[0].id,
        payload=GatewayCreate(name="Production Support"),
    )
    second = await create_gateway_with_slug(
        database_session,
        organization_id=organizations[1].id,
        payload=GatewayCreate(name="Production Support"),
    )
    assert first.slug == "production-support"
    assert second.slug.startswith("production-support-") and second.slug != first.slug
    settings = Settings(public_gateway_base_url="http://localhost:8000")
    detail = gateway_detail(first, settings)
    assert str(detail.inference_url) == "http://localhost:8000/g/production-support/v1"
    assert detail.status == "active" and detail.timeout_ms == 30000
    assert detail.privacy.log_content is False and detail.created_at is not None
    identifier, slug = first.id, first.slug
    first.name = "Renamed"
    first.status = GatewayStatus.ARCHIVED
    await database_session.flush()
    assert first.id == identifier and first.slug == slug
    await database_session.refresh(first)
    renamed = gateway_detail(first, settings)
    assert renamed.inference_url == detail.inference_url
    page = GatewayList(items=[renamed], limit=100, offset=0).model_dump(mode="json")
    assert page["items"][0]["inference_url"] == str(detail.inference_url)
    # Archiving retains the unique URL reservation across organizations.
    with pytest.raises(SlugUnavailableError):
        await create_gateway_with_slug(
            database_session,
            organization_id=organizations[1].id,
            payload=GatewayCreate(name="Explicit", slug=slug),
        )
    # ON CONFLICT does not poison the surrounding transaction.
    assert (
        await database_session.scalar(select(Gateway.id).where(Gateway.id == identifier))
        == identifier
    )


async def test_concurrent_slug_creation(database_session: AsyncSession) -> None:
    organization = Organization(name="Concurrent")
    database_session.add(organization)
    await database_session.commit()
    organization_id = organization.id

    async def create() -> str:
        async with AsyncSession(database_session.bind, expire_on_commit=False) as session:
            gateway = await create_gateway_with_slug(
                session, organization_id=organization_id, payload=GatewayCreate(name="Shared Name")
            )
            await session.commit()
            return gateway.slug

    slugs = await asyncio.gather(*(create() for _ in range(5)))
    assert len(set(slugs)) == 5 and "shared-name" in slugs


@pytest.mark.parametrize("violation", ["slug", "status", "timeout", "foreign_key"])
async def test_database_constraints(database_session: AsyncSession, violation: str) -> None:
    organization = Organization(name="Constraints")
    database_session.add(organization)
    await database_session.flush()
    gateway = Gateway(organization_id=organization.id, name="Valid", slug="valid")
    database_session.add(gateway)
    await database_session.flush()
    if violation == "slug":
        database_session.add(
            Gateway(organization_id=organization.id, name="Duplicate", slug="valid")
        )
    elif violation == "status":
        await database_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        # Exercise the database constraint, bypassing the request contract.
        gateway.status = "invalid"  # type: ignore[assignment]
    elif violation == "timeout":
        gateway.timeout_ms = 0
    else:
        gateway.organization_id = uuid4()
    with pytest.raises(IntegrityError):
        await database_session.flush()
    await database_session.rollback()


async def test_gateway_migration_roundtrip(database_session: AsyncSession) -> None:
    # This engine is scoped to the fixture's disposable test schema, not development tables.
    engine = database_session.bind
    assert isinstance(engine, AsyncEngine)
    config = Config(str(ALEMBIC_CONFIG))

    def migrate(connection: Connection) -> None:
        Base.metadata.drop_all(connection)
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        assert "gateways" in inspect(connection).get_table_names()
        # Even zero-row statements must be blocked by the append-only audit trigger.
        for statement in (
            "UPDATE gateway_key_events SET action = 'tampered'",
            "DELETE FROM gateway_key_events",
            "TRUNCATE gateway_key_events",
        ):
            with pytest.raises(DBAPIError), connection.begin_nested():
                connection.execute(text(statement))
        command.downgrade(config, "20261201_0002")
        assert "gateways" not in inspect(connection).get_table_names()
        assert "organizations" in inspect(connection).get_table_names()
        command.upgrade(config, "head")
        command.check(config)

    async with engine.begin() as connection:
        await connection.run_sync(migrate)

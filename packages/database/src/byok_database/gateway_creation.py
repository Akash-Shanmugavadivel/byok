import secrets
from uuid import UUID

from byok_contracts.gateway_slugs import MAX_SLUG_LENGTH, slugify
from byok_contracts.gateways import GatewayCreate
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from byok_database.gateways import Gateway


class SlugUnavailableError(ValueError):
    """An explicitly requested slug is already occupied."""


async def create_gateway_with_slug(
    session: AsyncSession, *, organization_id: UUID, payload: GatewayCreate
) -> Gateway:
    """Atomically claim a global slug; caller owns authorization and commit/rollback.

    Do not precheck uniqueness: concurrent transactions can both observe an unused slug.
    ON CONFLICT targets only slug conflicts; other database failures propagate.
    """
    base = payload.slug or slugify(payload.name)
    for attempt in range(10):
        suffix = "-" + secrets.token_hex(5) if attempt else ""
        slug = base[: MAX_SLUG_LENGTH - len(suffix)].rstrip("-") + suffix
        result = await session.scalar(
            insert(Gateway)
            .values(
                organization_id=organization_id,
                name=payload.name,
                slug=slug,
                timeout_ms=payload.timeout_ms,
                routing=payload.routing.model_dump(),
                logging=payload.logging.model_dump(),
                privacy=payload.privacy.model_dump(),
            )
            .on_conflict_do_nothing(constraint="uq_gateways_slug")
            .returning(Gateway)
        )
        if result is not None:
            return result
        if payload.slug is not None:
            raise SlugUnavailableError("Gateway slug is already in use")
    raise SlugUnavailableError("Unable to allocate a unique gateway slug; retry creation")

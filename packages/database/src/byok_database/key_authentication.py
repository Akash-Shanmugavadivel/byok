from datetime import UTC, datetime

from byok_auth.api_keys import lookup_prefix, verify_key
from byok_auth.context import AuthContext
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from byok_database import Gateway, GatewayKey, GatewayStatus
from byok_database.key_repository import key_status


class InvalidGatewayKey(ValueError):
    pass


class MissingKeyScope(PermissionError):
    pass


async def authenticate_gateway_key(
    session: AsyncSession, *, gateway_slug: str, secret: str, required_scope: str
) -> AuthContext:
    prefix = lookup_prefix(secret)
    row = None
    if prefix:
        row = (
            await session.execute(
                select(GatewayKey, Gateway)
                .join(Gateway, Gateway.id == GatewayKey.gateway_id)
                .where(
                    Gateway.slug == gateway_slug,
                    GatewayKey.prefix == prefix,
                    GatewayKey.organization_id == Gateway.organization_id,
                )
            )
        ).first()
    key = row[0] if row else None
    valid = verify_key(secret, key.digest if key else None)
    if not valid or key is None or row is None:
        raise InvalidGatewayKey("Invalid gateway API key")
    gateway = row[1]
    now = datetime.now(UTC)
    if gateway.status != GatewayStatus.ACTIVE or key_status(key, now) not in {"active", "retiring"}:
        raise InvalidGatewayKey("Invalid gateway API key")
    if required_scope not in key.scopes:
        raise MissingKeyScope("API key does not allow this operation")
    updated = await session.scalar(
        update(GatewayKey)
        .where(
            GatewayKey.id == key.id,
            GatewayKey.gateway_id == gateway.id,
            GatewayKey.organization_id == gateway.organization_id,
            GatewayKey.revoked_at.is_(None),
            or_(GatewayKey.expires_at.is_(None), GatewayKey.expires_at > now),
            or_(GatewayKey.retire_at.is_(None), GatewayKey.retire_at > now),
        )
        .values(last_used_at=now)
        .returning(GatewayKey.id)
    )
    if updated is None:
        raise InvalidGatewayKey("Invalid gateway API key")
    return AuthContext(
        organization_id=str(gateway.organization_id),
        subject_id=str(key.id),
        scopes=frozenset(key.scopes),
    )

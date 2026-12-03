from datetime import UTC, datetime, timedelta
from uuid import UUID

from byok_auth.api_keys import generate_key
from byok_contracts.api_keys import KeyCreate, KeyIssued, KeyMetadata
from byok_database import GatewayKey, GatewayKeyEvent, GatewayStatus
from byok_database.gateway_repository import GatewayRepository
from byok_database.key_repository import KeyRepository, key_status
from sqlalchemy.ext.asyncio import AsyncSession

from byok_control_api.gateway_service import GatewayArchivedError, GatewayNotFoundError


class KeyNotFoundError(LookupError):
    pass


class KeyStateError(ValueError):
    pass


def key_metadata(key: GatewayKey) -> KeyMetadata:
    return KeyMetadata.model_validate(
        {
            field: key_status(key) if field == "status" else getattr(key, field)
            for field in KeyMetadata.model_fields
        }
    )


class KeyService:
    """Caller authorizes tenant/role and commits key + audit changes together."""

    def __init__(
        self, session: AsyncSession, *, organization_id: UUID, gateway_id: UUID, actor_id: UUID
    ) -> None:
        self.session = session
        self.gateway_id = gateway_id
        self.actor_id = actor_id
        self.organization_id = organization_id
        self.repository = KeyRepository(
            session, organization_id=organization_id, gateway_id=gateway_id
        )

    async def gateway(self, *, mutable: bool = False) -> None:
        gateway = await GatewayRepository(self.session, organization_id=self.organization_id).get(
            self.gateway_id, lock=mutable
        )
        if gateway is None:
            raise GatewayNotFoundError("Gateway not found")
        if mutable and gateway.status == GatewayStatus.ARCHIVED:
            raise GatewayArchivedError("Archived gateways cannot issue or rotate keys")

    async def _issue(self, payload: KeyCreate) -> tuple[GatewayKey, str]:
        material = generate_key()
        key = GatewayKey(
            organization_id=self.organization_id,
            gateway_id=self.gateway_id,
            name=payload.name,
            prefix=material.prefix,
            digest=material.digest,
            scopes=list(payload.scopes),
            expires_at=payload.expires_at,
        )
        self.session.add(key)
        await self.session.flush()
        return key, material.secret

    def event(
        self, key: GatewayKey, action: str, *, replacement: UUID | None = None, overlap: int = 0
    ) -> None:
        self.session.add(
            GatewayKeyEvent(
                organization_id=self.organization_id,
                gateway_id=self.gateway_id,
                key_id=key.id,
                actor_id=self.actor_id,
                action=action,
                replacement_key_id=replacement,
                overlap_seconds=overlap,
            )
        )

    async def create(self, payload: KeyCreate) -> KeyIssued:
        await self.gateway(mutable=True)
        key, secret = await self._issue(payload)
        self.event(key, "created")
        await self.session.flush()
        return KeyIssued(key=key_metadata(key), secret=secret)

    async def list(self, *, limit: int, offset: int) -> list[KeyMetadata]:
        await self.gateway()
        return [key_metadata(key) for key in await self.repository.list(limit=limit, offset=offset)]

    async def rotate(self, key_id: UUID, *, overlap_seconds: int) -> KeyIssued:
        await self.gateway(mutable=True)
        key = await self.repository.get(key_id, lock=True)
        if key is None:
            raise KeyNotFoundError("Gateway key not found")
        if key_status(key) != "active":
            raise KeyStateError("Only active, unrotated keys can be rotated")
        replacement, secret = await self._issue(
            KeyCreate(
                name=key.name,
                scopes=key.scopes,
                expires_at=key.expires_at,
            )
        )
        now = datetime.now(UTC)
        if overlap_seconds:
            key.retire_at = now + timedelta(seconds=overlap_seconds)
        else:
            key.revoked_at = now
        self.event(key, "rotated", replacement=replacement.id, overlap=overlap_seconds)
        await self.session.flush()
        return KeyIssued(key=key_metadata(replacement), secret=secret)

    async def revoke(self, key_id: UUID) -> None:
        await self.gateway()  # Revocation remains available even on an archived gateway.
        key = await self.repository.get(key_id, lock=True)
        if key is None:
            raise KeyNotFoundError("Gateway key not found")
        if key_status(key) != "revoked":
            key.revoked_at = datetime.now(UTC)
            self.event(key, "revoked")
            await self.session.flush()

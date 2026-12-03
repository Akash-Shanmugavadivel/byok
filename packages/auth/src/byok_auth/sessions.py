import hashlib
import re
import secrets
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError
from redis.asyncio import Redis


class SessionData(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    csrf_token: str


class SessionStore:
    """Fixed-lifetime sessions. Redis stores a digest of the browser's bearer secret."""

    def __init__(self, redis: Redis, ttl_seconds: int, prefix: str = "byok:session:") -> None:
        self.redis = redis
        self.ttl_seconds = ttl_seconds
        self.prefix = prefix

    def key(self, token: str) -> str:
        return self.prefix + hashlib.sha256(token.encode()).hexdigest()

    async def create(self, user_id: UUID) -> tuple[str, SessionData]:
        data = SessionData(user_id=user_id, csrf_token=secrets.token_urlsafe(32))
        for _ in range(3):
            token = secrets.token_urlsafe(32)
            created = await self.redis.set(
                self.key(token), data.model_dump_json(), ex=self.ttl_seconds, nx=True
            )
            if created:
                return token, data
        raise RuntimeError("Unable to allocate session")

    async def load(self, token: str) -> SessionData | None:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
            return None
        raw = await self.redis.get(self.key(token))
        if raw is None:
            return None
        try:
            return SessionData.model_validate_json(raw)
        except ValidationError:
            return None

    async def revoke(self, token: str) -> None:
        await self.redis.delete(self.key(token))

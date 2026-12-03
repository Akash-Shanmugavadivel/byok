import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field

_PATTERN = re.compile(r"byok_live_([a-f0-9]{16})_([A-Za-z0-9_-]{43})")


@dataclass(frozen=True)
class GeneratedKey:
    prefix: str
    digest: str = field(repr=False)
    secret: str = field(repr=False)


def digest_key(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def generate_key() -> GeneratedKey:
    prefix = "byok_live_" + secrets.token_hex(8)
    secret = prefix + "_" + secrets.token_urlsafe(32)
    return GeneratedKey(prefix, digest_key(secret), secret)


def lookup_prefix(secret: str) -> str | None:
    match = _PATTERN.fullmatch(secret)
    return "byok_live_" + match[1] if match else None


def verify_key(secret: str, digest: str | None) -> bool:
    matches = hmac.compare_digest(digest_key(secret), digest or "0" * 64)
    return matches and digest is not None and lookup_prefix(secret) is not None

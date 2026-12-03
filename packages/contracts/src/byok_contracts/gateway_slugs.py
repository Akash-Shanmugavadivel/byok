import re
import unicodedata

MAX_SLUG_LENGTH = 63
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
RESERVED_SLUGS = frozenset(
    {"api", "admin", "auth", "docs", "health", "metrics", "v1", "gateway", "gateways"}
)


def slugify(name: str) -> str:
    """Make an ASCII URL segment; preserve the display name separately."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:MAX_SLUG_LENGTH].rstrip("-")
    if not slug:
        slug = "workspace"
    if slug in RESERVED_SLUGS:
        slug += "-gateway"
    return slug


def validate_slug(value: str) -> str:
    if not 1 <= len(value) <= MAX_SLUG_LENGTH or re.fullmatch(SLUG_PATTERN, value) is None:
        raise ValueError("Slug must be 1–63 lowercase letters/digits separated by single hyphens")
    if value in RESERVED_SLUGS:
        raise ValueError("This gateway slug is reserved")
    return value

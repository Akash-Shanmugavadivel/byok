import pytest
from byok_contracts.gateway_slugs import slugify, validate_slug
from byok_contracts.gateways import GatewayCreate, GatewayUpdate
from pydantic import ValidationError


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (" Production Support ", "production-support"),
        ("Café & Help", "cafe-help"),
        ("!!!", "workspace"),
        ("你好", "workspace"),
        ("API", "api-gateway"),
        ("a" * 100, "a" * 63),
        ("One___Two", "one-two"),
    ],
)
def test_readable_slugs(name: str, expected: str) -> None:
    assert slugify(name) == expected
    assert validate_slug(expected) == expected


@pytest.mark.parametrize(
    "slug", ["api", "admin", "Uppercase", "a--b", "-bad", "bad-", "a/b", "", "x" * 64]
)
def test_invalid_explicit_slugs(slug: str) -> None:
    with pytest.raises(ValidationError):
        GatewayCreate(name="Gateway", slug=slug)


def test_defaults_and_independent_settings() -> None:
    first = GatewayCreate(name=" Support ")
    second = GatewayCreate(name="Other")
    assert first.name == "Support"
    assert first.timeout_ms == 30000
    assert first.routing.strategy == "priority"
    assert first.logging.enabled
    assert not first.privacy.log_content
    assert first.privacy.retention_days == 7
    first.privacy.retention_days = 30
    assert second.privacy.retention_days == 7
    assert GatewayUpdate(name="Renamed").model_dump(exclude_unset=True) == {"name": "Renamed"}


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "  "},
        {"name": "x" * 101},
        {"timeout_ms": 999},
        {"timeout_ms": 120001},
        {"timeout_ms": True},
        {"timeout_ms": "30000"},
        {"id": "forged"},
        {"organization_id": "forged"},
        {"status": "archived"},
        {"status": "invalid"},
        {"routing": {"strategy": "unsupported"}},
        {"privacy": {"retention_days": 0}},
        {"logging": {"unknown": True}},
    ],
)
def test_invalid_gateway_changes(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        GatewayUpdate.model_validate(payload)


@pytest.mark.parametrize("payload", [{}, {"name": None}, {"slug": None}, {"privacy": None}])
def test_empty_or_null_updates(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        GatewayUpdate.model_validate(payload)

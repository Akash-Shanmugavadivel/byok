import pytest
from byok_config import Settings
from byok_contracts.gateway_urls import build_inference_url
from pydantic import ValidationError


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("https://api.example.com", "https://api.example.com/g/support/v1"),
        ("https://api.example.com/", "https://api.example.com/g/support/v1"),
        ("https://API.EXAMPLE.COM:8443/", "https://api.example.com:8443/g/support/v1"),
        ("http://localhost:8000", "http://localhost:8000/g/support/v1"),
        ("http://127.0.0.1:8000/", "http://127.0.0.1:8000/g/support/v1"),
        ("http://[::1]:8000", "http://[::1]:8000/g/support/v1"),
    ],
)
def test_public_gateway_url(origin: str, expected: str) -> None:
    settings = Settings(public_gateway_base_url=origin)
    assert build_inference_url(settings.public_gateway_base_url, "support") == expected


@pytest.mark.parametrize(
    "origin",
    [
        "not-a-url",
        "ftp://api.example.com",
        "http://api.example.com",
        "https://api.example.com/prefix",
        "https://api.example.com/?token=secret",
        "https://api.example.com/#fragment",
        "https://user:password@api.example.com",
        "https://user@api.example.com",
        "https://",
    ],
)
def test_invalid_public_origin(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(public_gateway_base_url=origin)


def test_public_origin_loaded_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BYOK_PUBLIC_GATEWAY_BASE_URL", "https://gateway.example.com")
    settings = Settings()
    assert build_inference_url(settings.public_gateway_base_url, "my-gateway") == (
        "https://gateway.example.com/g/my-gateway/v1"
    )


@pytest.mark.parametrize("slug", ["../escape", "support?key=secret", "support/other", "admin"])
def test_builder_rejects_invalid_slug(slug: str) -> None:
    with pytest.raises(ValueError):
        build_inference_url(Settings().public_gateway_base_url, slug)

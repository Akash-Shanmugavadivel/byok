from typing import Annotated

from pydantic import AfterValidator, AnyHttpUrl

from byok_contracts.gateway_slugs import validate_slug


def validate_origin(value: AnyHttpUrl) -> AnyHttpUrl:
    if value.username is not None or value.password is not None:
        raise ValueError("Public gateway URL must not contain credentials")
    if value.path not in {None, "/"} or value.query is not None or value.fragment is not None:
        raise ValueError("Public gateway URL must be an origin without a path, query, or fragment")
    if value.scheme != "https" and value.host not in {"localhost", "127.0.0.1", "[::1]"}:
        raise ValueError("Public gateway URL must use HTTPS except for local development")
    return value


GatewayOrigin = Annotated[AnyHttpUrl, AfterValidator(validate_origin)]


def build_inference_url(origin: GatewayOrigin, slug: str) -> str:
    """Use configured public origin, never a request Host/forwarded header."""
    return f"{str(origin).rstrip('/')}/g/{validate_slug(slug)}/v1"

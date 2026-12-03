from byok_config import Settings
from byok_contracts.gateway_urls import build_inference_url
from byok_contracts.gateways import GatewayDetail, GatewayRecord
from byok_database import Gateway


def gateway_detail(gateway: Gateway, settings: Settings) -> GatewayDetail:
    """Shared serialization for upcoming create, read, update, and list handlers."""
    record = GatewayRecord.model_validate(gateway)
    return GatewayDetail(
        **record.model_dump(),
        inference_url=build_inference_url(settings.public_gateway_base_url, record.slug),
    )

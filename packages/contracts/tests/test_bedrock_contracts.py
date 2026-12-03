import pytest
from byok_contracts.bedrock import BedrockConfig, BedrockCredentials, ProviderUpdate
from pydantic import ValidationError


@pytest.mark.parametrize(
    "region", ["https://attacker.example", "us-east-1/evil", "localhost", "us-east-1?x"]
)
def test_region_cannot_be_an_endpoint(region: str) -> None:
    with pytest.raises(ValidationError):
        BedrockConfig(region=region, model_id="model")


def test_endpoint_overrides_and_mixed_credential_modes_are_rejected() -> None:
    for identifier in ("https://attacker.example", "model/../escape"):
        with pytest.raises(ValidationError):
            BedrockConfig(model_id=identifier)
    with pytest.raises(ValidationError):
        BedrockConfig.model_validate({"model_id": "model", "endpoint_url": "http://localhost"})
    with pytest.raises(ValidationError):
        BedrockCredentials(mode="static")
    with pytest.raises(ValidationError):
        BedrockCredentials(mode="default_chain", secret_access_key="s" * 40)
    with pytest.raises(ValidationError):
        BedrockCredentials(mode="assume_role")
    with pytest.raises(ValidationError):
        ProviderUpdate()


def test_credential_repr_masks_secrets() -> None:
    credentials = BedrockCredentials(
        mode="static", access_key_id="A" * 20, secret_access_key="secret-value-aws-123456"
    )
    assert "secret-value-aws" not in repr(credentials)
    assert "secret-value-aws" not in credentials.model_dump_json()

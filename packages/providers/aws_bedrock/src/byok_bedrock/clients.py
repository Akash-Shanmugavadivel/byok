import logging
from typing import Any

import boto3
from botocore.config import Config
from byok_contracts.bedrock import BedrockConfig, BedrockCredentials
from byok_provider_core.errors import ProviderError


def make_client(config: BedrockConfig, credentials: BedrockCredentials) -> Any:
    # SDK debug traces may include STS credential responses or prompt bodies.
    for logger_name in ("botocore", "boto3", "urllib3"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
    session = boto3.Session()
    partitions = ("aws", "aws-us-gov", "aws-cn")
    # Runtime endpoint rules can exist without a legacy runtime region list. Use Bedrock's
    # regional service metadata as a fallback; an empty runtime list is not evidence of no support.
    partition = next(
        (
            name
            for name in partitions
            if config.region
            in (
                session.get_available_regions("bedrock-runtime", partition_name=name)
                or session.get_available_regions("bedrock", partition_name=name)
            )
        ),
        None,
    )
    if partition is None:
        raise ProviderError("configuration", "Region is not supported by the installed AWS SDK")
    suffix = "amazonaws.com.cn" if partition == "aws-cn" else "amazonaws.com"
    sdk_options: dict[str, Any] = {
        "connect_timeout": 5,
        "read_timeout": config.timeout_ms / 1000,
        "retries": {"total_max_attempts": 1},
        "proxies": {},
        "ignore_configured_endpoint_urls": True,
    }
    sdk_config = Config(**sdk_options)
    auth: dict[str, Any] = {}
    if credentials.mode == "static":
        assert credentials.access_key_id is not None and credentials.secret_access_key is not None
        auth = {
            "aws_access_key_id": credentials.access_key_id.get_secret_value(),
            "aws_secret_access_key": credentials.secret_access_key.get_secret_value(),
        }
        if credentials.session_token is not None:
            auth["aws_session_token"] = credentials.session_token.get_secret_value()
    elif credentials.mode == "assume_role":
        assert credentials.role_arn is not None
        if credentials.role_arn.split(":")[1] != partition:
            raise ProviderError("configuration", "Role partition must match the selected region")
        sts = session.client(
            "sts",
            region_name=config.region,
            endpoint_url=f"https://sts.{config.region}.{suffix}",
            config=sdk_config,
        )
        try:
            args: dict[str, Any] = {
                "RoleArn": credentials.role_arn,
                "RoleSessionName": "byok-bedrock",
                "DurationSeconds": 900,
            }
            if credentials.external_id is not None:
                args["ExternalId"] = credentials.external_id.get_secret_value()
            temporary = sts.assume_role(**args)["Credentials"]
            auth = {
                "aws_access_key_id": temporary["AccessKeyId"],
                "aws_secret_access_key": temporary["SecretAccessKey"],
                "aws_session_token": temporary["SessionToken"],
            }
        finally:
            sts.close()
    # Explicit regional endpoints and ignored configured URLs prevent endpoint/proxy overrides.
    return session.client(
        "bedrock-runtime",
        region_name=config.region,
        endpoint_url=f"https://bedrock-runtime.{config.region}.{suffix}",
        config=sdk_config,
        **auth,
    )

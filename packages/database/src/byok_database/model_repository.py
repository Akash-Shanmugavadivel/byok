from dataclasses import dataclass
from uuid import UUID

from byok_contracts.bedrock import BedrockConfig
from byok_contracts.model_catalog import (
    DeploymentCreate,
    DeploymentMetadata,
    DeploymentRecord,
    DeploymentUpdate,
    ModelCapabilities,
)
from byok_provider_core.types import ChatRequest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from byok_database.gateways import Gateway, GatewayStatus
from byok_database.model_catalog import ModelDeployment
from byok_database.providers import ProviderConnection


class AliasConflictError(ValueError):
    pass


class ModelUnavailableError(LookupError):
    pass


class UnsupportedModelCapability(ValueError):
    pass


def availability(
    model: ModelDeployment, provider_status: str, gateway_status: GatewayStatus
) -> str | None:
    if gateway_status != GatewayStatus.ACTIVE:
        return "gateway_" + gateway_status
    if not model.enabled:
        return "model_disabled"
    if provider_status != "healthy":
        return "provider_" + provider_status
    return None


class ModelRepository:
    def __init__(self, session: AsyncSession, *, organization_id: UUID, gateway_id: UUID) -> None:
        self.session, self.organization_id, self.gateway_id = session, organization_id, gateway_id

    async def get(self, identifier: UUID, *, lock: bool = False) -> ModelDeployment | None:
        query = (
            select(ModelDeployment)
            .where(
                ModelDeployment.id == identifier,
                ModelDeployment.organization_id == self.organization_id,
                ModelDeployment.gateway_id == self.gateway_id,
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def create(self, payload: DeploymentCreate) -> ModelDeployment:
        model = ModelDeployment(
            organization_id=self.organization_id,
            gateway_id=self.gateway_id,
            **payload.model_dump(by_alias=True),
        )
        try:
            async with self.session.begin_nested():
                self.session.add(model)
                await self.session.flush()
        except IntegrityError as exc:
            self.translate_conflict(exc)
            raise
        return model

    @staticmethod
    def translate_conflict(exc: IntegrityError) -> None:
        cause = getattr(exc.orig, "__cause__", None)
        if getattr(cause, "constraint_name", None) == "uq_model_alias_gateway":
            raise AliasConflictError("Model alias already exists in this gateway") from exc

    async def update(self, identifier: UUID, payload: DeploymentUpdate) -> ModelDeployment | None:
        changes = {
            key: value
            for key, value in payload.model_dump(by_alias=True).items()
            if key in payload.model_fields_set
        }
        try:
            async with self.session.begin_nested():
                return await self.session.scalar(
                    update(ModelDeployment)
                    .where(
                        ModelDeployment.id == identifier,
                        ModelDeployment.organization_id == self.organization_id,
                        ModelDeployment.gateway_id == self.gateway_id,
                    )
                    .values(**changes)
                    .returning(ModelDeployment)
                    .execution_options(populate_existing=True)
                )
        except IntegrityError as exc:
            self.translate_conflict(exc)
            raise

    async def list(self, *, limit: int, offset: int) -> list[DeploymentMetadata]:
        rows = await self.session.execute(
            select(ModelDeployment, ProviderConnection.status, Gateway.status)
            .join(ProviderConnection, ProviderConnection.id == ModelDeployment.provider_id)
            .join(Gateway, Gateway.id == ModelDeployment.gateway_id)
            .where(
                ModelDeployment.organization_id == self.organization_id,
                ModelDeployment.gateway_id == self.gateway_id,
            )
            .order_by(ModelDeployment.alias)
            .limit(limit)
            .offset(offset)
        )
        result = []
        for model, provider_status, gateway_status in rows:
            reason = availability(model, provider_status, gateway_status)
            result.append(
                DeploymentMetadata(
                    **DeploymentRecord.model_validate(model).model_dump(by_alias=True),
                    available=reason is None,
                    unavailable_reason=reason,
                )
            )
        return result


def validate_capabilities(
    capabilities: ModelCapabilities,
    request: ChatRequest,
    *,
    streaming: bool = False,
    required: frozenset[str] = frozenset(),
    input_tokens: int | None = None,
) -> None:
    requirements = set(required)
    if streaming:
        requirements.add("streaming")
    if request.tools or any(
        message.tool_calls or message.role == "tool" for message in request.messages
    ):
        requirements.add("tools")
    supported = capabilities.model_dump(by_alias=True)
    for feature in requirements:
        if feature not in {"streaming", "tools", "vision", "json"} or not supported.get(
            feature, False
        ):
            raise UnsupportedModelCapability("Model does not support " + feature)
    if input_tokens is not None and input_tokens < 0:
        raise ValueError("Input token count must be non-negative")
    if capabilities.context_window is not None:
        minimum = request.max_tokens + (input_tokens or 0)
        if minimum > capabilities.context_window:
            raise UnsupportedModelCapability("Requested tokens exceed the declared context window")


@dataclass(frozen=True)
class ResolvedModel:
    deployment: ModelDeployment
    connection: ProviderConnection
    config: BedrockConfig


async def resolve_alias(
    session: AsyncSession,
    *,
    organization_id: UUID,
    gateway_id: UUID,
    request: ChatRequest,
    streaming: bool = False,
    required: frozenset[str] = frozenset(),
    input_tokens: int | None = None,
) -> ResolvedModel:
    row = (
        await session.execute(
            select(ModelDeployment, ProviderConnection)
            .join(ProviderConnection, ProviderConnection.id == ModelDeployment.provider_id)
            .join(Gateway, Gateway.id == ModelDeployment.gateway_id)
            .where(
                ModelDeployment.organization_id == organization_id,
                ModelDeployment.gateway_id == gateway_id,
                ModelDeployment.alias == request.model,
                ModelDeployment.enabled.is_(True),
                ProviderConnection.status == "healthy",
                Gateway.status == GatewayStatus.ACTIVE,
            )
        )
    ).first()
    if row is None:
        raise ModelUnavailableError("Model alias is unavailable")
    model, connection = row
    validate_capabilities(
        ModelCapabilities.model_validate(model.capabilities),
        request,
        streaming=streaming,
        required=required,
        input_tokens=input_tokens,
    )
    config = BedrockConfig.model_validate({**connection.config, "model_id": model.provider_model})
    return ResolvedModel(model, connection, config)


async def public_models(
    session: AsyncSession, *, organization_id: UUID, gateway_slug: str
) -> list[ModelDeployment]:
    rows = await session.scalars(
        select(ModelDeployment)
        .join(ProviderConnection, ProviderConnection.id == ModelDeployment.provider_id)
        .join(Gateway, Gateway.id == ModelDeployment.gateway_id)
        .where(
            ModelDeployment.organization_id == organization_id,
            Gateway.slug == gateway_slug,
            Gateway.organization_id == organization_id,
            Gateway.status == GatewayStatus.ACTIVE,
            ModelDeployment.enabled.is_(True),
            ProviderConnection.status == "healthy",
        )
        .order_by(ModelDeployment.alias)
    )
    return list(rows)

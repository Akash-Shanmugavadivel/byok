from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from byok_auth.encryption import EnvelopeCipher
from byok_bedrock import BedrockAdapter
from byok_config import Settings
from byok_contracts.bedrock import (
    BedrockConfig,
    BedrockCredentials,
    ProviderCreate,
    ProviderMetadata,
    ProviderTestResult,
    ProviderUpdate,
)
from byok_database import GatewayStatus, ProviderConnection
from byok_database.gateway_repository import GatewayRepository
from byok_provider_core.errors import ProviderError
from byok_provider_core.types import ChatRequest, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from byok_control_api.gateway_service import GatewayArchivedError, GatewayNotFoundError

AdapterFactory = Callable[[BedrockConfig, BedrockCredentials], BedrockAdapter]


class ProviderNotFoundError(LookupError):
    pass


class ProviderStateError(ValueError):
    pass


def provider_metadata(connection: ProviderConnection) -> ProviderMetadata:
    return ProviderMetadata.model_validate(
        {
            name: getattr(connection, name)
            for name in ProviderMetadata.model_fields
            if name != "credentials_configured"
        }
    )


class ProviderService:
    def __init__(
        self, session: AsyncSession, *, organization_id: UUID, gateway_id: UUID, settings: Settings
    ) -> None:
        self.session, self.organization_id, self.gateway_id = session, organization_id, gateway_id
        self.settings = settings

    def cipher(self) -> EnvelopeCipher:
        master = self.settings.provider_master_key
        return EnvelopeCipher(master.get_secret_value() if master is not None else None)

    def aad(self, identifier: UUID) -> bytes:
        return f"bedrock:{self.organization_id}:{self.gateway_id}:{identifier}".encode()

    def credentials_allowed(self, credentials: BedrockCredentials) -> None:
        if (
            credentials.mode == "default_chain"
            and str(self.organization_id) not in self.settings.bedrock_default_chain_organizations
        ):
            raise ProviderStateError("Server credential-chain mode is not enabled by the operator")
        if (
            credentials.mode == "assume_role"
            and credentials.role_arn
            not in self.settings.bedrock_role_arns_by_organization.get(
                str(self.organization_id), []
            )
        ):
            raise ProviderStateError("This role ARN is not allowlisted by the operator")

    async def gateway(self, *, mutable: bool = False) -> None:
        gateway = await GatewayRepository(self.session, organization_id=self.organization_id).get(
            self.gateway_id, lock=mutable
        )
        if gateway is None:
            raise GatewayNotFoundError("Gateway not found")
        if mutable and gateway.status == GatewayStatus.ARCHIVED:
            raise GatewayArchivedError("Archived gateways cannot be configured")

    async def get(self, identifier: UUID, *, lock: bool = False) -> ProviderConnection:
        query = (
            select(ProviderConnection)
            .where(
                ProviderConnection.id == identifier,
                ProviderConnection.gateway_id == self.gateway_id,
                ProviderConnection.organization_id == self.organization_id,
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        connection = await self.session.scalar(query)
        if connection is None:
            raise ProviderNotFoundError("Provider connection not found")
        return connection

    async def create(self, payload: ProviderCreate) -> ProviderConnection:
        await self.gateway(mutable=True)
        self.credentials_allowed(payload.credentials)
        identifier = uuid4()
        connection = ProviderConnection(
            id=identifier,
            gateway_id=self.gateway_id,
            organization_id=self.organization_id,
            name=payload.name,
            config=payload.config.model_dump(),
            auth_mode=payload.credentials.mode,
            credentials_envelope=self.cipher().encrypt(
                payload.credentials.secret_json(), aad=self.aad(identifier)
            ),
        )
        self.session.add(connection)
        await self.session.flush()
        return connection

    async def list(self, *, limit: int, offset: int) -> list[ProviderConnection]:
        await self.gateway()
        rows = await self.session.scalars(
            select(ProviderConnection)
            .where(
                ProviderConnection.organization_id == self.organization_id,
                ProviderConnection.gateway_id == self.gateway_id,
            )
            .order_by(ProviderConnection.created_at.desc(), ProviderConnection.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(rows)

    async def update(self, identifier: UUID, payload: ProviderUpdate) -> ProviderConnection:
        await self.gateway(mutable=True)
        connection = await self.get(identifier, lock=True)
        if payload.name is not None:
            connection.name = payload.name
        changed = payload.config is not None or payload.credentials is not None
        if payload.config is not None:
            connection.config = payload.config.model_dump()
        if payload.credentials is not None:
            self.credentials_allowed(payload.credentials)
            connection.credentials_envelope = self.cipher().encrypt(
                payload.credentials.secret_json(), aad=self.aad(identifier)
            )
            connection.auth_mode = payload.credentials.mode
        if payload.enabled is not None:
            connection.status = "pending" if payload.enabled else "disabled"
        elif changed and connection.status != "disabled":
            connection.status = "pending"
        if changed or payload.enabled is not None:
            connection.last_tested_at = None
            connection.last_error_code = None
        await self.session.flush()
        await self.session.refresh(connection)
        return connection

    async def delete(self, identifier: UUID) -> None:
        await self.gateway()
        await self.session.delete(await self.get(identifier, lock=True))
        await self.session.flush()

    async def test(self, identifier: UUID, factory: AdapterFactory) -> ProviderTestResult:
        await self.gateway(mutable=True)
        connection = await self.get(identifier, lock=True)
        if connection.status == "disabled":
            raise ProviderStateError("Enable the connection before testing")
        credentials = BedrockCredentials.model_validate_json(
            self.cipher().decrypt(connection.credentials_envelope, aad=self.aad(identifier))
        )
        self.credentials_allowed(credentials)
        adapter = factory(BedrockConfig.model_validate(connection.config), credentials)
        try:
            response = await adapter.chat(
                ChatRequest(
                    model=connection.config["model_id"],
                    messages=[Message(role="user", content="Reply OK.")],
                    max_tokens=1,
                )
            )
            if response.guardrail_intervened:
                result = ProviderTestResult(
                    success=False,
                    status="invalid",
                    code="guardrail_blocked",
                    message="AWS responded but the configured guardrail blocked the probe",
                )
            else:
                result = ProviderTestResult(
                    success=True,
                    status="healthy",
                    code="ok",
                    message="Bedrock Converse request succeeded",
                )
        except ProviderError as exc:
            result = ProviderTestResult(
                success=False,
                status="invalid" if exc.code in {"authentication", "configuration"} else "degraded",
                code=exc.code,
                message=str(exc),
            )
        connection.status = result.status
        connection.last_tested_at = datetime.now(UTC)
        connection.last_error_code = None if result.success else result.code
        await self.session.flush()
        return result

from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from byok_auth.context import AuthContext
from byok_contracts.model_catalog import ModelCapabilities, PublicModel, PublicModelList
from byok_database.key_authentication import (
    InvalidGatewayKey,
    MissingKeyScope,
    authenticate_gateway_key,
)
from byok_database.model_repository import public_models
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/g/{gateway_slug}/v1", tags=["gateway authentication"])
bearer = HTTPBearer(auto_error=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with AsyncSession(request.app.state.database_engine, expire_on_commit=False) as session:
        yield session


async def authenticate(
    session: AsyncSession,
    gateway_slug: str,
    credentials: HTTPAuthorizationCredentials | None,
    scope: str,
) -> AuthContext:
    try:
        identity = await authenticate_gateway_key(
            session,
            gateway_slug=gateway_slug,
            secret=credentials.credentials if credentials else "",
            required_scope=scope,
        )
        await session.commit()
        return identity
    except InvalidGatewayKey as exc:
        raise HTTPException(
            401, "Invalid gateway API key", headers={"WWW-Authenticate": "Bearer"}
        ) from exc
    except MissingKeyScope as exc:
        raise HTTPException(403, "API key does not allow this operation") from exc


@router.get("/auth/check", response_model=AuthContext)
async def check_key(
    gateway_slug: str,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthContext:
    response.headers["Cache-Control"] = "no-store"
    return await authenticate(session, gateway_slug, credentials, "inference:read")


@router.get("/models", response_model=PublicModelList)
async def models(
    gateway_slug: str,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> PublicModelList:
    response.headers["Cache-Control"] = "no-store"
    identity = await authenticate(session, gateway_slug, credentials, "models:read")
    rows = await public_models(
        session, organization_id=UUID(identity.organization_id), gateway_slug=gateway_slug
    )
    return PublicModelList(
        data=[
            PublicModel(
                id=row.alias,
                created=int(row.created_at.timestamp()),
                capabilities=ModelCapabilities.model_validate(row.capabilities),
            )
            for row in rows
        ]
    )

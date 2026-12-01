from collections.abc import AsyncIterator
from typing import Annotated

from byok_auth.passwords import hash_password, verify_password
from byok_contracts.identity import RegisterRequest, UserResponse
from byok_database import Membership, MembershipRole, Organization, User
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/api/auth", tags=["authentication"])


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with AsyncSession(request.app.state.database_engine, expire_on_commit=False) as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]


async def authenticate_user(session: AsyncSession, email: str, password: str) -> User:
    """Verify credentials before issuing a dashboard session."""
    user = await session.scalar(select(User).where(User.email == email.strip().lower()))
    valid = await run_in_threadpool(verify_password, password, user.password_hash if user else None)
    if not valid or user is None:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return user


@router.post("/register", response_model=UserResponse, status_code=201)
async def register(payload: RegisterRequest, session: Session) -> User:
    password_hash = await run_in_threadpool(hash_password, payload.password.get_secret_value())
    user = User(
        email=str(payload.email), display_name=payload.display_name, password_hash=password_hash
    )
    session.add(user)
    try:
        organization = Organization(name=payload.organization_name)
        session.add(organization)
        await session.flush()
        session.add(
            Membership(user_id=user.id, organization_id=organization.id, role=MembershipRole.OWNER)
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="Unable to register with these details"
        ) from exc
    await session.refresh(user)
    return user

import secrets
from typing import Annotated

from byok_auth.sessions import SessionData, SessionStore
from byok_contracts.identity import SignInRequest, SignInResponse, UserResponse
from byok_database import User
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from byok_control_api.identity import Session, authenticate_user

router = APIRouter(prefix="/api/auth", tags=["authentication"])


def get_store(request: Request) -> SessionStore:
    return request.app.state.session_store


Store = Annotated[SessionStore, Depends(get_store)]


async def get_current_session(request: Request, store: Store) -> SessionData:
    cookie_name = request.app.state.settings.session_cookie_name
    token = request.cookies.get(cookie_name)
    data = await store.load(token) if token else None
    if data is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return data


CurrentSession = Annotated[SessionData, Depends(get_current_session)]


async def get_current_user(
    identity: CurrentSession, session: Session, request: Request, store: Store
) -> User:
    user = await session.get(User, identity.user_id)
    if user is None:
        await store.revoke(request.cookies[request.app.state.settings.session_cookie_name])
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def validate_mutation(request: Request) -> Response | None:
    """Reject browser requests from other origins and validate session-bound CSRF tokens."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return None
    origin = request.headers.get("origin")
    if origin is not None and origin not in request.app.state.settings.dashboard_origins:
        return Response(status_code=403, content="Untrusted origin")
    token = request.cookies.get(request.app.state.settings.session_cookie_name)
    if token:
        data = await request.app.state.session_store.load(token)
        if data is None:
            if request.url.path in {"/api/auth/sign-in", "/api/auth/sign-out"}:
                return None
            return Response(status_code=401, content="Authentication required")
        supplied = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(supplied.encode(), data.csrf_token.encode()):
            return Response(status_code=403, content="Invalid CSRF token")
    return None


@router.post("/sign-in", response_model=SignInResponse)
async def sign_in(
    payload: SignInRequest, request: Request, response: Response, session: Session, store: Store
) -> SignInResponse:
    # JSON-only requests cannot be sent by cross-site HTML forms.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="Content-Type must be application/json")
    user = await authenticate_user(session, str(payload.email), payload.password.get_secret_value())
    token, data = await store.create(user.id)
    settings = request.app.state.settings
    old_token = request.cookies.get(settings.session_cookie_name)
    if old_token:
        await store.revoke(old_token)
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return SignInResponse(user=UserResponse.model_validate(user), csrf_token=data.csrf_token)


@router.get("/me", response_model=SignInResponse)
async def current_user(
    user: CurrentUser, identity: CurrentSession, response: Response
) -> SignInResponse:
    response.headers["Cache-Control"] = "no-store"
    return SignInResponse(user=UserResponse.model_validate(user), csrf_token=identity.csrf_token)


@router.post("/sign-out", status_code=204)
async def sign_out(request: Request, response: Response, store: Store) -> None:
    settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        await store.revoke(token)
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"

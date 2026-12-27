from datetime import UTC, datetime

from fastapi import APIRouter, Request, Response, status

from app.auth.dependencies import CurrentContext, SessionDep
from app.config import get_settings
from app.schemas.auth import AuthResponse, LoginRequest, OrganizationOut, RegisterRequest, UserOut
from app.security.rate_limit import enforce_rate_limit
from app.services import auth as auth_service
from app.services.auth import SessionContext

router = APIRouter(prefix="/auth", tags=["auth"])


def _auth_response(context: SessionContext) -> AuthResponse:
    return AuthResponse(
        user=UserOut.model_validate(context.user),
        organization=OrganizationOut.model_validate(context.organization),
        role=context.membership.role,
    )


def _set_session_cookie(response: Response, token: str, expires_at: datetime) -> None:
    settings = get_settings()
    max_age = max(0, int((expires_at - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
        max_age=max_age,
        expires=expires_at,
    )


def _clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=AuthResponse)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> AuthResponse:
    settings = get_settings()
    await enforce_rate_limit(
        request,
        scope="auth_register",
        limit=settings.auth_rate_limit_requests,
        window_seconds=settings.auth_rate_limit_window_seconds,
        subject=str(payload.email).casefold(),
    )
    context, token = await auth_service.register(
        session,
        email=str(payload.email),
        password=payload.password,
        display_name=payload.display_name,
        organization_name=payload.organization_name,
    )
    _set_session_cookie(response, token, context.session.expires_at)
    return _auth_response(context)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> AuthResponse:
    settings = get_settings()
    await enforce_rate_limit(
        request,
        scope="auth_login",
        limit=settings.auth_rate_limit_requests,
        window_seconds=settings.auth_rate_limit_window_seconds,
        subject=str(payload.email).casefold(),
    )
    context, token = await auth_service.login(
        session, email=str(payload.email), password=payload.password
    )
    _set_session_cookie(response, token, context.session.expires_at)
    return _auth_response(context)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    context: CurrentContext,
    session: SessionDep,
) -> None:
    await auth_service.revoke_session(session, context.session)
    _clear_session_cookie(response)


@router.get("/me", response_model=AuthResponse)
async def me(context: CurrentContext) -> AuthResponse:
    return _auth_response(context)

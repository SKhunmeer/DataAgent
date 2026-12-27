from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_session
from app.errors import ForbiddenError, UnauthorizedError
from app.services import auth as auth_service
from app.services.auth import SessionContext

settings = get_settings()

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_context(
    request: Request,
    session: SessionDep,
) -> SessionContext:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise UnauthorizedError("Authentication required.", code="not_authenticated")
    context = await auth_service.resolve_session(session, token)
    if context is None:
        raise UnauthorizedError("Session is invalid or expired.", code="invalid_session")
    return context


CurrentContext = Annotated[SessionContext, Depends(get_current_context)]


def require_roles(*allowed_roles: str) -> Callable[..., SessionContext]:
    async def dependency(context: CurrentContext) -> SessionContext:
        if context.membership.role not in allowed_roles:
            raise ForbiddenError(
                "You do not have permission for this action.",
                code="insufficient_role",
            )
        return context

    return dependency

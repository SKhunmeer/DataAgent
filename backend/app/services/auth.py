import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.errors import ConflictError, ForbiddenError, UnauthorizedError
from app.models.identity import Membership, Organization, User, UserSession
from app.observability.metrics import metrics

logger = logging.getLogger("datasentinel.auth")

_password_hasher = PasswordHasher()
# Used to keep login timing similar when the email address does not exist.
_DUMMY_HASH = _password_hasher.hash("datasentinel-dummy-password-for-timing")


@dataclass(frozen=True)
class SessionContext:
    user: User
    organization: Organization
    membership: Membership
    session: UserSession


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def _hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "organization"
    return f"{base}-{secrets.token_hex(4)}"


def _new_session(user_id: object) -> tuple[str, UserSession]:
    settings = get_settings()
    token = secrets.token_urlsafe(32)
    user_session = UserSession(
        user_id=user_id,  # type: ignore[arg-type]
        token_hash=_hash_session_token(token),
        expires_at=datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours),
    )
    return token, user_session


async def _get_primary_membership(
    session: AsyncSession, user_id: object
) -> tuple[Membership, Organization]:
    result = await session.execute(
        select(Membership, Organization)
        .join(Organization, Organization.id == Membership.organization_id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at.asc(), Membership.id.asc())
        .limit(1)
    )
    row = result.first()
    if row is None:
        raise ForbiddenError(
            "You do not belong to an organization.",
            code="no_organization_membership",
        )
    return row[0], row[1]


async def register(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str,
    organization_name: str,
) -> tuple[SessionContext, str]:
    normalized_email = normalize_email(email)
    existing = await session.execute(
        select(User.id).where(func.lower(User.email) == normalized_email)
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("An account with this email already exists.", code="email_taken")

    organization = Organization(name=organization_name.strip(), slug=_slugify(organization_name))
    session.add(organization)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "An account with this email already exists.", code="email_taken"
        ) from exc

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        display_name=display_name.strip(),
    )
    session.add(user)
    try:
        await session.flush()
        membership = Membership(organization_id=organization.id, user_id=user.id, role="owner")
        session.add(membership)
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "An account with this email already exists.", code="email_taken"
        ) from exc

    token, user_session = _new_session(user.id)
    session.add(user_session)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "An account with this email already exists.", code="email_taken"
        ) from exc

    logger.info(
        "User registered",
        extra={
            "event": "auth.register",
            "user_id": str(user.id),
            "organization_id": str(organization.id),
        },
    )
    context = SessionContext(
        user=user, organization=organization, membership=membership, session=user_session
    )
    return context, token


async def login(session: AsyncSession, *, email: str, password: str) -> tuple[SessionContext, str]:
    # Housekeeping runs before any ORM objects are loaded, so rollback on failure is safe.
    await prune_expired_sessions(session)
    normalized_email = normalize_email(email)
    result = await session.execute(select(User).where(func.lower(User.email) == normalized_email))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        try:
            _password_hasher.verify(_DUMMY_HASH, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass
        raise UnauthorizedError("Invalid email or password.", code="invalid_credentials")

    try:
        _password_hasher.verify(user.password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError) as exc:
        raise UnauthorizedError("Invalid email or password.", code="invalid_credentials") from exc

    if _password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    membership, organization = await _get_primary_membership(session, user.id)
    token, user_session = _new_session(user.id)
    session.add(user_session)
    await session.commit()

    logger.info(
        "User logged in",
        extra={
            "event": "auth.login",
            "user_id": str(user.id),
            "organization_id": str(organization.id),
        },
    )
    context = SessionContext(
        user=user, organization=organization, membership=membership, session=user_session
    )
    return context, token


async def prune_expired_sessions(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete expired session rows so the sessions table does not grow without bound.

    Revoked sessions are intentionally retained until they expire so audit/revocation
    state remains inspectable for the lifetime of the token.
    """
    now = now or datetime.now(UTC)
    try:
        result = await session.execute(
            delete(UserSession).where(UserSession.expires_at <= now),
            execution_options={"synchronize_session": False},
        )
        await session.flush()
    except SQLAlchemyError:
        # An async session cannot be reused after a failed statement.
        await session.rollback()
        logger.warning(
            "Could not prune expired sessions",
            extra={"event": "auth.session_prune_failed"},
            exc_info=True,
        )
        metrics.incr("datasentinel_db_failures_total", component="session_prune")
        return 0
    pruned = int(result.rowcount or 0)
    if pruned:
        metrics.incr("datasentinel_sessions_pruned_total", amount=pruned)
        logger.info(
            "Expired sessions pruned",
            extra={"event": "auth.sessions_pruned", "count": pruned},
        )
    return pruned


async def resolve_session(session: AsyncSession, token: str) -> SessionContext | None:
    if not token:
        return None
    token_hash = _hash_session_token(token)
    now = datetime.now(UTC)
    result = await session.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            User.is_active.is_(True),
        )
    )
    row = result.first()
    if row is None:
        return None
    user_session, user = row
    membership, organization = await _get_primary_membership(session, user.id)
    return SessionContext(
        user=user, organization=organization, membership=membership, session=user_session
    )


async def revoke_session(session: AsyncSession, user_session: UserSession) -> None:
    if user_session.revoked_at is None:
        user_session.revoked_at = datetime.now(UTC)
        await session.commit()
        logger.info(
            "User logged out",
            extra={
                "event": "auth.logout",
                "user_id": str(user_session.user_id),
                "session_id": str(user_session.id),
            },
        )

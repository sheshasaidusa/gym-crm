import hmac
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.app_tokens import app_user_of
from app.core.config import settings
from app.core.db import get_db, utcnow
from app.core.security import decode_token
from app.modules.auth.models import User
from app.modules.gyms.models import Role, StaffMembership
from app.modules.members.models import Member

if TYPE_CHECKING:
    from app.modules.attendance.models import Device

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
MEMBER_ACCESS_COOKIE = "m_access"
MEMBER_REFRESH_COOKIE = "m_refresh"

DbSession = Annotated[AsyncSession, Depends(get_db)]


@dataclass(frozen=True)
class TenantContext:
    """Who is calling and which gym they are acting in. Every tenant query uses gym_id."""

    user: User
    gym_id: uuid.UUID
    role: Role
    branch_id: uuid.UUID | None


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _extract_access_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(ACCESS_COOKIE)


async def get_tenant_context(request: Request, db: DbSession) -> TenantContext:
    token = _extract_access_token(request)
    if not token:
        raise _unauthorized()
    try:
        payload = decode_token(token, "access")
        user_id = uuid.UUID(payload["sub"])
        gym_id = uuid.UUID(payload["gym"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise _unauthorized("Invalid or expired token") from exc

    # Role comes from the database, not the token, so role changes and removals apply at once.
    membership = await db.scalar(
        select(StaffMembership).where(
            StaffMembership.user_id == user_id, StaffMembership.gym_id == gym_id
        )
    )
    if membership is None or not membership.is_active or not membership.user.is_active:
        raise _unauthorized("No access to this gym")
    return TenantContext(
        user=membership.user, gym_id=gym_id, role=membership.role, branch_id=membership.branch_id
    )


CurrentContext = Annotated[TenantContext, Depends(get_tenant_context)]


@dataclass(frozen=True)
class MemberContext:
    """A gym member signed in to the member app. It carries no staff role and can only
    reach /api/m/* routes; staff tokens are rejected there too."""

    member: Member
    gym_id: uuid.UUID
    app_locked: bool = False  # in the gym app, with a membership that ended too long ago


LAST_SEEN_EVERY = timedelta(hours=1)  # "last opened" needs no more detail, so write rarely


async def _app_member_context(token: str, app_gym: str, db: AsyncSession) -> MemberContext:
    """Someone in the gym app: their Supabase sign-in plus which gym's app they're in."""
    from app.modules.app_access.service import app_open_until, is_locked
    from app.modules.gyms.models import Gym
    from app.modules.member_app.models import MemberAccount
    from app.modules.members.service import gym_today

    try:
        app_user_id = await app_user_of(token)
        app_gym_id = uuid.UUID(app_gym)
    except (jwt.PyJWTError, ValueError) as exc:
        raise _unauthorized("Invalid or expired token") from exc
    account = await db.scalar(
        select(MemberAccount)
        .join(Gym, Gym.id == MemberAccount.gym_id)
        .where(Gym.app_gym_id == app_gym_id, MemberAccount.app_user_id == app_user_id)
    )
    if account is None:  # never used a code, or staff turned them off
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account needs a code from the gym")
    member = await db.get_one(Member, account.member_id)
    now = utcnow()
    if account.app_last_seen_at is None or now - account.app_last_seen_at > LAST_SEEN_EVERY:
        account.app_last_seen_at = now
        await db.commit()
    locked = is_locked(await app_open_until(db, member.id), await gym_today(db, account.gym_id))
    return MemberContext(member=member, gym_id=account.gym_id, app_locked=locked)


async def get_member_context(request: Request, db: DbSession) -> MemberContext:
    from app.modules.member_app.models import MemberAccount

    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    if token and (app_gym := request.headers.get("X-App-Gym")):
        return await _app_member_context(token, app_gym, db)
    token = token or request.cookies.get(MEMBER_ACCESS_COOKIE)
    if not token:
        raise _unauthorized()
    try:
        payload = decode_token(token, "m_access")
        member_id = uuid.UUID(payload["sub"])
        gym_id = uuid.UUID(payload["gym"])
        version = int(payload["tv"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise _unauthorized("Invalid or expired token") from exc

    # Checked against the database so disabling access or resetting a PIN signs them out at once.
    account = await db.scalar(
        select(MemberAccount).where(
            MemberAccount.member_id == member_id, MemberAccount.gym_id == gym_id
        )
    )
    if (
        account is None
        or account.disabled_at is not None
        or account.pin_hash is None
        or account.token_version != version
    ):
        raise _unauthorized("Session expired")
    member = await db.get(Member, member_id)
    if member is None:
        raise _unauthorized("Session expired")
    return MemberContext(member=member, gym_id=gym_id)


CurrentMember = Annotated[MemberContext, Depends(get_member_context)]


async def get_unlocked_member(ctx: CurrentMember) -> MemberContext:
    if ctx.app_locked:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Your membership has ended. Renew it to open the app."
        )
    return ctx


# Everything but /api/m/me, which the locked screen still needs to say what ended and when.
UnlockedMember = Annotated[MemberContext, Depends(get_unlocked_member)]


async def require_app_server(request: Request) -> None:
    """The gym app's own server functions, which hold a shared secret. Never a phone."""
    expected = settings.app_server_key
    given = request.headers.get("X-App-Server-Key", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        raise _unauthorized("Unknown app server")


@dataclass(frozen=True)
class DeviceContext:
    """A scanner or turnstile calling with its API key. It can only report punches."""

    device: "Device"
    gym_id: uuid.UUID


async def get_device(request: Request, db: DbSession) -> DeviceContext:
    import hashlib

    from app.modules.attendance.models import Device

    key = request.headers.get("X-Device-Key", "").strip()
    if not key:
        raise _unauthorized("Missing device key")
    device = await db.scalar(
        select(Device).where(Device.api_key_hash == hashlib.sha256(key.encode()).hexdigest())
    )
    if device is None or not device.is_active:
        raise _unauthorized("Unknown or disabled device")
    return DeviceContext(device=device, gym_id=device.gym_id)


CurrentDevice = Annotated[DeviceContext, Depends(get_device)]


def require_roles(*roles: Role) -> Callable:
    async def checker(ctx: CurrentContext) -> TenantContext:
        if ctx.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have permission to do this")
        return ctx

    return checker


ManagerContext = Annotated[TenantContext, Depends(require_roles(Role.OWNER, Role.MANAGER))]
OwnerContext = Annotated[TenantContext, Depends(require_roles(Role.OWNER))]

"""Codes for the gym app: who has one, who has used one, and how long the app stays open.

A code is the only way in. Staff make one for one member; it works once, for 7 days, and ties
that member to the app account that used it.
"""

import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dates import zone
from app.core.db import utcnow
from app.modules.gyms.models import Gym
from app.modules.member_app.models import MemberAccount
from app.modules.members.models import Member, Membership

CODE_DAYS = 7
GRACE_DAYS = 7  # the app stays open this long after a membership ends, asking them to renew
# No 0/O or 1/I, which people mix up when reading a code out.
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_LENGTH = 8


# --- How long the app stays open ------------------------------------------------------------


def last_end_date() -> ColumnElement[date | None]:
    """Correlated subquery: the end of the member's last membership that wasn't cancelled."""
    return (
        select(func.max(Membership.end_date))
        .where(Membership.member_id == Member.id, Membership.cancelled_at.is_(None))
        .correlate(Member)
        .scalar_subquery()
    )


async def app_open_until(db: AsyncSession, member_id: uuid.UUID) -> date | None:
    """The last day the app stays open, or None if they have never had a membership."""
    end = await db.scalar(select(last_end_date()).where(Member.id == member_id))
    return end + timedelta(days=GRACE_DAYS) if end else None


async def locks_at(db: AsyncSession, member_id: uuid.UUID, gym: Gym) -> datetime | None:
    """The moment the app locks: midnight at the gym after its last open day."""
    last = await app_open_until(db, member_id)
    if last is None:
        return None
    local = datetime.combine(last + timedelta(days=1), time.min, zone(gym.timezone))
    return local.astimezone(UTC)


def stays_open(end: date | None, today: date) -> bool:
    return end is not None and end + timedelta(days=GRACE_DAYS) >= today


def is_locked(open_until: date | None, today: date) -> bool:
    return open_until is None or open_until < today


# --- Where each member stands ---------------------------------------------------------------


def state_expr(now: datetime) -> ColumnElement[str]:
    """none | code | using | off, from the outer-joined MemberAccount row."""
    a = MemberAccount
    return case(
        (a.app_user_id.is_not(None), "using"),
        (and_(a.app_code.is_not(None), a.app_code_expires_at > now), "code"),
        (a.app_off_at.is_not(None), "off"),
        else_="none",
    )


def has_live_code(account: MemberAccount, now: datetime) -> bool:
    return (
        account.app_user_id is None
        and account.app_code is not None
        and account.app_code_expires_at is not None
        and account.app_code_expires_at > now
    )


# --- Making, using and ending access --------------------------------------------------------


async def _new_code(db: AsyncSession) -> str:
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        taken = await db.scalar(select(MemberAccount.id).where(MemberAccount.app_code == code))
        if taken is None:
            return code


async def give_code(db: AsyncSession, member: Member, account: MemberAccount | None) -> None:
    if account is None:
        account = MemberAccount(gym_id=member.gym_id, member_id=member.id)
        db.add(account)
    account.app_code = await _new_code(db)
    account.app_code_expires_at = utcnow() + timedelta(days=CODE_DAYS)
    await db.flush()


def disconnect(account: MemberAccount) -> None:
    account.app_user_id = None
    account.app_code = None
    account.app_code_expires_at = None
    account.app_linked_at = None
    account.app_last_seen_at = None


async def use_code(db: AsyncSession, code: str, app_user_id: uuid.UUID) -> MemberAccount:
    """Ties an app account to the member the code was made for, at that member's gym: every gym
    shares one app, and codes are unique across gyms. Safe to repeat: the same account
    sending the same code again gets the same answer, so a lost reply never wastes a code."""
    # One message for every kind of wrong code, so guessing teaches nothing.
    wrong = HTTPException(
        status.HTTP_404_NOT_FOUND,
        "That code isn't right or has expired. Ask the gym for a new one.",
    )
    already = HTTPException(
        status.HTTP_409_CONFLICT, "This app account already belongs to another member here"
    )
    account = await db.scalar(
        select(MemberAccount)
        .join(Gym, Gym.id == MemberAccount.gym_id)
        .where(MemberAccount.app_code == code, Gym.app_gym_id.is_not(None))
    )
    if account is None:
        raise wrong
    if account.app_user_id == app_user_id:
        return account
    now = utcnow()
    if not has_live_code(account, now):
        raise wrong
    other = await db.scalar(
        select(MemberAccount.id).where(
            MemberAccount.gym_id == account.gym_id, MemberAccount.app_user_id == app_user_id
        )
    )
    if other is not None:
        raise already
    try:
        # The conditions are repeated here so two phones racing for one code can't both win,
        # and a code cancelled a moment ago can't be used.
        won = await db.execute(
            update(MemberAccount)
            .where(
                MemberAccount.id == account.id,
                MemberAccount.app_code == code,
                MemberAccount.app_user_id.is_(None),
            )
            .values(
                app_user_id=app_user_id, app_linked_at=now, app_last_seen_at=now, app_off_at=None
            )
        )
    except IntegrityError as exc:
        raise already from exc
    if won.rowcount != 1:
        raise wrong
    return account

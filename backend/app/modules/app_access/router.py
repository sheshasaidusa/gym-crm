"""App access: staff make codes for the gym app and see who is using it. The app's own server
functions call `/app-server/*` to use a code or to disconnect a deleted account."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from app.core.db import utcnow
from app.core.deps import DbSession, TenantContext, require_app_server
from app.core.permissions import Cap, ensure_member_visible, require, scope_members
from app.core.ratelimit import RateLimiter
from app.core.schemas import Page
from app.modules.app_access import service
from app.modules.app_access.schemas import (
    AppAccessCounts,
    AppAccessItem,
    AppState,
    LinkIn,
    LinkOut,
    MakeCodesIn,
    MakeCodesOut,
    SkippedMember,
    UnlinkIn,
)
from app.modules.app_access.sync import AppSyncDep
from app.modules.audit import service as audit
from app.modules.gyms.models import Gym
from app.modules.member_app.models import MemberAccount
from app.modules.members.models import Member
from app.modules.members.router import filter_members
from app.modules.members.service import gym_today
from app.modules.members.status import CurrentMembership, current_membership_id, status_expr


async def _staff(
    ctx: Annotated[TenantContext, require(Cap.MEMBERS_VIEW)], db: DbSession
) -> TenantContext:
    """Anyone who can see members (trainers: their own clients), once the gym has its app."""
    if not (await db.get_one(Gym, ctx.gym_id)).app_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Your gym's app isn't set up yet")
    return ctx


StaffContext = Annotated[TenantContext, Depends(_staff)]

router = APIRouter(prefix="/app-access", tags=["app-access"])


@router.get("", response_model=Page[AppAccessItem])
async def list_access(
    ctx: StaffContext,
    db: DbSession,
    q: str | None = None,
    state: AppState | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    today = await gym_today(db, ctx.gym_id)
    state_of = service.state_expr(utcnow())
    stmt = (
        select(Member, MemberAccount, status_expr(today), state_of, service.last_end_date())
        .select_from(Member)
        .outerjoin(MemberAccount, MemberAccount.member_id == Member.id)
        .outerjoin(CurrentMembership, CurrentMembership.id == current_membership_id(today))
    )
    stmt = scope_members(filter_members(stmt, ctx.gym_id, q, None, None, None), ctx)
    if state:
        stmt = stmt.where(state_of == state)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.order_by(func.lower(Member.name), Member.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = []
    for member, account, membership, current, end in rows.all():
        has_code = current == "code"
        items.append(
            AppAccessItem(
                member_id=member.id,
                name=member.name,
                phone=member.phone,
                membership_status=membership,
                state=current,
                can_make_code=current in ("none", "off") and service.stays_open(end, today),
                code=account.app_code if has_code else None,
                code_expires_at=account.app_code_expires_at if has_code else None,
                joined_at=account.app_linked_at if current == "using" else None,
                last_opened_at=account.app_last_seen_at if current == "using" else None,
                turned_off_at=account.app_off_at if current == "off" else None,
            )
        )
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/counts", response_model=AppAccessCounts)
async def access_counts(ctx: StaffContext, db: DbSession, q: str | None = None):
    state_of = service.state_expr(utcnow()).label("state")
    stmt = (
        select(state_of)
        .select_from(Member)
        .outerjoin(MemberAccount, MemberAccount.member_id == Member.id)
    )
    states = scope_members(filter_members(stmt, ctx.gym_id, q, None, None, None), ctx).subquery()
    counts = AppAccessCounts()
    for key, n in await db.execute(select(states.c.state, func.count()).group_by(states.c.state)):
        setattr(counts, key, n)
        counts.all += n
    return counts


@router.post("/codes", response_model=MakeCodesOut)
async def make_codes(body: MakeCodesIn, ctx: StaffContext, db: DbSession):
    """A code each for one or more members. Members who don't need one, or can't have one, are
    skipped, so a code that was already sent keeps working."""
    today = await gym_today(db, ctx.gym_id)
    stmt = (
        select(Member, MemberAccount, service.last_end_date())
        .outerjoin(MemberAccount, MemberAccount.member_id == Member.id)
        .where(Member.gym_id == ctx.gym_id, Member.id.in_(body.member_ids))
        .order_by(func.lower(Member.name))
    )
    rows = (await db.execute(scope_members(stmt, ctx))).all()
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    now = utcnow()
    made: list[Member] = []
    skipped: list[SkippedMember] = []
    for member, account, end in rows:
        if account is not None and account.app_user_id is not None:
            reason = "using"
        elif account is not None and service.has_live_code(account, now):
            reason = "has_code"
        elif not service.stays_open(end, today):
            reason = "no_membership"
        else:
            await service.give_code(db, member, account)
            made.append(member)
            continue
        skipped.append(SkippedMember(member_id=member.id, name=member.name, reason=reason))
    if len(made) == 1:
        audit.record(db, ctx, "member.app_code", f"Made an app code for {made[0].name}", made[0].id)
    elif made:
        audit.record(
            db,
            ctx,
            "member.app_code",
            f"Made app codes for {len(made)} members",
            details={"member_ids": [m.id for m in made]},
        )
    await db.commit()
    return MakeCodesOut(made=len(made), skipped=skipped)


async def _account(
    db: DbSession, ctx: TenantContext, member_id: uuid.UUID
) -> tuple[Member, MemberAccount | None]:
    row = (
        await db.execute(
            select(Member, MemberAccount)
            .outerjoin(MemberAccount, MemberAccount.member_id == Member.id)
            .where(Member.gym_id == ctx.gym_id, Member.id == member_id)
        )
    ).first()
    ensure_member_visible(ctx, row[0] if row else None)
    return row[0], row[1]


@router.delete("/{member_id}/code", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_code(member_id: uuid.UUID, ctx: StaffContext, db: DbSession) -> None:
    member, account = await _account(db, ctx, member_id)
    if account is not None and account.app_user_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{member.name} has already used this code")
    if account is None or account.app_code is None:
        return
    account.app_code = None
    account.app_code_expires_at = None
    audit.record(
        db, ctx, "member.app_code_cancelled", f"Cancelled {member.name}'s app code", member.id
    )
    await db.commit()


@router.delete("/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def turn_off(member_id: uuid.UUID, ctx: StaffContext, db: DbSession, app: AppSyncDep) -> None:
    """Disconnects the app account. They need a new code to get back in."""
    member, account = await _account(db, ctx, member_id)
    if account is None or account.app_user_id is None:
        return
    await app.changed(db, member.id)
    service.disconnect(account)
    account.app_off_at = utcnow()
    audit.record(db, ctx, "member.app_off", f"Turned off the app for {member.name}", member.id)
    await db.commit()


# --- The app's server functions -------------------------------------------------------------

server_router = APIRouter(
    prefix="/app-server", tags=["app-server"], dependencies=[Depends(require_app_server)]
)

# Per app account: calls arrive from the app's server, so the caller's IP says nothing.
code_limiter = RateLimiter(10, 15 * 60, "Too many tries. Wait 15 minutes and try again.")


@server_router.post("/link", response_model=LinkOut)
async def link(body: LinkIn, db: DbSession):
    code_limiter.check(str(body.app_user_id))
    account = await service.use_code(db, body.code, body.app_user_id, body.app_gym_id)
    member = await db.get_one(Member, account.member_id)
    gym = await db.get_one(Gym, account.gym_id)
    open_until = await service.app_open_until(db, member.id)
    locks_at = await service.locks_at(db, member.id, gym)
    await db.commit()
    return LinkOut(
        app_gym_id=body.app_gym_id,
        first_name=member.name.split()[0],
        open_until=open_until,
        locks_at=locks_at,
    )


@server_router.post("/unlink", status_code=status.HTTP_204_NO_CONTENT)
async def unlink(body: UnlinkIn, db: DbSession) -> None:
    """Someone deleted their app account: forget it at every gym. Safe to repeat."""
    accounts = await db.scalars(
        select(MemberAccount).where(MemberAccount.app_user_id == body.app_user_id)
    )
    for account in accounts.all():
        service.disconnect(account)
    await db.commit()

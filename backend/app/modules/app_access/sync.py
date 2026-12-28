"""Keeps the gym app's copy of who may use it up to date.

The app locks people out on its own servers, so it must hear when a membership changes or staff
turn someone off. Each change is queued in the same transaction, sent straight after the request,
and sent again by the scheduler until the app has answered.
"""

import logging
import uuid
from collections import defaultdict
from typing import Annotated

import httpx
from fastapi import BackgroundTasks, Depends
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.db import get_sessionmaker
from app.modules.app_access import service
from app.modules.app_access.models import AppAccessChange
from app.modules.gyms.models import Gym
from app.modules.member_app.models import MemberAccount

log = logging.getLogger("gym_crm.app_access")

BATCH = 200


class AppSync:
    """Route dependency. Call `changed` before the commit; sending happens after the response."""

    def __init__(
        self,
        background: BackgroundTasks,
        sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)],
    ):
        self.background = background
        self.sessions = sessions

    async def changed(self, db: AsyncSession, member_id: uuid.UUID) -> None:
        account = await db.scalar(
            select(MemberAccount).where(
                MemberAccount.member_id == member_id, MemberAccount.app_user_id.is_not(None)
            )
        )
        if account is not None:
            db.add(AppAccessChange(gym_id=account.gym_id, app_user_id=account.app_user_id))
            self.background.add_task(send_changes, self.sessions)


AppSyncDep = Annotated[AppSync, Depends()]


async def _account(db: AsyncSession, gym_id: uuid.UUID, user: uuid.UUID) -> MemberAccount | None:
    return await db.scalar(
        select(MemberAccount)
        .where(MemberAccount.gym_id == gym_id, MemberAccount.app_user_id == user)
        .execution_options(populate_existing=True)
    )


async def _state(db: AsyncSession, gym: Gym, user: uuid.UUID) -> dict:
    account = await _account(db, gym.id, user)
    locks = await service.locks_at(db, account.member_id, gym) if account else None
    return {
        "app_user_id": str(user),
        "app_gym_id": str(gym.app_gym_id),
        "linked": account is not None,
        "locks_at": locks.isoformat() if locks else None,
    }


async def _send(client: httpx.AsyncClient, body: dict) -> bool:
    """Returns whether that app account still exists. Raises httpx.HTTPError if it wasn't saved."""
    res = await client.post(
        f"{settings.app_supabase_url.rstrip('/')}/functions/v1/member-access",
        json=body,
        headers={"X-App-Server-Key": settings.app_server_key},
    )
    res.raise_for_status()
    return res.json()["exists"]


async def send_changes(
    sessions: async_sessionmaker[AsyncSession], transport: httpx.AsyncBaseTransport | None = None
) -> int:
    """Sends everything waiting. Safe to run twice at once. Returns how many accounts were sent."""
    if not settings.app_supabase_url or not settings.app_server_key:
        return 0
    sent = 0
    async with sessions() as db, httpx.AsyncClient(timeout=15, transport=transport) as client:
        waiting: dict[tuple[uuid.UUID, uuid.UUID], list[uuid.UUID]] = defaultdict(list)
        rows = await db.scalars(
            select(AppAccessChange).order_by(AppAccessChange.created_at).limit(BATCH)
        )
        for row in rows.all():
            waiting[(row.gym_id, row.app_user_id)].append(row.id)
        for (gym_id, user), ids in waiting.items():
            gym = await db.get_one(Gym, gym_id)
            if gym.app_gym_id is not None:
                try:
                    exists, state = True, None
                    # Something may change while a request is on its way, and an older one may land
                    # last. Whoever finds the state different afterwards sends it again.
                    while exists and state != (now := await _state(db, gym, user)):
                        await db.commit()  # don't hold a transaction open during the request
                        exists, state = await _send(client, now), now
                except (httpx.HTTPError, KeyError, ValueError) as exc:
                    log.warning("The gym app didn't take an access change: %s", type(exc).__name__)
                    await db.rollback()
                    if isinstance(exc, httpx.TransportError):
                        break  # it can't be reached at all; the rest would fail too
                    continue
                if not exists and (account := await _account(db, gym_id, user)):
                    service.disconnect(account)  # they deleted their app account
                sent += 1
            await db.execute(delete(AppAccessChange).where(AppAccessChange.id.in_(ids)))
            await db.commit()
    return sent

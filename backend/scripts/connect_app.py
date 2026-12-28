"""Connects a gym to its member app, which shows staff the App access page.

    python scripts/connect_app.py                         # list gyms and their app ids
    python scripts/connect_app.py <crm gym id> <app gym id>
    python scripts/connect_app.py <crm gym id> --off      # hide App access again

The app gym id is the gym's id in the app's Supabase project (its row in the `gyms` table). Changing
it for a gym whose members already use the app disconnects them, so that needs --force.
"""

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select  # noqa: E402

from app import models  # noqa: E402, F401
from app.core.db import SessionLocal  # noqa: E402
from app.modules.gyms.models import Gym  # noqa: E402
from app.modules.member_app.models import MemberAccount  # noqa: E402


async def main(args: list[str]) -> None:
    force = "--force" in args
    args = [a for a in args if a != "--force"]
    async with SessionLocal() as db:
        if not args:
            for gym in (await db.scalars(select(Gym).order_by(Gym.name))).all():
                print(f"{gym.id}  {gym.app_gym_id or '-':<36}  {gym.name}")
            return
        if len(args) != 2:
            sys.exit(__doc__)
        try:
            gym_id = uuid.UUID(args[0])
            app_gym_id = None if args[1] == "--off" else uuid.UUID(args[1])
        except ValueError:
            sys.exit(f"Both ids must be UUIDs.\n\n{__doc__}")
        gym = await db.get(Gym, gym_id)
        if gym is None:
            sys.exit("No gym with that id. Run without arguments to list them.")
        if app_gym_id is not None:
            other = await db.scalar(
                select(Gym.name).where(Gym.app_gym_id == app_gym_id, Gym.id != gym.id)
            )
            if other:
                sys.exit(f"That app already belongs to {other}.")
        using = await db.scalar(
            select(func.count())
            .select_from(MemberAccount)
            .where(MemberAccount.gym_id == gym.id, MemberAccount.app_user_id.is_not(None))
        )
        if using and app_gym_id != gym.app_gym_id and not force:
            sys.exit(f"{using} member(s) of {gym.name} use the app now. Add --force to go ahead.")
        gym.app_gym_id = app_gym_id
        await db.commit()
        print(f"{gym.name}: {'app access is on' if app_gym_id else 'app access is off'}")
        if app_gym_id is not None:
            print("When its released app takes codes, require them in the app's Supabase project:")
            print(f"  update public.gyms set codes_on = true where id = '{app_gym_id}';")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))

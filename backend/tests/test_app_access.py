"""Gym app access: making and using codes, app sign-ins, the lock after expiry, and scope."""

import json
import uuid
from datetime import datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.core import app_tokens
from app.core.config import Settings, check_production, settings
from app.core.db import utcnow
from app.modules.app_access import service, sync
from app.modules.app_access.models import AppAccessChange
from app.modules.gyms.models import Gym
from app.modules.member_app.models import MemberAccount
from app.modules.members.models import Membership
from tests.conftest import Account
from tests.helpers import days, make_member, make_plan, make_staff, today

SERVER_KEY = "test-app-server-key-that-is-long-enough"
SUPABASE = "https://app.example.com"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())
APP_GYM = uuid.uuid4()
OTHER_APP_GYM = uuid.uuid4()


def public_jwk(key, kid: str) -> dict:
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    return {**jwk, "kid": kid, "alg": "ES256", "use": "sig"}


@pytest.fixture(autouse=True)
def app_settings(monkeypatch, request):
    async def keys(url: str) -> list[dict]:
        assert url == f"{SUPABASE}/auth/v1/.well-known/jwks.json"
        return [public_jwk(KEY, "k1")]

    monkeypatch.setattr(settings, "app_server_key", SERVER_KEY)
    monkeypatch.setattr(settings, "app_supabase_url", SUPABASE)
    monkeypatch.setattr(app_tokens, "fetch_keys", keys)

    async def unreachable(client, body):
        raise httpx.ConnectError("no network in tests")

    if "app_server" not in request.fixturenames:
        monkeypatch.setattr(sync, "_send", unreachable)
    app_tokens.reset_keys()
    yield
    app_tokens.reset_keys()


async def connect(sessions, acct: Account, app_gym: uuid.UUID = APP_GYM) -> None:
    async with sessions() as db:
        await db.execute(
            update(Gym).where(Gym.id == uuid.UUID(acct.gym_id)).values(app_gym_id=app_gym)
        )
        await db.commit()


@pytest.fixture
async def gym(owner: Account, sessions) -> Account:
    """The owner of a gym that has its app."""
    await connect(sessions, owner)
    return owner


async def paying(client: AsyncClient, acct: Account, name="Asha Rao", start=-5, **extra) -> dict:
    """A member on a 30 day plan that started `-start` days ago."""
    plan = await make_plan(
        client, acct, name=f"Plan {uuid.uuid4().hex[:6]}", duration_value=30, duration_unit="day"
    )
    return await make_member(
        client,
        acct,
        name=name,
        membership={"plan_id": plan["id"], "start_date": days(start)},
        **extra,
    )


async def make_codes(client: AsyncClient, acct: Account, *ids: str) -> dict:
    res = await client.post(
        "/api/app-access/codes", json={"member_ids": list(ids)}, headers=acct.headers
    )
    assert res.status_code == 200, res.text
    return res.json()


async def row(client: AsyncClient, acct: Account, member_id: str) -> dict:
    items = (await client.get("/api/app-access", headers=acct.headers)).json()["items"]
    return next(i for i in items if i["member_id"] == member_id)


async def code_for(client: AsyncClient, acct: Account, member_id: str) -> str:
    assert (await make_codes(client, acct, member_id))["made"] == 1
    return (await row(client, acct, member_id))["code"]


async def link(client: AsyncClient, code: str, user: uuid.UUID, app_gym=APP_GYM, key=SERVER_KEY):
    return await client.post(
        "/api/app-server/link",
        json={"code": code, "app_user_id": str(user), "app_gym_id": str(app_gym)},
        headers={"X-App-Server-Key": key},
    )


def token(user: uuid.UUID, key=KEY, kid="k1", **claims) -> str:
    body = {
        "sub": str(user),
        "aud": "authenticated",
        "iss": f"{SUPABASE}/auth/v1",
        "exp": utcnow() + timedelta(hours=1),
        **claims,
    }
    return jwt.encode(body, key, algorithm="ES256", headers={"kid": kid})


def app_headers(user: uuid.UUID, app_gym=APP_GYM, **kw) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(user, **kw)}", "X-App-Gym": str(app_gym)}


async def app_user(client: AsyncClient, acct: Account, member_id: str) -> uuid.UUID:
    user = uuid.uuid4()
    res = await link(client, await code_for(client, acct, member_id), user)
    assert res.status_code == 200, res.text
    return user


async def move_end(sessions, member_id: str, days_from_today: int) -> None:
    async with sessions() as db:
        await db.execute(
            update(Membership)
            .where(Membership.member_id == uuid.UUID(member_id))
            .values(
                start_date=today() + timedelta(days=days_from_today - 30),
                end_date=today() + timedelta(days=days_from_today),
            )
        )
        await db.commit()


# --- Hidden until the gym has its app -----------------------------------------------------


async def test_hidden_until_the_gym_has_its_app(client: AsyncClient, owner: Account, sessions):
    assert (await client.get("/api/gym", headers=owner.headers)).json()["app_enabled"] is False
    assert (await client.get("/api/app-access", headers=owner.headers)).status_code == 404
    await connect(sessions, owner)
    gym = (await client.get("/api/gym", headers=owner.headers)).json()
    assert gym["app_enabled"] is True and str(APP_GYM) not in str(gym)
    assert (await client.get("/api/app-access", headers=owner.headers)).status_code == 200


async def test_gym_cannot_choose_its_own_app(client: AsyncClient, owner: Account, sessions):
    await client.patch("/api/gym", json={"app_gym_id": str(APP_GYM)}, headers=owner.headers)
    async with sessions() as db:
        assert await db.scalar(select(Gym.app_gym_id)) is None


# --- Making codes -------------------------------------------------------------------------


async def test_the_four_states(client: AsyncClient, gym: Account):
    member = await paying(client, gym)
    mid = member["id"]
    r = await row(client, gym, mid)
    assert r["state"] == "none" and r["can_make_code"] and r["code"] is None

    code = await code_for(client, gym, mid)
    r = await row(client, gym, mid)
    assert r["state"] == "code" and len(code) == 8 and not set(code) & set("01IO")
    assert r["code_expires_at"] and not r["can_make_code"]

    user = uuid.uuid4()
    res = await link(client, f" {code[:4].lower()}-{code[4:]} ", user)
    assert res.status_code == 200
    body = res.json()
    assert body.pop("locks_at")
    assert body == {
        "app_gym_id": str(APP_GYM),
        "first_name": "Asha",
        "open_until": days(-5 + 29 + 7),
    }
    r = await row(client, gym, mid)
    assert r["state"] == "using" and r["joined_at"] and r["last_opened_at"]
    assert r["code"] is None  # used up, so nothing left to share

    assert (await client.delete(f"/api/app-access/{mid}", headers=gym.headers)).status_code == 204
    r = await row(client, gym, mid)
    assert r["state"] == "off" and r["turned_off_at"] and r["can_make_code"]

    counts = (await client.get("/api/app-access/counts", headers=gym.headers)).json()
    assert counts == {"all": 1, "none": 0, "code": 0, "using": 0, "off": 1}
    log = (await client.get("/api/audit", headers=gym.headers)).text
    assert "Made an app code for Asha Rao" in log and code not in log


async def test_several_codes_at_once_skip_who_cannot_have_one(client: AsyncClient, gym: Account):
    fresh = await paying(client, gym, "Fresh", phone="9000000001")
    waiting = await paying(client, gym, "Waiting", phone="9000000002")
    using = await paying(client, gym, "Using", phone="9000000003")
    trial = await make_member(client, gym, name="Trial", phone="9000000004")
    old_code = await code_for(client, gym, waiting["id"])
    await app_user(client, gym, using["id"])

    out = await make_codes(client, gym, *(m["id"] for m in (fresh, waiting, using, trial)))
    assert out["made"] == 1
    assert {(s["name"], s["reason"]) for s in out["skipped"]} == {
        ("Waiting", "has_code"),
        ("Using", "using"),
        ("Trial", "no_membership"),
    }
    # A code already sent to someone keeps working.
    assert (await row(client, gym, waiting["id"]))["code"] == old_code

    res = await client.get("/api/app-access?state=code", headers=gym.headers)
    assert [i["name"] for i in res.json()["items"]] == ["Fresh", "Waiting"]
    res = await client.get("/api/app-access/counts?q=trial", headers=gym.headers)
    assert res.json()["all"] == 1


async def test_no_code_for_cancelled_or_long_ended(client: AsyncClient, gym: Account, sessions):
    member = await paying(client, gym)
    for end, made in ((-7, 1), (-8, 0)):
        await move_end(sessions, member["id"], end)
        assert (await make_codes(client, gym, member["id"]))["made"] == made, end
        await client.delete(f"/api/app-access/{member['id']}/code", headers=gym.headers)

    await move_end(sessions, member["id"], 10)
    ms = (await client.get(f"/api/members/{member['id']}", headers=gym.headers)).json()[
        "memberships"
    ][0]
    await client.post(f"/api/memberships/{ms['id']}/cancel", headers=gym.headers)
    assert (await make_codes(client, gym, member["id"]))["skipped"][0]["reason"] == "no_membership"


# --- Codes that must not work --------------------------------------------------------------


async def test_used_code_works_only_for_who_used_it(client: AsyncClient, gym: Account):
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])
    user = uuid.uuid4()
    first = await link(client, code, user)
    # The app never got the reply and asks again.
    assert (await link(client, code, user)).json() == first.json()
    assert (await link(client, code, uuid.uuid4())).status_code == 404


async def test_expired_cancelled_and_wrong_codes(client: AsyncClient, gym: Account, sessions):
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])
    async with sessions() as db:
        await db.execute(
            update(MemberAccount).values(app_code_expires_at=utcnow() - timedelta(minutes=1))
        )
        await db.commit()
    expired = await link(client, code, uuid.uuid4())
    assert (await row(client, gym, member["id"]))["state"] == "none"

    code = await code_for(client, gym, member["id"])
    res = await client.delete(f"/api/app-access/{member['id']}/code", headers=gym.headers)
    assert res.status_code == 204
    cancelled = await link(client, code, uuid.uuid4())
    guessed = await link(client, "ABCD2345", uuid.uuid4())
    empty = await link(client, "", uuid.uuid4())
    for res in (expired, cancelled, guessed, empty):
        assert res.status_code == 404
        assert res.json() == guessed.json()  # says nothing about why


async def test_cannot_cancel_a_used_code(client: AsyncClient, gym: Account):
    member = await paying(client, gym)
    await app_user(client, gym, member["id"])
    res = await client.delete(f"/api/app-access/{member['id']}/code", headers=gym.headers)
    assert res.status_code == 409
    assert (await row(client, gym, member["id"]))["state"] == "using"


async def test_repeated_guesses_are_blocked(client: AsyncClient, gym: Account):
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])
    guesser = uuid.uuid4()
    for _ in range(10):
        assert (await link(client, "ABCD2345", guesser)).status_code == 404
    assert (await link(client, code, guesser)).status_code == 429
    assert (await link(client, code, uuid.uuid4())).status_code == 200  # others aren't held up


async def test_one_app_account_is_one_member(client: AsyncClient, gym: Account):
    a = await paying(client, gym, "Asha", phone="9000000001")
    b = await paying(client, gym, "Bela", phone="9000000002")
    user = await app_user(client, gym, a["id"])
    assert (await link(client, await code_for(client, gym, b["id"]), user)).status_code == 409


async def test_only_the_app_server_can_use_codes(client: AsyncClient, gym: Account, monkeypatch):
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])
    user = uuid.uuid4()
    assert (await link(client, code, user, key="")).status_code == 401
    assert (await link(client, code, user, key="wrong")).status_code == 401
    body = {"code": code, "app_user_id": str(user), "app_gym_id": str(APP_GYM)}
    for headers in (gym.headers, app_headers(user)):
        res = await client.post("/api/app-server/link", json=body, headers=headers)
        assert res.status_code == 401
    monkeypatch.setattr(settings, "app_server_key", None)  # not set up: nothing gets in
    assert (await link(client, code, user, key="")).status_code == 401


# --- App sign-ins -------------------------------------------------------------------------


async def test_linked_member_reads_only_their_own_data(client: AsyncClient, gym: Account):
    asha = await paying(client, gym, "Asha Rao", phone="9000000001")
    ravi = await paying(client, gym, "Ravi Kumar", phone="9000000002")
    for m, kg in ((asha, 60), (ravi, 90)):
        await client.post(
            f"/api/members/{m['id']}/checkups", json={"weight_kg": kg}, headers=gym.headers
        )
    user = await app_user(client, gym, asha["id"])
    me = (await client.get("/api/m/me", headers=app_headers(user))).json()
    assert me["member_name"] == "Asha Rao" and me["app_locked"] is False
    assert me["app_open_until"] == days(-5 + 29 + 7)
    checkups = (await client.get("/api/m/checkups", headers=app_headers(user))).json()
    assert [c["weight_kg"] for c in checkups] == [60]
    # It opens nothing on the staff side.
    assert (await client.get("/api/members", headers=app_headers(user))).status_code == 401
    # And without a code, a real app account gets nothing.
    res = await client.get("/api/m/me", headers=app_headers(uuid.uuid4()))
    assert res.status_code == 403


async def test_bad_app_tokens(client: AsyncClient, gym: Account, monkeypatch):
    member = await paying(client, gym)
    user = await app_user(client, gym, member["id"])

    async def status(**kw) -> int:
        return (await client.get("/api/m/me", headers=app_headers(user, **kw))).status_code

    assert await status() == 200
    assert await status(key=OTHER_KEY) == 401  # signed by someone else
    assert await status(kid="k2") == 401
    assert await status(exp=utcnow() - timedelta(minutes=1)) == 401
    assert await status(iss="https://evil.example.com/auth/v1") == 401
    assert await status(aud="anon") == 401
    assert await status(is_anonymous=True) == 401
    headers = {"X-App-Gym": str(APP_GYM)}
    shared = jwt.encode({"sub": str(user)}, "x" * 32, algorithm="HS256")
    for bad in (shared, "garbage", gym.token):
        res = await client.get("/api/m/me", headers={**headers, "Authorization": f"Bearer {bad}"})
        assert res.status_code == 401
    res = await client.get(
        "/api/m/me", headers={"Authorization": f"Bearer {token(user)}", "X-App-Gym": "nonsense"}
    )
    assert res.status_code == 401
    monkeypatch.setattr(settings, "app_supabase_url", None)
    assert await status() == 401


async def test_keys_unreachable(client: AsyncClient, gym: Account, monkeypatch):
    async def down(url: str):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(app_tokens, "fetch_keys", down)
    res = await client.get("/api/m/me", headers=app_headers(uuid.uuid4()))
    assert res.status_code == 503  # not 401, which would sign the member out


async def test_locks_a_week_after_expiry_and_unlocks_on_renewal(
    client: AsyncClient, gym: Account, sessions
):
    member = await paying(client, gym)
    user = await app_user(client, gym, member["id"])

    await move_end(sessions, member["id"], -7)  # last day of the grace period
    assert (await client.get("/api/m/attendance", headers=app_headers(user))).status_code == 200

    await move_end(sessions, member["id"], -8)
    for path in ("attendance", "checkups", f"checkup-photos/{uuid.uuid4()}"):
        res = await client.get(f"/api/m/{path}", headers=app_headers(user))
        assert res.status_code == 403, path
    # The locked screen can still say what happened.
    me = (await client.get("/api/m/me", headers=app_headers(user))).json()
    assert me["app_locked"] is True and me["membership"]["status"] == "expired"

    plan = await make_plan(client, gym, name="Renewal")
    res = await client.post(
        f"/api/members/{member['id']}/memberships",
        json={"plan_id": plan["id"]},
        headers=gym.headers,
    )
    assert res.status_code == 201, res.text
    assert (await client.get("/api/m/attendance", headers=app_headers(user))).status_code == 200


async def test_turning_off_and_a_new_code(client: AsyncClient, gym: Account):
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])
    user = uuid.uuid4()
    assert (await link(client, code, user)).status_code == 200
    await client.delete(f"/api/app-access/{member['id']}", headers=gym.headers)
    assert (await client.get("/api/m/me", headers=app_headers(user))).status_code == 403
    assert (await link(client, code, user)).status_code == 404  # the old code is dead too

    assert (await link(client, await code_for(client, gym, member["id"]), user)).status_code == 200
    assert (await client.get("/api/m/me", headers=app_headers(user))).status_code == 200


async def test_deleted_app_account(client: AsyncClient, gym: Account):
    member = await paying(client, gym)
    user = await app_user(client, gym, member["id"])
    for _ in range(2):
        res = await client.post(
            "/api/app-server/unlink",
            json={"app_user_id": str(user)},
            headers={"X-App-Server-Key": SERVER_KEY},
        )
        assert res.status_code == 204
    assert (await row(client, gym, member["id"]))["state"] == "none"


# --- Who can see and do what ---------------------------------------------------------------


async def test_gyms_are_kept_apart(
    client: AsyncClient, gym: Account, other_owner: Account, sessions
):
    await connect(sessions, other_owner, OTHER_APP_GYM)
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])

    # Another gym's staff can't see, make or end anything here.
    res = await client.get("/api/app-access", headers=other_owner.headers)
    assert res.json()["items"] == []
    res = await client.post(
        "/api/app-access/codes", json={"member_ids": [member["id"]]}, headers=other_owner.headers
    )
    assert res.status_code == 404
    for path in (member["id"], f"{member['id']}/code"):
        res = await client.delete(f"/api/app-access/{path}", headers=other_owner.headers)
        assert res.status_code == 404

    # A code only works in its own gym's app, and trying elsewhere doesn't use it up.
    user = uuid.uuid4()
    assert (await link(client, code, user, OTHER_APP_GYM)).status_code == 404
    assert (await link(client, code, user)).status_code == 200
    res = await client.get("/api/m/me", headers=app_headers(user, OTHER_APP_GYM))
    assert res.status_code == 403

    # The same person can be a member of both, with a code from each.
    theirs = await paying(client, other_owner, "Asha At B")
    other_code = await code_for(client, other_owner, theirs["id"])
    assert (await link(client, other_code, user, OTHER_APP_GYM)).status_code == 200
    for app_gym, name in ((APP_GYM, "Asha Rao"), (OTHER_APP_GYM, "Asha At B")):
        me = await client.get("/api/m/me", headers=app_headers(user, app_gym))
        assert me.json()["member_name"] == name


async def test_staff_scope(client: AsyncClient, gym: Account):
    coach = await make_staff(client, gym, "trainer")
    sales = await make_staff(client, gym, "sales")
    mine = await paying(client, gym, "Mine", phone="9000000001", trainer_id=coach.user_id)
    other = await paying(client, gym, "Other", phone="9000000002")
    items = (await client.get("/api/app-access", headers=coach.headers)).json()["items"]
    assert [i["name"] for i in items] == ["Mine"]
    counts = (await client.get("/api/app-access/counts", headers=coach.headers)).json()
    assert counts["all"] == 1
    out = await make_codes(client, coach, mine["id"], other["id"])
    assert out == {"made": 1, "skipped": []}
    res = await client.delete(f"/api/app-access/{other['id']}", headers=coach.headers)
    assert res.status_code == 404
    assert (await client.get("/api/app-access", headers=sales.headers)).status_code == 403


def test_production_needs_a_strong_server_key():
    base = {
        "environment": "production",
        "jwt_secret": "s" * 40,
        "cookie_secure": True,
        "database_url": "postgresql://x/y",
        "scheduler": "off",
    }
    check_production(Settings(**base, app_server_key="k" * 32))
    with pytest.raises(RuntimeError, match="APP_SERVER_KEY"):
        check_production(Settings(**base, app_server_key="short"))


# --- Telling the app what changed ---------------------------------------------------------


@pytest.fixture
def app_server(monkeypatch):
    """Stands in for the app's member-access function. `calls` is what it was sent."""

    class Server:
        calls: list[dict] = []
        status = 200
        exists = True

        def __call__(self, request: httpx.Request) -> httpx.Response:
            assert str(request.url) == f"{SUPABASE}/functions/v1/member-access"
            assert request.headers["x-app-server-key"] == SERVER_KEY
            if self.status == 0:
                raise httpx.ConnectError("down")
            if self.status == 200:
                self.calls.append(json.loads(request.content))
            return httpx.Response(self.status, json={"exists": self.exists})

    server = Server()
    server.calls = []
    real = httpx.AsyncClient

    def patched(**kw):
        kw["transport"] = httpx.MockTransport(server)
        return real(**kw)

    monkeypatch.setattr(sync.httpx, "AsyncClient", patched)
    return server


def locks(day: str) -> str:
    """Midnight in Kolkata at the end of `day`, in UTC."""
    return f"{day}T18:30:00+00:00"


async def waiting(sessions) -> int:
    async with sessions() as db:
        return await db.scalar(select(func.count()).select_from(AppAccessChange))


async def test_app_hears_about_every_change(
    client: AsyncClient, gym: Account, sessions, app_server
):
    member = await paying(client, gym)
    code = await code_for(client, gym, member["id"])
    user = uuid.uuid4()
    linked = (await link(client, code, user)).json()
    assert datetime.fromisoformat(linked["locks_at"]) == datetime.fromisoformat(
        locks(linked["open_until"])
    )
    assert app_server.calls == []  # the app asked, so it already knows

    def last() -> dict:
        call = app_server.calls[-1]
        assert call["app_user_id"] == str(user) and call["app_gym_id"] == str(APP_GYM)
        return {"linked": call["linked"], "locks_at": call["locks_at"]}

    ms = member["memberships"][0]["id"]
    end = -5 + 29 + 7
    await client.post(f"/api/memberships/{ms}/freeze", json={"days": 5}, headers=gym.headers)
    assert last() == {"linked": True, "locks_at": locks(days(end + 5))}
    await client.post(f"/api/memberships/{ms}/unfreeze", headers=gym.headers)
    assert last() == {"linked": True, "locks_at": locks(days(end))}
    await client.post(f"/api/memberships/{ms}/cancel", headers=gym.headers)
    assert last() == {"linked": True, "locks_at": None}  # locked at once
    plan = await make_plan(client, gym, name="Week", duration_value=7, duration_unit="day")
    await client.post(
        f"/api/members/{member['id']}/memberships",
        json={"plan_id": plan["id"]},
        headers=gym.headers,
    )
    assert last() == {"linked": True, "locks_at": locks(days(6 + 7))}
    await client.delete(f"/api/app-access/{member['id']}", headers=gym.headers)
    assert last() == {"linked": False, "locks_at": None}
    assert len(app_server.calls) == 5 and await waiting(sessions) == 0


async def test_deleting_a_member_locks_their_app(
    client: AsyncClient, gym: Account, sessions, app_server
):
    member = await paying(client, gym)
    await app_user(client, gym, member["id"])
    res = await client.delete(f"/api/members/{member['id']}", headers=gym.headers)
    assert res.status_code == 204
    assert [c["linked"] for c in app_server.calls] == [False]


async def test_members_without_the_app_are_not_sent(
    client: AsyncClient, gym: Account, sessions, app_server
):
    member = await paying(client, gym)
    await code_for(client, gym, member["id"])
    ms = member["memberships"][0]["id"]
    await client.post(f"/api/memberships/{ms}/cancel", headers=gym.headers)
    assert app_server.calls == [] and await waiting(sessions) == 0


@pytest.mark.parametrize("status", [0, 502])
async def test_app_unreachable_is_retried(
    client: AsyncClient, gym: Account, sessions, app_server, status
):
    member = await paying(client, gym)
    await app_user(client, gym, member["id"])
    app_server.status = status
    # Staff aren't held up by it.
    res = await client.delete(f"/api/app-access/{member['id']}", headers=gym.headers)
    assert res.status_code == 204 and app_server.calls == []
    assert await waiting(sessions) == 1
    app_server.status = 200
    assert await sync.send_changes(sessions) == 1
    assert app_server.calls[0]["linked"] is False and await waiting(sessions) == 0
    assert await sync.send_changes(sessions) == 0


async def test_late_answer_never_undoes_a_newer_change(
    client: AsyncClient, gym: Account, sessions, app_server, monkeypatch
):
    """Staff turn someone off while an older "still linked" is on its way to the app."""
    member = await paying(client, gym)
    await app_user(client, gym, member["id"])
    real = sync._send

    async def slow(http, body):
        out = await real(http, body)
        if len(app_server.calls) == 1:
            async with sessions() as db:
                account = await db.scalar(select(MemberAccount))
                service.disconnect(account)
                await db.commit()
        return out

    monkeypatch.setattr(sync, "_send", slow)
    ms = member["memberships"][0]["id"]
    await client.post(f"/api/memberships/{ms}/freeze", json={"days": 5}, headers=gym.headers)
    assert [c["linked"] for c in app_server.calls] == [True, False]


async def test_account_deleted_in_the_app_is_forgotten(
    client: AsyncClient, gym: Account, app_server
):
    member = await paying(client, gym)
    await app_user(client, gym, member["id"])
    app_server.exists = False
    ms = member["memberships"][0]["id"]
    await client.post(f"/api/memberships/{ms}/freeze", json={"days": 5}, headers=gym.headers)
    assert (await row(client, gym, member["id"]))["state"] == "none"

"""Checks sign-ins from the gym app, whose accounts live in Supabase.

Supabase signs each access token with a private key and publishes the public half, so the CRM can
check a token without holding any Supabase secret. This needs the project to use asymmetric
signing keys; tokens from the older shared secret (HS256) are refused.
"""

import logging
import time
import uuid

import httpx
import jwt
from fastapi import HTTPException, status

from app.core.config import settings

log = logging.getLogger(__name__)

ALGORITHMS = ["ES256", "RS256", "EdDSA"]
KEYS_LAST = 600  # seconds; a key Supabase withdraws stops working within this time
RETRY_AFTER = 30  # at most one fetch per this many seconds, however many bad tokens arrive

_keys: dict[str, jwt.PyJWK] = {}
_fetched_at: float | None = None
_tried_at: float | None = None


async def fetch_keys(url: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=5) as client:
        res = await client.get(url)
        res.raise_for_status()
        return res.json()["keys"]


def reset_keys() -> None:
    global _keys, _fetched_at, _tried_at
    _keys, _fetched_at, _tried_at = {}, None, None


async def _key(kid: str | None) -> jwt.PyJWK:
    global _keys, _fetched_at, _tried_at
    now = time.monotonic()
    stale = _fetched_at is None or now - _fetched_at > KEYS_LAST
    may_try = _tried_at is None or now - _tried_at > RETRY_AFTER
    if (stale or kid not in _keys) and may_try:
        _tried_at = now
        try:
            found = await fetch_keys(
                f"{settings.app_supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
            )
            _keys = {k["kid"]: jwt.PyJWK(k) for k in found if k.get("alg") in ALGORITHMS}
            _fetched_at = now
        except (httpx.HTTPError, KeyError, ValueError, jwt.PyJWTError):
            log.warning("Couldn't fetch the gym app's signing keys", exc_info=True)
    if _fetched_at is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Can't check app sign-ins right now"
        )
    if kid not in _keys:
        raise jwt.InvalidTokenError("unknown signing key")
    return _keys[kid]


async def app_user_of(token: str) -> uuid.UUID:
    """The app account a token belongs to. Raises jwt.PyJWTError or ValueError if it's no good."""
    if not settings.app_supabase_url:
        raise jwt.InvalidTokenError("the gym app isn't set up")
    header = jwt.get_unverified_header(token)
    if header.get("alg") not in ALGORITHMS:
        raise jwt.InvalidTokenError("unsupported signature")
    claims = jwt.decode(
        token,
        await _key(header.get("kid")),
        algorithms=ALGORITHMS,
        audience="authenticated",
        issuer=f"{settings.app_supabase_url.rstrip('/')}/auth/v1",
        options={"require": ["exp", "sub", "aud", "iss"]},
    )
    if claims.get("is_anonymous"):
        raise jwt.InvalidTokenError("anonymous sign-in")
    return uuid.UUID(claims["sub"])

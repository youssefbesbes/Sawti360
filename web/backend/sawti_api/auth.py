"""
Access control. /api/public/*, /api/health, /api/demo/*, the transitional /api/tts, the internal job
runner and, when not on Vercel, /api/docs are open. Every other route needs
`Authorization: Bearer <Supabase access token>`. The gate runs before routing, so an unknown protected
path is a 401 too. Routes read the user with `user_of(request)`.
"""

from __future__ import annotations

import re
from typing import Awaitable, Callable

from starlette.requests import Request

from .env import env
from .errors import unauthorized
from .supabase import AuthUser, verify_access_token

PUBLIC = [
    re.compile(r"^/api/health/?$"),
    re.compile(r"^/api/public(/|$)"),
    re.compile(r"^/api/demo(/|$)"),
    re.compile(r"^/api/tts/?$"),
    re.compile(r"^/api/internal/"),  # its own HMAC check (jobs.py)
]

TokenVerifier = Callable[[str], Awaitable[AuthUser | None]]
_verifier: TokenVerifier = verify_access_token


# The interactive API documentation is open when running locally, never on Vercel.
LOCAL_DOCS = re.compile(r"^/api/(docs(/|$)|openapi\.json$)")


def is_public_path(path: str) -> bool:
    if any(r.search(path) for r in PUBLIC):
        return True
    return bool(LOCAL_DOCS.search(path)) and not env().VERCEL


def set_verifier_for_tests(v: TokenVerifier | None) -> None:
    """Tests only: replace the verifier (e.g. "Bearer test:<uuid>" → that account)."""
    global _verifier
    _verifier = v or verify_access_token


def bearer(header: str | None) -> str | None:
    m = re.fullmatch(r"Bearer\s+(\S+)\s*", header or "", re.I)
    return m.group(1) if m else None


async def gate(request: Request) -> None:
    """Rejects protected routes without a valid token; stores the user on request.state."""
    if request.method == "OPTIONS" or is_public_path(request.url.path):
        return
    token = bearer(request.headers.get("authorization"))
    if not token:
        raise unauthorized()
    user = await _verifier(token)
    if not user:
        raise unauthorized("Session expirée ou invalide : reconnectez-vous.")
    request.state.user = user


def user_of(request: Request) -> AuthUser:
    user = getattr(request.state, "user", None)
    if user is None:
        raise unauthorized()
    return user

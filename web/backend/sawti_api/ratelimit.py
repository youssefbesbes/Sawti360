"""
Best-effort limit for public routes: 20 requests per minute per IP address and per route, kept in the
memory of the instance (ARCHITECTURE.md § 7). Not a security boundary.
"""

from __future__ import annotations

import re
import time

from starlette.requests import Request

from .errors import ApiError

WINDOW_MS = 60_000
_hits: dict[str, list[float]] = {}


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or request.headers.get("x-real-ip") or "inconnue"


def take(key: str, limit: int, now: float | None = None) -> bool:
    """True when the call is allowed."""
    now = now if now is not None else time.time() * 1000
    h = _hits.get(key)
    if h is None or now - h[0] >= WINDOW_MS:
        _hits[key] = [now, 1]
        if len(_hits) > 5000:
            for k in [k for k, v in _hits.items() if now - v[0] >= WINDOW_MS]:
                del _hits[k]
        return True
    h[1] += 1
    return h[1] <= limit


def reset_rate_limit_for_tests() -> None:
    _hits.clear()


def route_key(method: str, path: str) -> str:
    """Route key without its variable parts (tokens, ids), so one link cannot be hammered by changing it."""
    return f"{method} {re.sub(r'/[0-9a-f]{16,}|/S360-[A-Z0-9-]+|/[0-9a-f-]{36}', '/:id', path, flags=re.I)}"


def check(request: Request, limit: int = 20) -> None:
    if not take(f"{client_ip(request)} {route_key(request.method, request.url.path)}", limit):
        raise ApiError(429, "TROP_DE_REQUETES", "Trop de requêtes : réessayez dans une minute.")

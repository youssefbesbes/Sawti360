"""
Postgres through Supabase's « Session pooler » (port 5432), which behaves like a direct connection
(not the « Transaction pooler » on 6543). The browser never reads the tables: RLS is on without any
policy, only this server connects (role postgres).

asyncpg with codecs that give the routes plain Python values: jsonb ↔ dict/list, uuid ↔ str,
numeric → float, timestamptz ↔ datetime (an ISO string is accepted as a parameter too).
One connection per request (`async with connection() as conn`); inside `async with conn.transaction()`
every query uses that same connection, and a nested transaction becomes a savepoint.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator

import asyncpg

from .core.canonical import parse_iso
from .env import env
from .errors import ApiError, not_configured

Conn = asyncpg.Connection


def _json_encode(v: Any) -> str:
    from .errors import dumps

    return dumps(v)


def _ts_encode(v: Any) -> str:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, str):
        return parse_iso(v).isoformat()
    raise TypeError(f"timestamptz attendu, reçu {type(v).__name__}")


def _ts_decode(s: str) -> datetime:
    # Text format of timestamptz in UTC: « 2026-12-26 10:00:00.123+00 ».
    return parse_iso(s.replace(" ", "T", 1) + (":00" if len(s) > 3 and s[-3] in "+-" else ""))


async def _init(conn: Conn) -> None:
    for name in ("json", "jsonb"):
        await conn.set_type_codec(name, encoder=_json_encode, decoder=json.loads, schema="pg_catalog", format="text")
    await conn.set_type_codec("uuid", encoder=str, decoder=str, schema="pg_catalog", format="text")
    await conn.set_type_codec("numeric", encoder=str, decoder=float, schema="pg_catalog", format="text")
    await conn.set_type_codec("timestamptz", encoder=_ts_encode, decoder=_ts_decode, schema="pg_catalog", format="text")
    await conn.execute("set time zone 'UTC'")


_pools: dict[int, asyncpg.Pool] = {}
_override: Any = None


async def pool() -> asyncpg.Pool:
    """One pool per event loop (a serverless instance may run several loops over its life)."""
    if _override is not None:
        return _override
    loop = asyncio.get_running_loop()
    p = _pools.get(id(loop))
    if p is None:
        url = env().DATABASE_URL
        if not url:
            raise not_configured("La base de données (DATABASE_URL)")
        try:
            p = await asyncpg.create_pool(
                url,
                min_size=0,
                max_size=env().DB_POOL_MAX,
                max_inactive_connection_lifetime=20,
                statement_cache_size=0,  # harmless in session mode, safe if a transaction pooler is ever used
                command_timeout=60,
                timeout=10,
                init=_init,
            )
        except (OSError, asyncpg.PostgresError) as e:
            raise ApiError(503, "BASE_INDISPONIBLE", f"La base de données ne répond pas ({e.__class__.__name__}).") from e
        _pools[id(loop)] = p
    return p


@asynccontextmanager
async def connection() -> AsyncIterator[Conn]:
    p = await pool()
    async with p.acquire() as conn:
        yield conn


def set_pool_for_tests(p: Any) -> None:
    global _override
    _override = p


async def close_pools() -> None:
    for p in list(_pools.values()):
        await p.close()
    _pools.clear()


def rows(records: list[asyncpg.Record]) -> list[dict[str, Any]]:
    return [dict(r) for r in records]


async def fetch(conn: Conn, query: str, *args: Any) -> list[dict[str, Any]]:
    return rows(await conn.fetch(query, *args))


async def fetchrow(conn: Conn, query: str, *args: Any) -> dict[str, Any] | None:
    r = await conn.fetchrow(query, *args)
    return dict(r) if r is not None else None

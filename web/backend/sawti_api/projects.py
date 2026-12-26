"""
Projects in the base: reading (composed with consents and dossiers), ownership checks, and updates
under a row lock (two tabs editing the same project never lose each other's change).
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from .compose import project_out, strip_authorizations
from .db import Conn, fetch, fetchrow
from .errors import forbidden, not_found
from .supabase import AuthUser

# Columns a route may write (all JSON ones are jsonb).
COLUMNS = {
    "title": False,
    "subtitle": False,
    "format": False,
    "use_case": False,
    "video": True,
    "pipeline": True,
    "segments": True,
    "speakers": True,
    "characters": True,
    "speaker_voices": True,
    "proposals": True,
    "reviews": True,
    "gens": True,
    "generation": True,
    "audio_hash": False,
}


async def update_project(conn: Conn, project_id: str, patch: dict[str, Any]) -> None:
    """Writes the given columns; a value of None means « leave as is » (like undefined in the TS API)."""
    sets: list[str] = []
    args: list[Any] = []
    for k, v in patch.items():
        if v is None or k not in COLUMNS:
            continue
        if k == "characters":
            v = strip_authorizations(v)
        args.append(v)
        sets.append(f"{k} = ${len(args)}" + ("::jsonb" if COLUMNS[k] else ""))
    if not sets:
        return
    args.append(project_id)
    await conn.execute(f"update public.projects set {', '.join(sets)} where id = ${len(args)}", *args)


async def compose_rows(conn: Conn, rs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rs:
        return []
    ids = [r["id"] for r in rs]
    consents = await fetch(conn, "select * from public.consents where project_id = any($1::text[])", ids)
    dossiers = await fetch(conn, "select * from public.dossiers where project_id = any($1::text[])", ids)
    return [project_out(r, consents, dossiers) for r in rs]


async def read_project(conn: Conn, project_id: str) -> dict[str, Any]:
    row = await fetchrow(conn, "select * from public.projects where id = $1", project_id)
    if not row:
        raise not_found("Projet introuvable.")
    return (await compose_rows(conn, [row]))[0]


async def projects_of(conn: Conn, account_id: str) -> list[dict[str, Any]]:
    rs = await fetch(conn, "select * from public.projects where account_id = $1::uuid order by updated_at desc", account_id)
    return await compose_rows(conn, rs)


async def owned_project(conn: Conn, user: AuthUser, project_id: str, lock: bool = False) -> dict[str, Any]:
    """The project row, if it belongs to the connected account (404 unknown, 403 someone else's)."""
    row = await fetchrow(conn, "select * from public.projects where id = $1" + (" for update" if lock else ""), project_id)
    if not row:
        raise not_found("Projet introuvable.")
    if row["account_id"] != user.id:
        raise forbidden()
    return row


async def mutate_project(conn: Conn, user: AuthUser, project_id: str, fn: Callable[[Conn, dict[str, Any]], Awaitable[None]]) -> dict[str, Any]:
    """Runs `fn(conn, row)` in a transaction with the project row locked, then returns the composed project."""
    async with conn.transaction():
        row = await owned_project(conn, user, project_id, lock=True)
        await fn(conn, row)
        return await read_project(conn, project_id)

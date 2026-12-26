"""
Jetons (1 jeton = 1 caractère synthétisé): an append-only ledger per account (token_ledger).
A synthesis debits the creator and credits 70 % to the voice owner (core/credits.py split).
"""

from __future__ import annotations

from .db import Conn


async def balance_of(conn: Conn, account_id: str) -> int:
    v = await conn.fetchval("select coalesce(sum(delta), 0)::int from public.token_ledger where account_id = $1::uuid", account_id)
    return int(v or 0)


async def add_entry(conn: Conn, account_id: str, delta: int, reason: str, ref: str | None = None) -> None:
    await conn.execute(
        "insert into public.token_ledger (account_id, delta, reason, ref) values ($1::uuid, $2, $3, $4)",
        account_id, int(delta), reason, ref,
    )


async def lock_ledger(conn: Conn, account_id: str) -> None:
    """Locks the account's ledger for the transaction (two syntheses cannot both spend the last jetons)."""
    await conn.execute("select pg_advisory_xact_lock(hashtext($1)::bigint)", f"ledger:{account_id}")

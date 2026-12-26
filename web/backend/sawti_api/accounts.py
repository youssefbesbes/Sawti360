"""
Accounts (public.accounts, created by the on_auth_user_created trigger with 100 000 jetons).
ensure_account() repairs a missing row (user created before the schema was applied).
"""

from __future__ import annotations

from typing import Any

from .core.credits import PLANS, monthly
from .db import Conn, fetchrow
from .env import env
from .errors import not_found
from .supabase import AuthUser


def initials_of(name: str) -> str:
    words = name.strip().split()
    return ((words[0][0] if words else "") + (words[1][0] if len(words) > 1 else "")).upper() or "U"


def demo_key_of(email: str) -> str | None:
    return next((k for k, e in env().demo_emails.items() if e == email.lower()), None)


def _to_account(r: dict[str, Any]) -> dict[str, Any]:
    demo_key = demo_key_of(r["email"])
    return {
        "id": r["id"],
        "name": r["name"],
        "email": r["email"],
        "org": r["org"],
        "initials": r["initials"] or initials_of(r["name"]),
        "plan": r["plan"] if r["plan"] in PLANS else "createur",
        "isDemo": bool(r["is_demo"]) or demo_key is not None,
        "demoKey": demo_key,
        "balance": int(r["balance"] or 0),
    }


async def ensure_account(conn: Conn, user: AuthUser) -> None:
    name = user.email.split("@")[0] or "Compte"
    async with conn.transaction():
        inserted = await fetchrow(
            conn,
            """insert into public.accounts (id, name, email, initials)
               select $1::uuid, $2, $3, $4 where exists (select 1 from auth.users where id = $1::uuid)
               on conflict (id) do nothing returning id""",
            user.id, name, user.email, initials_of(name),
        )
        if inserted:
            await conn.execute(
                "insert into public.token_ledger (account_id, delta, reason, ref) values ($1, $2, 'allocation_plan', 'createur')",
                user.id, monthly("createur"),
            )


async def load_account(conn: Conn, account_id: str) -> dict[str, Any] | None:
    row = await fetchrow(
        conn,
        """select a.id, a.name, a.email, a.org, a.initials, a.plan, a.is_demo,
                  (select coalesce(sum(delta), 0)::int from public.token_ledger l where l.account_id = a.id) as balance
           from public.accounts a where a.id = $1::uuid""",
        account_id,
    )
    return _to_account(row) if row else None


async def require_account(conn: Conn, user: AuthUser) -> dict[str, Any]:
    """The connected account, repaired if its row is missing."""
    acc = await load_account(conn, user.id)
    if not acc:
        await ensure_account(conn, user)
        acc = await load_account(conn, user.id)
    if not acc:
        raise not_found("Compte introuvable : reconnectez-vous.")
    return acc

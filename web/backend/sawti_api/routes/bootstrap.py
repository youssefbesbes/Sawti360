"""GET /api/bootstrap: everything the store needs for the connected account (API.md § 2, Bootstrap)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..accounts import require_account
from ..audit_log import journal_head
from ..auth import user_of
from ..compose import license_out, notice_out, owned_voice_out, profile_out, request_out, usage_out
from ..db import Conn, connection, fetch
from ..errors import JSON
from ..projects import projects_of
from ..supabase import AuthUser

router = APIRouter()


async def load_bootstrap(conn: Conn, user: AuthUser) -> dict[str, Any]:
    account = await require_account(conn, user)
    projects = await projects_of(conn, user.id)
    license_rows = await fetch(conn, "select license_id, voice_id, data, status, revoked_at from public.voice_licenses order by license_id")
    profile_rows = await fetch(conn, "select * from public.voice_profiles order by created_at, voice_id")
    request_rows = await fetch(
        conn,
        "select * from public.license_requests where creator_account_id = $1::uuid or owner_account_id = $1::uuid order by sent_at, id",
        user.id,
    )
    notice_rows = await fetch(conn, "select * from public.notifications where account_id = $1::uuid order by at desc limit 50", user.id)
    passport_rows = await fetch(
        conn,
        """select distinct on (p.project_id) p.project_id, p.data
           from public.passports p join public.projects pr on pr.id = p.project_id
           where pr.account_id = $1::uuid order by p.project_id, p.created_at desc""",
        user.id,
    )
    head = await journal_head(conn)
    licenses = [license_out(l) for l in license_rows]
    mine = next((p for p in profile_rows if p["account_id"] == user.id), None)
    usage_rows = await fetch(
        conn,
        "select * from public.usage_rows where creator_account_id = $1::uuid or voice_id = $2 order by at desc limit 500",
        user.id,
        mine["voice_id"] if mine else "",
    )
    return {
        "account": {k: account[k] for k in ("id", "name", "email", "org", "initials", "plan", "isDemo", "demoKey")},
        "balance": account["balance"],
        "projects": {p["id"]: p for p in projects},
        "order": [p["id"] for p in projects],
        "requests": [request_out(r) for r in request_rows],
        "notifications": [notice_out(n) for n in notice_rows],
        "usage": [usage_out(u) for u in usage_rows],
        "licenses": licenses,
        "ownedVoices": {user.id: owned_voice_out(mine, licenses)} if mine else {},
        "profiles": [profile_out(p, licenses) for p in profile_rows if p.get("published")],
        "passports": {r["project_id"]: r["data"] for r in passport_rows},
        "journalHead": head,
    }


@router.get("/bootstrap")
async def bootstrap(request: Request) -> JSON:
    async with connection() as conn:
        return JSON(await load_bootstrap(conn, user_of(request)))

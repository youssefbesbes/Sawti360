"""
Passeport 360° signed by the server (A8, ARCHITECTURE.md § 4.10).
 POST /api/projects/:id/passport → Passport360, signed, kept in `passports`, journal PASSEPORT_EXPORTE.
 GET  /api/public/passports/:id  → { passport, journal }: the chain up to the head the passport cites.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request

from ..accounts import require_account
from ..audit_log import append_audit, read_journal
from ..auth import user_of
from ..compose import license_out, usage_out
from ..core.canonical import utc_now
from ..core.passport_build import draft_passport
from ..db import Conn, connection, fetch, fetchrow
from ..errors import JSON, not_found
from ..projects import owned_project, read_project
from ..sign import sign_passport_server
from ..synthesis import project_requests

router = APIRouter()


async def issue_passport(conn: Conn, me: dict[str, Any], project_id: str, when: datetime | None = None) -> dict[str, Any]:
    """Builds the project's passport from the database, signs it, keeps it and writes it to the journal."""
    project = await read_project(conn, project_id)
    licenses = [license_out(l) for l in await fetch(conn, "select license_id, voice_id, data, status, revoked_at from public.voice_licenses order by license_id")]
    usage = [usage_out(u) for u in await fetch(conn, "select * from public.usage_rows where project_id = $1 order by at desc", project_id)]
    requests = await project_requests(conn, project_id)
    journal = await read_journal(conn)
    signed = sign_passport_server(
        draft_passport({"validator": me["name"], "usage": usage, "licenses": licenses, "journal": journal, "requests": requests}, project, when or utc_now())
    )
    async with conn.transaction():
        await conn.execute(
            """insert into public.passports (id, project_id, account_id, data) values ($1, $2, $3::uuid, $4::jsonb)
               on conflict (id) do update set project_id = excluded.project_id, account_id = excluded.account_id, data = excluded.data, created_at = now()""",
            signed["identifiant"], project["id"], me["id"], signed,
        )
        await append_audit(conn, me["name"], "PASSEPORT_EXPORTE", {"projet": project["id"], "signature": (signed.get("signature") or {}).get("valeur")},
                           "SIGNE", project_id=project["id"], account_id=me["id"])
    return signed


ID = re.compile(r"S360-[A-Z0-9]{4}-[A-Z0-9]{4}")
NOT_FOUND = "Passeport introuvable : vérifiez l’identifiant (S360-XXXX-XXXX)."


@router.post("/projects/{project_id}/passport")
async def make_passport(project_id: str, request: Request) -> JSON:
    user = user_of(request)
    async with connection() as conn:
        row = await owned_project(conn, user, project_id)
        return JSON(await issue_passport(conn, await require_account(conn, user), row["id"]))


@router.get("/public/passports/{pid}")
async def public_passport(pid: str) -> JSON:
    pid = pid.strip().upper()
    if not ID.fullmatch(pid):
        raise not_found(NOT_FOUND)
    async with connection() as conn:
        row = await fetchrow(conn, "select data from public.passports where id = $1", pid)
        if not row:
            raise not_found(NOT_FOUND)
        upto = row["data"]["responsabilite"]["nombre_entrees"] - 1
        journal = await read_journal(conn, upto_index=upto) if upto >= 0 else []
    return JSON({"passport": row["data"], "journal": journal})

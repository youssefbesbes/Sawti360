"""
Voice library and project licences (spec § 5, Écrans 07–08): a request expires after 72 h, the owner
answers once (connected, or through the e-mailed link without an account), the price is the one the owner
set. Each step writes its journal entry and notifies the right account.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request
from pydantic import Field

from ..accounts import require_account
from ..audit_log import append_audit
from ..auth import user_of
from ..compose import license_out, num, profile_out, request_out
from ..core.canonical import iso_ms, sha256_hex, utc_now
from ..core.workflow import EXPIRY_HOURS, EXPIRY_MS
from ..db import Conn, connection, fetch, fetchrow
from ..env import env
from ..errors import JSON, ApiError, Model, conflict, forbidden, not_found, read_body
from ..mail import decision_mail, licence_request_mail, send_mail
from ..notify import notify
from ..projects import mutate_project, update_project

router = APIRouter()


def price(n: float) -> str:
    return f"{num(n)} DT" if n > 0 else "gratuit"


def new_token() -> str:
    return secrets.token_hex(32)


def new_request_id() -> str:
    return f"r_{secrets.token_hex(5)[:8]}"


async def profiles_with_licences(conn: Conn) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    profiles = await fetch(conn, "select * from public.voice_profiles order by created_at, voice_id")
    licences = [license_out(l) for l in await fetch(conn, "select license_id, voice_id, data, status, revoked_at from public.voice_licenses")]
    return profiles, licences


async def profile_of(conn: Conn, voice_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    profiles, licences = await profiles_with_licences(conn)
    row = next((p for p in profiles if p["voice_id"] == voice_id), None)
    return (row, profile_out(row, licences)) if row else None


async def account_email(conn: Conn, account_id: str | None) -> str | None:
    if not account_id:
        return None
    a = await fetchrow(conn, "select email from public.accounts where id = $1::uuid", account_id)
    return a["email"] if a else None


async def settle_expiry(conn: Conn, row: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Effective status: a request still « envoyée » after 72 h is expired, recorded the first time it is seen."""
    now = now or utc_now()
    if row["status"] != "envoyee" or now <= row["expires_at"]:
        return row
    updated = await fetchrow(conn, "update public.license_requests set status = 'expiree' where id = $1 and status = 'envoyee' returning *", row["id"])
    return updated or {**row, "status": "expiree"}


async def decide(conn: Conn, row: dict[str, Any], accept: bool) -> dict[str, Any]:
    """The owner's answer, connected or through the link: once only, refused after 72 h."""
    async with conn.transaction():
        locked = await fetchrow(conn, "select * from public.license_requests where id = $1 for update", row["id"])
        current = await settle_expiry(conn, locked or row)
        if current["status"] == "expiree":
            raise ApiError(410, "EXPIRE", f"Demande expirée : sans réponse sous {EXPIRY_HOURS} heures, elle ne peut plus être acceptée.")
        if current["status"] != "envoyee":
            raise conflict("DEJA_DECIDE", "Cette demande a déjà reçu une réponse.")
        reference = f"LP-2026-{secrets.randbelow(9000) + 1000}" if accept else None
        updated = await fetchrow(
            conn,
            "update public.license_requests set status = $2, decided_at = now(), reference = $3 where id = $1 returning *",
            row["id"], "acceptee" if accept else "refusee", reference,
        )
        prof = await profile_of(conn, row["voice_id"])
        who = prof[1]["publicName"] if prof else row["voice_id"]
        await append_audit(conn, who, "LICENCE_ACCEPTEE" if accept else "LICENCE_REFUSEE", {"demande": row["id"], "projet": row["project_id"]},
                           "ACCEPTEE" if accept else "REFUSEE", project_id=row["project_id"], account_id=row["owner_account_id"])
        amount = num(row["price"])
        body = (
            f"{row['project_title']} · {row['character_name']}. " + (f"Paiement de {amount} DT à confirmer." if amount > 0 else "Licence gratuite.")
            if accept
            else f"{row['project_title']} · choisissez une autre voix ou une voix générée par IA."
        )
        await notify(conn, row["creator_account_id"], "creator", "ok" if accept else "red",
                     f"{who} a accepté votre demande" if accept else f"{who} a refusé votre demande", body, f"/projet/{row['project_id']}/voix")
        return updated  # type: ignore[return-value]


async def mail_decision(conn: Conn, row: dict[str, Any], accepted: bool) -> bool:
    to = await account_email(conn, row["creator_account_id"])
    if not to:
        return False
    prof = await profile_of(conn, row["voice_id"])
    amount = num(row["price"])
    detail = (
        f"{row['character_name']} · " + (f"paiement de {amount} DT à confirmer" if amount > 0 else "licence gratuite")
        if accepted
        else f"{row['character_name']} · choisissez une autre voix"
    )
    return await send_mail(decision_mail(to, who=prof[1]["publicName"] if prof else row["voice_id"], accepted=accepted, project=row["project_title"],
                                         detail=detail, url=f"{env().app_url}/projet/{row['project_id']}/voix"))


async def request_by_token(conn: Conn, token: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise not_found("Lien de licence inconnu.")
    row = await fetchrow(conn, "select * from public.license_requests where token_hash = $1", sha256_hex(token))
    if not row:
        raise not_found("Lien de licence inconnu.")
    return row


class RequestBody(Model):
    projectId: str = Field(min_length=1, max_length=80)
    characterKey: str = Field(min_length=1, max_length=80)
    voiceId: str = Field(min_length=1, max_length=80)
    message: str = Field(default="", max_length=500)


class Decision(Model):
    accept: bool


@router.get("/voices")
async def voices() -> JSON:
    async with connection() as conn:
        profiles, lic = await profiles_with_licences(conn)
    return JSON([profile_out(p, lic) for p in profiles if p["published"]])


@router.post("/license-requests")
async def create_request(request: Request) -> JSON:
    body = await read_body(request, RequestBody)
    user = user_of(request)
    token = new_token()
    rid = new_request_id()
    now = utc_now()
    created: dict[str, Any] = {}
    async with connection() as conn:
        me = await require_account(conn, user)
        prof = await profile_of(conn, body.voiceId)
        if not prof:
            raise not_found("Voix inconnue de la bibliothèque.")
        prow, profile = prof
        if profile.get("availability") != "disponible":
            raise conflict("CONFLIT", f"{profile['publicName']} n’est pas disponible : licence révoquée ou profil retiré.")

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            chars = row.get("characters") or {}
            ch = chars.get(body.characterKey)
            if not ch:
                raise not_found("Personnage introuvable dans ce projet.")
            try:
                amount = float(profile.get("price") or 0)
            except (TypeError, ValueError):
                amount = 0.0
            r = await fetchrow(
                conn,
                """insert into public.license_requests (id, token_hash, project_id, project_title, character_key, character_name, voice_id,
                     creator_account_id, creator_name, owner_account_id, message, price, sent_at, expires_at, status, payment)
                   values ($1, $2, $3, $4, $5, $6, $7, $8::uuid, $9, $10::uuid, $11, $12, $13, $14, 'envoyee', $15) returning *""",
                rid, sha256_hex(token), row["id"], row["title"], ch["key"], ch["name"], body.voiceId, user.id, me["name"], prow.get("account_id"),
                body.message.strip(), amount, now, now + timedelta(milliseconds=EXPIRY_MS), "en_attente" if amount > 0 else "non_requis",
            )
            created.update(r or {})
            await update_project(conn, row["id"], {
                "speaker_voices": {**(row.get("speaker_voices") or {}), ch["key"]: body.voiceId},
                "characters": {**chars, ch["key"]: {**ch, "useOriginal": False}},
            })
            await append_audit(conn, me["name"], "LICENCE_DEMANDEE", {"projet": row["id"], "personnage": ch["key"], "voix": body.voiceId}, "ENVOYEE",
                               project_id=row["id"], account_id=user.id)
            await notify(conn, prow.get("account_id"), "owner", "plain", "Nouvelle demande de licence",
                         f"{me['name']} · {row['title']} · expire dans {EXPIRY_HOURS} h.", "/proprietaire/demandes")

        project = await mutate_project(conn, user, body.projectId, change)
        url = f"{env().app_url}/licence/{token}"
        owner_email = await account_email(conn, prow.get("account_id"))
    mail = (
        await send_mail(licence_request_mail(owner_email, creator=me["name"], project=created["project_title"], character=created["character_name"],
                                             price=price(float(created["price"] or 0)), url=url, hours=EXPIRY_HOURS))
        if owner_email
        else False
    )
    out: dict[str, Any] = {"request": request_out(created), "project": project, "mail": mail}
    if not prow.get("account_id"):
        out["licenceUrl"] = url  # only for a fictional profile without account (demonstration)
    return JSON(out, 201)


@router.post("/license-requests/{rid}/decision")
async def owner_decision(rid: str, request: Request) -> JSON:
    body = await read_body(request, Decision)
    async with connection() as conn:
        row = await fetchrow(conn, "select * from public.license_requests where id = $1", rid)
        if not row:
            raise not_found("Demande introuvable.")
        if row["owner_account_id"] != user_of(request).id:
            raise forbidden("Cette demande ne concerne pas votre voix.")
        updated = await decide(conn, row, body.accept)
        await mail_decision(conn, updated, body.accept)
    return JSON(request_out(updated))


@router.post("/license-requests/{rid}/expire")
async def expire(rid: str, request: Request) -> JSON:
    async with connection() as conn:
        row = await fetchrow(conn, "select * from public.license_requests where id = $1", rid)
        if not row:
            raise not_found("Demande introuvable.")
        if row["creator_account_id"] != user_of(request).id:
            raise forbidden("Cette demande n’a pas été envoyée par votre compte.")
        if row["status"] != "envoyee":
            raise conflict("DEJA_DECIDE", "Cette demande a déjà reçu une réponse.")
        past = utc_now() - timedelta(seconds=60)
        updated = await fetchrow(
            conn,
            "update public.license_requests set sent_at = $2, expires_at = $3, status = 'expiree' where id = $1 returning *",
            row["id"], past - timedelta(milliseconds=EXPIRY_MS), past,
        )
        prof = await profile_of(conn, row["voice_id"])
        await notify(conn, row["creator_account_id"], "creator", "warn", f"Demande expirée après {EXPIRY_HOURS} h",
                     f"{row['project_title']} · {prof[1]['publicName'] if prof else row['voice_id']}. Choisissez une autre voix ou une voix IA.",
                     f"/projet/{row['project_id']}/voix")
    return JSON(request_out(updated or row))


@router.get("/public/licences/{token}")
async def public_licence(token: str) -> JSON:
    async with connection() as conn:
        row = await settle_expiry(conn, await request_by_token(conn, token))
        prof = await profile_of(conn, row["voice_id"])
        project = await fetchrow(conn, "select format from public.projects where id = $1", row["project_id"])
    return JSON({"request": request_out(row), "ownerName": prof[1]["publicName"] if prof else row["voice_id"], "projectFormat": project["format"] if project else None})


@router.post("/public/licences/{token}/decision")
async def public_decision(token: str, request: Request) -> JSON:
    body = await read_body(request, Decision)
    async with connection() as conn:
        row = await request_by_token(conn, token)
        updated = await decide(conn, row, body.accept)
        await mail_decision(conn, updated, body.accept)
    return JSON(request_out(updated))


_ = iso_ms

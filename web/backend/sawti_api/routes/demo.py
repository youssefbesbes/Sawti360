"""
POST /api/demo/session (public) { account: "nour" | "lina" } → { token_hash, email }.
Opens one of the demo accounts listed in DEMO_EMAILS, without any password in the browser: the browser
finishes with supabase.auth.verifyOtp({ token_hash, type: "email" }).

Auth fix: the demo user is created in Supabase Auth when it does not exist yet (the seed was never run on
the project), and a wrong secret key is reported as such instead of « le service n’a pas répondu ».
"""

from __future__ import annotations

import logging
import re

import httpx
from fastapi import APIRouter, Request
from pydantic import field_validator

from .. import ratelimit
from ..core.registry import demo_account
from ..env import env
from ..errors import JSON, ApiError, Model, not_found, read_body
from ..supabase import SupabaseError, admin_create_user, admin_find_user, admin_magic_link

log = logging.getLogger("sawti.demo")
router = APIRouter()


class Body(Model):
    account: str

    @field_validator("account")
    @classmethod
    def _key(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", v):
            raise ValueError("Compte de démonstration invalide.")
        return v


def _auth_error(e: SupabaseError) -> ApiError:
    if e.status in (401, 403):
        return ApiError(
            503,
            "NON_CONFIGURE",
            "Supabase a refusé la clé du serveur : vérifiez SUPABASE_SECRET_KEY (clé secrète sb_secret_… ou service_role) et SUPABASE_URL sur ce déploiement.",
        )
    return ApiError(502, "AUTH_INDISPONIBLE", f"Le service de connexion a refusé la demande ({e.message}). Réessayez.")


def _not_found(e: SupabaseError) -> bool:
    return e.status == 404 or "not_found" in e.code or "not found" in e.message.lower()


@router.post("/demo/session")
async def demo_session(request: Request) -> JSON:
    ratelimit.check(request, 20)
    body = await read_body(request, Body)
    email = env().demo_emails.get(body.account)
    if not email:
        raise not_found("Ce compte de démonstration n’est pas configuré (DEMO_EMAILS).")
    try:
        try:
            token_hash = await admin_magic_link(email)
        except SupabaseError as e:
            if not _not_found(e):
                raise
            # First use on this Supabase project: create the confirmed demo user, then retry.
            if not await admin_find_user(email):
                a = demo_account(body.account) or {}
                await admin_create_user(
                    email,
                    password=env().DEMO_PASSWORD,
                    metadata={"name": a.get("name") or body.account, "org": a.get("org") or "", "demo": True},
                )
            token_hash = await admin_magic_link(email)
    except SupabaseError as e:
        log.error("[demo] generate_link %s %s %s", e.status, e.code, e.message)
        raise _auth_error(e) from e
    except httpx.HTTPError as e:
        log.error("[demo] Supabase injoignable : %s", e)
        raise ApiError(502, "AUTH_INDISPONIBLE", "Le service de connexion n’a pas répondu. Réessayez.") from e
    return JSON({"token_hash": token_hash, "email": email})

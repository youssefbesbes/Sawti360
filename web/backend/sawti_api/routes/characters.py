"""
Characters (Écran 05) and voice assignment (Écran 09). The AI proposes, the creator decides:
nothing here is automatic, and each decision is written to the journal.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Request
from pydantic import Field

from ..accounts import require_account
from ..audit_log import append_audit
from ..auth import user_of
from ..core.catalog import voice_by_id
from ..db import Conn, connection, fetchrow
from ..errors import JSON, ApiError, Model, StrictModel, bad_request, not_found, read_body
from ..projects import mutate_project, update_project
from ._common import Trimmed

router = APIRouter()
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_CHARACTERS = 12


def _letter(i: int) -> str:
    return LETTERS[i] if i < len(LETTERS) else str(i + 1)


class CharacterBody(StrictModel):
    name: Optional[Trimmed] = Field(default=None, min_length=1, max_length=80)
    description: Optional[Trimmed] = Field(default=None, max_length=500)
    confirmed: Optional[bool] = None
    useOriginal: Optional[bool] = None
    lifeStatus: Optional[Literal["a_renseigner", "vivant", "decede"]] = None


class VoiceBody(Model):
    voiceId: Trimmed = Field(min_length=1, max_length=80)


class MergeBody(StrictModel):
    into: Trimmed = Field(min_length=1, max_length=64)


@router.post("/projects/{project_id}/characters")
async def add_character(project_id: str, request: Request) -> JSON:
    """The analysis heard one voice where there are two: the creator adds a speaker, then gives it its lines."""
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            chars = row.get("characters") or {}
            speakers = row.get("speakers") or {}
            count = len(chars)
            if count >= MAX_CHARACTERS:
                raise bad_request(f"{MAX_CHARACTERS} intervenants au plus par projet.")
            taken = set(chars) | set(speakers)
            n = 1
            while f"p{n}" in taken:
                n += 1
            key = f"p{n}"
            names = {c["name"] for c in chars.values()}
            i = count
            while f"Intervenant {_letter(i)}" in names:
                i += 1
            name = f"Intervenant {_letter(i)}"
            ch = {
                "key": key, "proposedName": name, "proposedDescription": "Ajouté par le créateur : une voix que l’analyse n’avait pas séparée.",
                "name": name, "description": "", "confirmed": False, "useOriginal": False, "lifeStatus": "a_renseigner",
            }
            await update_project(conn, row["id"], {"characters": {**chars, key: ch}, "speakers": {**speakers, key: {"name": name, "gender": "inconnu"}}})
            await append_audit(conn, me["name"], "PERSONNAGE_AJOUTE", {"projet": row["id"], "personnage": key, "nom": name}, "HUMAIN",
                               project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change), 201)


@router.post("/projects/{project_id}/characters/{key}/merge")
async def merge_character(project_id: str, key: str, request: Request) -> JSON:
    """The analysis split one person into two: every line of `key` goes to `into`, and `key` disappears."""
    body = await read_body(request, MergeBody)
    into = body.into
    if into == key:
        raise bad_request("Choisissez un autre personnage.")
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            chars = row.get("characters") or {}
            if key not in chars or into not in chars:
                raise not_found("Personnage introuvable.")
            busy = await conn.fetchval(
                """select (select count(*) from public.consents where project_id = $1 and character_key = $2)
                        + (select count(*) from public.dossiers where project_id = $1 and character_key = $2)
                        + (select count(*) from public.license_requests where project_id = $1 and character_key = $2)""",
                row["id"], key,
            )
            if int(busy or 0) > 0:
                raise ApiError(409, "PERSONNAGE_ENGAGE", "Ce personnage a déjà une demande d’autorisation, un dossier ou une licence : il ne peut plus être fusionné.")
            segments = row.get("segments") or []
            moved = {s["id"] for s in segments if s["speaker"] == key}
            await update_project(conn, row["id"], {
                "segments": [{**s, "speaker": into} if s["speaker"] == key else s for s in segments],
                "characters": {k: v for k, v in chars.items() if k != key},
                "speakers": {k: v for k, v in (row.get("speakers") or {}).items() if k != key},
                "speaker_voices": {k: v for k, v in (row.get("speaker_voices") or {}).items() if k != key},
                "gens": {k: v for k, v in (row.get("gens") or {}).items() if k not in moved},
            })
            await append_audit(conn, me["name"], "PERSONNAGES_FUSIONNES", {"projet": row["id"], "personnage": key, "dans": into, "repliques": len(moved)},
                               "HUMAIN", project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change))


@router.patch("/projects/{project_id}/characters/{key}")
async def patch_character(project_id: str, key: str, request: Request) -> JSON:
    body = await read_body(request, CharacterBody)
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            chars = row.get("characters") or {}
            ch = chars.get(key)
            if not ch:
                raise not_found("Personnage introuvable.")
            nxt = dict(ch)
            for f in ("name", "description", "useOriginal", "lifeStatus"):
                v = getattr(body, f)
                if v is not None:
                    nxt[f] = v
            confirming = body.confirmed is True
            if body.confirmed is not None:
                nxt["confirmed"] = body.confirmed
            speakers = None
            if confirming:
                cur = (row.get("speakers") or {}).get(key) or {"gender": "inconnu"}
                speakers = {**(row.get("speakers") or {}), key: {**cur, "name": nxt["name"]}}
            await update_project(conn, row["id"], {"characters": {**chars, key: nxt}, "speakers": speakers})
            if confirming:
                await append_audit(conn, me["name"], "PERSONNAGE_CONFIRME", {"projet": row["id"], "personnage": key, "nom": nxt["name"]}, "HUMAIN",
                                   project_id=row["id"], account_id=user.id)
            if body.lifeStatus is not None:
                await append_audit(conn, me["name"], "STATUT_DE_VIE_RENSEIGNE", {"projet": row["id"], "personnage": key, "statut": body.lifeStatus},
                                   body.lifeStatus.upper(), project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change))


@router.post("/projects/{project_id}/characters/{key}/voice")
async def assign_voice(project_id: str, key: str, request: Request) -> JSON:
    body = await read_body(request, VoiceBody)
    voice_id = body.voiceId
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)
        catalogue = voice_by_id(voice_id)
        if not catalogue and not await fetchrow(conn, "select voice_id from public.voice_profiles where voice_id = $1", voice_id):
            raise bad_request("Voix inconnue de la bibliothèque.")

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            chars = row.get("characters") or {}
            ch = chars.get(key)
            if not ch:
                raise not_found("Personnage introuvable.")
            await update_project(conn, row["id"], {
                "speaker_voices": {**(row.get("speaker_voices") or {}), key: voice_id},
                "characters": {**chars, key: {**ch, "useOriginal": False}},
            })
            await append_audit(conn, me["name"], "VOIX_ATTRIBUEE", {"projet": row["id"], "personnage": key, "voix": voice_id},
                               "IA" if (catalogue or {}).get("kind") == "base" else "LICENCE", project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change))

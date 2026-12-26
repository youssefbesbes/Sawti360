"""
POST /api/uploads → UploadTicket (signed upload URL) after checking type, size and ownership.
POST /api/public/uploads → the same for a person invited by a consent link (sample only).
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Request
from pydantic import Field

from ..auth import user_of
from ..core.canonical import sha256_hex
from ..db import connection, fetchrow
from ..errors import JSON, Model, bad_request, conflict, not_found, read_body
from ..projects import owned_project
from ..storage import RULES, files, plan_upload

router = APIRouter()


class UploadBody(Model):
    kind: Literal["audio", "frame", "original", "dossier", "sample"]
    bucket: Optional[Literal["media", "dossiers", "samples"]] = None
    projectId: Optional[str] = Field(default=None, max_length=80)
    characterKey: Optional[str] = Field(default=None, max_length=80)
    contentType: str = Field(min_length=1, max_length=120)
    size: int = Field(ge=0)
    name: Optional[str] = Field(default=None, max_length=300)
    t: Optional[int] = Field(default=None, ge=0)
    sha256: Optional[str] = Field(default=None, max_length=64)


class PublicBody(Model):
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    contentType: str = Field(min_length=1, max_length=120)
    size: int = Field(ge=0)


@router.post("/uploads")
async def upload(request: Request) -> JSON:
    body = await read_body(request, UploadBody)
    rule = RULES[body.kind]
    if body.bucket and body.bucket != rule.bucket:
        raise bad_request(f"Un fichier « {body.kind} » va dans le bucket « {rule.bucket} ».")
    user = user_of(request)
    plan = plan_upload(kind=body.kind, account_id=user.id, content_type=body.contentType, size=body.size, project_id=body.projectId,
                       character_key=body.characterKey, t=body.t, sha256=body.sha256)
    if body.kind != "sample":
        async with connection() as conn:
            project = await owned_project(conn, user, body.projectId or "")
        if body.kind == "dossier" and (body.characterKey or "") not in (project.get("characters") or {}):
            raise not_found("Personnage introuvable dans ce projet.")
    ticket = await files().sign_upload(plan["bucket"], plan["path"])
    return JSON({**plan, **ticket})


@router.post("/public/uploads")
async def public_upload(request: Request) -> JSON:
    body = await read_body(request, PublicBody)
    async with connection() as conn:
        consent = await fetchrow(conn, "select id, status, superseded from public.consents where token_hash = $1", sha256_hex(body.token))
    if not consent or consent["superseded"]:
        raise not_found("Lien de consentement inconnu ou remplacé par un lien plus récent.")
    if consent["status"] != "en_attente":
        raise conflict("DEJA_DECIDE", "Ce lien a déjà reçu une réponse.")
    plan = plan_upload(kind="sample", account_id="public", consent_id=consent["id"], content_type=body.contentType, size=body.size)
    ticket = await files().sign_upload(plan["bucket"], plan["path"])
    return JSON({**plan, **ticket})

"""
Projects and segments (API.md « Projets »). Every change writes the same journal entries as the
simulated store (VIDEO_IMPORTEE, TEXTE_VALIDE, VALIDATION_RETIREE).
"""

from __future__ import annotations

import re
import secrets
from typing import Any, Literal, Optional

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from ..accounts import require_account
from ..audit_log import append_audit
from ..auth import user_of
from ..core.canonical import sha256_hex
from ..core.workflow import FORMAT_LABEL
from ..db import Conn, connection
from ..errors import JSON, ApiError, Model, StrictModel, bad_request, no_content, not_found, read_body
from ..projects import mutate_project, owned_project, read_project, update_project
from ._common import Trimmed

router = APIRouter()

POSTER_MAX = 150 * 1024
Format = Literal["film", "podcast", "reel"]
UseCase = Literal["doublage_film", "doublage_video_en_ligne", "bande_annonce", "publicite", "contenu_politique", "contenu_intime"]


class VideoMeta(Model):
    name: Trimmed = Field(min_length=1, max_length=300)
    size: float = Field(ge=0)
    type: str = Field(max_length=120)
    duration: float = Field(ge=0, le=6 * 3600)
    width: float = Field(ge=0)
    height: float = Field(ge=0)
    privacy: Literal["publique", "inedite"]
    poster: Optional[str] = Field(default=None, pattern=r"^data:image/(jpeg|png|webp);base64,")
    sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    url: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("url")
    @classmethod
    def _url(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not re.match(r"^[a-z][a-z0-9+.-]*://\S+$", v, re.I):
            raise ValueError("URL invalide")
        return v


class CreateBody(Model):
    title: str = Field(default="", max_length=200)
    format: Format
    privacy: Optional[Literal["publique", "inedite"]] = None
    video: VideoMeta


class PatchBody(StrictModel):
    title: Optional[Trimmed] = Field(default=None, min_length=1, max_length=200)
    subtitle: Optional[str] = Field(default=None, max_length=300)
    use: Optional[UseCase] = None
    format: Optional[Format] = None


class SegmentBody(StrictModel):
    translation: Optional[str] = Field(default=None, max_length=2000)
    validated: Optional[bool] = None
    source: Optional[str] = Field(default=None, max_length=2000)
    speaker: Optional[str] = Field(default=None, min_length=1, max_length=64)
    emotion: Optional[str] = None
    start: Optional[float] = Field(default=None, ge=0)
    end: Optional[float] = Field(default=None, ge=0)

    @field_validator("emotion")
    @classmethod
    def _emotion(cls, v: Optional[str]) -> Optional[str]:
        from ..core.emotion import is_emotion

        if v is not None and not is_emotion(v):
            raise ValueError("Émotion inconnue")
        return v


_B36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def _base36(n: int) -> str:
    out = ""
    while True:
        n, r = divmod(n, 36)
        out = _B36[r] + out
        if not n:
            return out


def new_project_id() -> str:
    return "v_" + _base36(int(secrets.token_hex(6), 16)).rjust(8, "0")[-8:]


def title_from(title: str, file_name: str) -> str:
    """Default title, as the simulated store derives it from the file name."""
    return title.strip() or re.sub(r"[_-]+", " ", re.sub(r"\.[^.]+$", "", file_name)).strip() or "Vidéo"


@router.post("/projects")
async def create_project(request: Request) -> JSON:
    body = await read_body(request, CreateBody)
    if len(body.video.poster or "") > POSTER_MAX:
        raise ApiError(413, "FICHIER_TROP_GROS", "Vignette trop lourde : 150 Ko au plus.")
    user = user_of(request)
    pid = new_project_id()
    meta = body.video.model_dump(exclude_none=True)
    meta["privacy"] = body.privacy or body.video.privacy
    async with connection() as conn:
        me = await require_account(conn, user)
        async with conn.transaction():
            subtitle = f"{FORMAT_LABEL[body.format]} · {'déjà publique' if meta['privacy'] == 'publique' else 'inédite'}"
            await conn.execute(
                """insert into public.projects (id, account_id, title, subtitle, kind, format, use_case, example, video, pipeline)
                   values ($1, $2::uuid, $3, $4, 'video', $5, $6, false, $7::jsonb, $8::jsonb)""",
                pid, user.id, title_from(body.title, meta["name"]), subtitle, body.format,
                "doublage_film" if body.format == "film" else "doublage_video_en_ligne", meta,
                {"status": "running", "step": 0, "simulated": True},
            )
            await append_audit(
                conn, me["name"], "VIDEO_IMPORTEE",
                {"nom": meta["name"], "taille": meta["size"], "duree": meta["duration"], "empreinte": meta.get("sha256"), "confidentialite": meta["privacy"]},
                "PUBLIQUE" if meta["privacy"] == "publique" else "INEDITE", project_id=pid, account_id=user.id,
            )
            project = await read_project(conn, pid)
    return JSON(project, 201)


@router.get("/projects/{project_id}")
async def get_project(project_id: str, request: Request) -> JSON:
    async with connection() as conn:
        await owned_project(conn, user_of(request), project_id)
        return JSON(await read_project(conn, project_id))


@router.patch("/projects/{project_id}")
async def patch_project(project_id: str, request: Request) -> JSON:
    body = await read_body(request, PatchBody)

    async def change(conn: Conn, _row: dict[str, Any]) -> None:
        await update_project(conn, project_id, {"title": body.title, "subtitle": body.subtitle, "use_case": body.use, "format": body.format})

    async with connection() as conn:
        return JSON(await mutate_project(conn, user_of(request), project_id, change))


@router.delete("/projects/{project_id}")
async def delete_project(project_id: str, request: Request):  # noqa: ANN201
    async with connection() as conn:
        row = await owned_project(conn, user_of(request), project_id)
        if row.get("example"):
            raise ApiError(403, "INTERDIT", "Les projets d’exemple ne peuvent pas être supprimés.")
        await conn.execute("delete from public.projects where id = $1", row["id"])
    return no_content()


@router.patch("/projects/{project_id}/segments/{seg_id}")
async def patch_segment(project_id: str, seg_id: str, request: Request) -> JSON:
    body = await read_body(request, SegmentBody)
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            segments = row.get("segments") or []
            seg = next((s for s in segments if s["id"] == seg_id), None)
            if not seg:
                raise not_found("Réplique introuvable.")
            nxt = dict(seg)
            if body.translation is not None and body.translation != seg["translation"]:
                nxt["translation"] = body.translation
                nxt["validated"] = False
            if body.source is not None:
                nxt["source"] = body.source
            if body.speaker is not None:
                if body.speaker not in (row.get("characters") or {}) and body.speaker not in (row.get("speakers") or {}):
                    raise bad_request("Intervenant inconnu dans ce projet.")
                nxt["speaker"] = body.speaker
            if body.emotion is not None:
                if body.emotion == "neutre":
                    nxt.pop("emotion", None)
                else:
                    nxt["emotion"] = body.emotion
            if body.start is not None:
                nxt["start"] = body.start
            if body.end is not None:
                nxt["end"] = body.end
            if nxt["end"] - nxt["start"] < 0.3:
                raise bad_request("La réplique doit durer au moins 0,3 s.")
            validation_changed = body.validated is not None and body.validated != nxt.get("validated")
            if body.validated is not None:
                if body.validated and not nxt["translation"].strip():
                    raise bad_request("Une réplique vide ne peut pas être approuvée.")
                nxt["validated"] = body.validated
            gens_now = row.get("gens") or {}
            gens = None
            # A line given to another speaker, or said with another feeling: its old audio no longer applies.
            if (nxt["speaker"] != seg["speaker"] or nxt.get("emotion") != seg.get("emotion")) and seg_id in gens_now:
                gens = {k: v for k, v in gens_now.items() if k != seg_id}
            await update_project(conn, row["id"], {"segments": [nxt if s["id"] == seg_id else s for s in segments], "gens": gens})
            if validation_changed:
                await append_audit(
                    conn, me["name"], "TEXTE_VALIDE" if nxt["validated"] else "VALIDATION_RETIREE",
                    {"segment": seg_id, "text_hash": sha256_hex(nxt["translation"])}, "VALIDE" if nxt["validated"] else "",
                    project_id=row["id"], account_id=user.id,
                )

        return JSON(await mutate_project(conn, user, project_id, change))

"""
Consent of a living person (spec § 4, Écran 06): a secure link by e-mail; the person answers once, without
an account, from any device. If not registered, the person creates THEIR OWN Voice Passport from the link
(the creator can never create it for them). Every step is journaled; the creator is notified.
"""

from __future__ import annotations

import re
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from ..accounts import require_account
from ..ai.groq import AudioInput
from ..ai.voicecheck import check_sample
from ..audit_log import append_audit
from ..auth import user_of
from ..compose import iso, iso_opt
from ..core.canonical import iso_ms, sha256_hex, utc_now
from ..core.registry import paragraph_for
from ..db import Conn, connection, fetchrow
from ..env import env
from ..errors import JSON, Model, conflict, not_found, read_body
from ..jobs import JobContext, runner, start_job
from ..mail import consent_mail, decision_mail, send_mail
from ..notify import notify
from ..projects import mutate_project
from ..sign import sign_license_server
from ..storage import assert_own_path, files
from ._common import Trimmed

router = APIRouter()
CONSENT_MIN_SECONDS = 3  # minimum reading on the consent page (8 s in the owner space)
_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class SendBody(Model):
    email: str = Field(max_length=200)
    registered: bool

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        if not _EMAIL.match(v.strip()):
            raise ValueError("Adresse e-mail invalide")
        return v


class Decision(Model):
    accept: bool


class PassportBody(Model):
    samplePath: str = Field(min_length=1, max_length=300)
    duration: float = Field(ge=0, le=600)
    peak: float = Field(ge=0, le=1)
    rms: float = Field(ge=0, le=1)
    publicName: Optional[Trimmed] = Field(default=None, max_length=80)
    pseudonym: Optional[bool] = None
    languages: Optional[list[str]] = Field(default=None, max_length=6)


def voice_id_of(consent_id: str) -> str:
    return f"v_c_{consent_id.replace('-', '')[:10]}"


def mime_of(path: str) -> str:
    if path.endswith(".wav"):
        return "audio/wav"
    if path.endswith(".ogg"):
        return "audio/ogg"
    if path.endswith(".m4a"):
        return "audio/mp4"
    return "audio/webm"


async def consent_by_token(conn: Conn, token: str) -> dict[str, Any]:
    """The live consent behind a link: unknown or replaced by a newer link → 404."""
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise not_found("Lien de consentement inconnu.")
    consent = await fetchrow(conn, "select * from public.consents where token_hash = $1", sha256_hex(token))
    if not consent:
        raise not_found("Lien de consentement inconnu.")
    if consent["superseded"]:
        raise not_found("Ce lien a été remplacé par une demande plus récente : utilisez le dernier lien reçu.")
    project = await fetchrow(conn, "select * from public.projects where id = $1", consent["project_id"])
    if not project:
        raise not_found("Projet introuvable.")
    creator = await fetchrow(conn, "select name, email from public.accounts where id = $1::uuid", project["account_id"])
    character = (project.get("characters") or {}).get(consent["character_key"])
    return {"consent": consent, "project": project, "creator": creator, "character": character}


@router.post("/projects/{project_id}/characters/{key}/consent")
async def send_consent(project_id: str, key: str, request: Request) -> JSON:
    body = await read_body(request, SendBody)
    user = user_of(request)
    token = secrets.token_hex(32)
    email = body.email.strip().lower()
    names: dict[str, str] = {}
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            ch = (row.get("characters") or {}).get(key)
            if not ch:
                raise not_found("Personnage introuvable.")
            names.update(title=row["title"], name=ch["name"])
            await conn.execute("update public.consents set superseded = true where project_id = $1 and character_key = $2 and not superseded", row["id"], key)
            await conn.execute(
                "insert into public.consents (project_id, character_key, email, registered, status, token_hash) values ($1, $2, $3, $4, 'en_attente', $5)",
                row["id"], key, email, body.registered, sha256_hex(token),
            )
            await append_audit(conn, me["name"], "CONSENTEMENT_DEMANDE", {"projet": row["id"], "personnage": key, "email_hash": sha256_hex(email)},
                               "EN_ATTENTE", project_id=row["id"], account_id=user.id)

        project = await mutate_project(conn, user, project_id, change)
    consent_url = f"{env().app_url}/consentement/{token}"
    mail = await send_mail(consent_mail(email, creator=me["name"], project=names["title"], character=names["name"], url=consent_url))
    # The raw link is given once, here: it is stored hashed and never sent again.
    return JSON({"project": project, "consentUrl": consent_url, "mail": mail}, 201)


@router.get("/public/consents/{token}")
async def public_consent(token: str) -> JSON:
    async with connection() as conn:
        c = await consent_by_token(conn, token)
    consent, character = c["consent"], c["character"] or {}
    return JSON({
        "projectTitle": c["project"]["title"],
        "creatorName": (c["creator"] or {}).get("name") or "Un créateur",
        "characterName": character.get("name") or consent["character_key"],
        "characterDescription": character.get("description") or "",
        "status": consent["status"],
        "registered": consent["registered"],
        "paragraph": paragraph_for(consent["id"]),
        "voiceCreated": bool(consent.get("voice_id")),
        "sentAt": iso(consent["sent_at"]),
        "decidedAt": iso_opt(consent.get("decided_at")),
    })


@runner("consent_voice_passport")
async def run_voice_passport(ctx: JobContext, p: dict[str, Any]) -> dict[str, Any]:
    body = p["body"]
    await ctx.step(0, "Contrôle de l’enregistrement…")
    data = await files().read("samples", body["samplePath"])
    check = await check_sample(AudioInput(data, mime_of(body["samplePath"])), body, p["paragraph"], CONSENT_MIN_SECONDS)
    if check.get("provider"):
        ctx.providers["controle"] = check["provider"]
    if check["match"] == "non_conforme":
        raise RuntimeError(check["label"])
    consent_id: str = p["consentId"]
    voice_id = voice_id_of(consent_id)
    today = iso_ms(utc_now())[:10]
    licence = sign_license_server({
        "license_id": f"VL-C-{consent_id[:8].upper()}",
        "voice_id": voice_id,
        "holder_name": p["holder"],
        "holder_role": "personne filmée, consentement pour un projet",
        "allowed_uses": [p["useCase"]],
        "forbidden_uses": ["publicite", "contenu_politique", "contenu_intime"],
        "forbidden_themes": [],
        "projects": [p["projectId"]],
        "languages": ["fr"],
        "valid_from": today,
        "valid_until": f"{int(today[:4]) + 1}{today[4:]}",
        "owner_share": 0.7,
        "no_training": True,
        "status": "active",
        "revoked_at": None,
        "consent_evidence_sha256": sha256_hex(data),
        "demo": False,
        "signature": "",
    })
    profile = {
        "publicName": p["holder"],
        "pseudonym": bool(body.get("pseudonym")),
        "languages": body.get("languages") or ["Français"],
        "description": "Passeport de voix créé par la personne depuis une demande de consentement. Non publié dans la bibliothèque.",
        "price": 0,
        "conditions": "Utilisation limitée au projet pour lequel le consentement est donné.",
        "availability": "indisponible",
        "sampleText": p["paragraph"],
        "tags": [],
    }
    sample = {"path": body["samplePath"], "duration": body["duration"], "peak": body["peak"], "rms": body["rms"], "recordedAt": iso_ms(utc_now()),
              "transcript": check.get("transcript"), "wer": check.get("wer"), "match": check["match"]}
    async with connection() as conn, conn.transaction():
        await conn.execute(
            "insert into public.voice_profiles (voice_id, account_id, profile, published, sample) values ($1, null, $2::jsonb, false, $3::jsonb) on conflict (voice_id) do nothing",
            voice_id, profile, sample,
        )
        await conn.execute(
            "insert into public.voice_licenses (license_id, voice_id, data, status) values ($1, $2, $3::jsonb, 'active') on conflict (license_id) do nothing",
            licence["license_id"], voice_id, licence,
        )
        await conn.execute("update public.consents set registered = true, voice_id = $2 where id = $1::uuid", consent_id, voice_id)
        await append_audit(conn, p["holder"], "PASSEPORT_DE_VOIX_CREE",
                           {"voix": voice_id, "echantillon_s": body["duration"], "controle": check["match"], "wer": check.get("wer")}, "CREE", project_id=p["projectId"])
    return {"match": check["match"], "label": check["label"], "wer": check.get("wer")}


@router.post("/public/consents/{token}/voice-passport")
async def voice_passport(token: str, request: Request) -> JSON:
    body = await read_body(request, PassportBody)
    async with connection() as conn:
        c = await consent_by_token(conn, token)
    consent, project, character = c["consent"], c["project"], c["character"] or {}
    if consent["status"] != "en_attente":
        raise conflict("DEJA_DECIDE", "Ce lien a déjà reçu une réponse.")
    if consent.get("voice_id"):
        raise conflict("DEJA_DECIDE", "Votre Passeport de voix est déjà créé : vous pouvez répondre.")
    assert_own_path(body.samplePath, f"public/{consent['id']}")
    job_id = await start_job(
        kind="voice_check", account_id=None, project_id=project["id"], runner_name="consent_voice_passport", request=request,
        params={
            "consentId": consent["id"], "projectId": project["id"], "useCase": project["use_case"], "paragraph": paragraph_for(consent["id"]),
            "holder": body.publicName or character.get("name") or "Personne invitée", "body": body.model_dump(exclude_none=True),
        },
    )
    return JSON({"jobId": job_id}, 202)


@router.post("/public/consents/{token}/decision")
async def consent_decision(token: str, request: Request) -> JSON:
    body = await read_body(request, Decision)
    accept = body.accept
    async with connection() as conn:
        c = await consent_by_token(conn, token)
        consent, project, creator, character = c["consent"], c["project"], c["creator"], c["character"] or {}
        status = "autorisee" if accept else "refusee"
        name = character.get("name") or consent["character_key"]
        async with conn.transaction():
            locked = await fetchrow(conn, "select * from public.consents where id = $1::uuid for update", consent["id"])
            if not locked or locked["status"] != "en_attente":
                raise conflict("DEJA_DECIDE", "Ce lien a déjà reçu une réponse.")
            if accept and not locked["registered"]:
                raise conflict("CONFLIT", "Créez d’abord votre Passeport de voix, puis donnez votre réponse.")
            await conn.execute("update public.consents set status = $2, decided_at = now(), registered = $3 where id = $1::uuid",
                               consent["id"], status, bool(locked["registered"] or accept))
            await append_audit(conn, f"titulaire ({name})", "CONSENTEMENT_ACCORDE" if accept else "CONSENTEMENT_REFUSE",
                               {"projet": project["id"], "personnage": consent["character_key"]}, "AUTORISEE" if accept else "REFUSEE", project_id=project["id"])
            await notify(
                conn, project["account_id"], "creator", "ok" if accept else "red",
                f"{name} a donné son consentement" if accept else f"{name} a refusé l’utilisation de sa voix",
                f"{project['title']} · la voix originale peut être utilisée." if accept
                else f"{project['title']} · la voix originale reste bloquée. Choisissez une voix de remplacement.",
                f"/projet/{project['id']}/autorisations",
            )
    if creator and creator.get("email"):
        await send_mail(decision_mail(
            creator["email"], who=name, accepted=accept, project=project["title"],
            detail="consentement donné : la voix originale peut être utilisée" if accept else "consentement refusé : la voix originale reste bloquée",
            url=f"{env().app_url}/projet/{project['id']}/autorisations",
        ))
    return JSON({"status": status})

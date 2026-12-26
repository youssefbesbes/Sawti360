"""
Espace propriétaire vocal (A10, écrans 14 à 16, ARCHITECTURE.md § 4.11). One voice per account.
 POST  /api/owner/voice {profile, samplePath, duration, peak, rms} → 202 { jobId }: job « voice_check », then
       public profile and licence signed by the server. Journal PASSEPORT_DE_VOIX_CREE.
 PATCH /api/owner/voice/profile  Partial<VoiceProfile> → OwnedVoice. PROFIL_PUBLIC_MIS_A_JOUR.
 PATCH /api/owner/voice/rules    { allowed_uses, forbidden_themes } → VoiceLicense signed again. PASSEPORT_MIS_A_JOUR.
 POST  /api/owner/licenses/:licenseId/revoke | /reinstate → VoiceLicense. LICENCE_REVOQUEE / LICENCE_RETABLIE.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Request
from pydantic import Field

from ..accounts import load_account, require_account
from ..ai.groq import AudioInput
from ..ai.voicecheck import check_sample
from ..audit_log import append_audit
from ..auth import user_of
from ..compose import license_out, owned_voice_out
from ..core.canonical import iso_ms, sha256_hex, utc_now
from ..core.catalog import voice_by_id
from ..core.registry import paragraph_for
from ..db import Conn, connection, fetch, fetchrow
from ..errors import JSON, ApiError, Model, StrictModel, conflict, forbidden, not_found, read_body
from ..jobs import JobContext, runner, start_job
from ..notify import notify
from ..sign import sign_license_server
from ..storage import assert_own_path, files
from ._common import Trimmed

router = APIRouter()
OWNER_MIN_SECONDS = 8
DEMO_RENDER = (voice_by_id("v_neutre") or {}).get("eleven_voice_id")

Use = Literal["doublage_film", "doublage_video_en_ligne", "bande_annonce", "publicite", "contenu_politique", "contenu_intime"]
Theme = Literal["politique", "religion", "publicite", "violence", "grossierete", "intime", "alcool_paris"]
Short = Field(min_length=1, max_length=40)


class Profile(Model):
    publicName: Trimmed = Field(min_length=1, max_length=80)
    pseudonym: bool
    languages: list[Trimmed] = Field(min_length=1, max_length=8)
    description: str = Field(max_length=800)
    price: int = Field(ge=0, le=100_000)
    conditions: str = Field(max_length=800)
    availability: Literal["disponible", "indisponible"]
    sampleText: str = Field(max_length=400)
    tags: list[Trimmed] = Field(max_length=12)


class ProfilePatch(StrictModel):
    publicName: Optional[Trimmed] = Field(default=None, min_length=1, max_length=80)
    pseudonym: Optional[bool] = None
    languages: Optional[list[Trimmed]] = Field(default=None, min_length=1, max_length=8)
    description: Optional[str] = Field(default=None, max_length=800)
    price: Optional[int] = Field(default=None, ge=0, le=100_000)
    conditions: Optional[str] = Field(default=None, max_length=800)
    availability: Optional[Literal["disponible", "indisponible"]] = None
    sampleText: Optional[str] = Field(default=None, max_length=400)
    tags: Optional[list[Trimmed]] = Field(default=None, max_length=12)


class VoiceBody(Model):
    profile: Profile
    samplePath: str = Field(min_length=1, max_length=300)
    duration: float = Field(ge=0, le=600)
    peak: float = Field(ge=0, le=1)
    rms: float = Field(ge=0, le=1)


class RulesBody(Model):
    allowed_uses: list[Use] = Field(min_length=1)
    forbidden_themes: list[Theme]


def mime_of(path: str) -> str:
    for ext, mime in ((".wav", "audio/wav"), (".ogg", "audio/ogg"), (".m4a", "audio/mp4"), (".mp3", "audio/mpeg")):
        if path.endswith(ext):
            return mime
    return "audio/webm"


def _check_tags(p: Any) -> None:
    for xs in (getattr(p, "languages", None) or [], getattr(p, "tags", None) or []):
        if any(not x or len(x) > 40 for x in xs):
            from ..errors import bad_request

            raise bad_request("Requête invalide : chaque langue ou mot-clé fait de 1 à 40 caractères.")


async def my_voice(conn: Conn, me: dict[str, Any]) -> dict[str, Any]:
    row = await fetchrow(conn, "select * from public.voice_profiles where account_id = $1::uuid", me["id"])
    if not row:
        raise not_found("Pas encore de Passeport de voix : créez-le d’abord.")
    return row


async def licences_of(conn: Conn, voice_id: str) -> list[dict[str, Any]]:
    rs = await fetch(conn, "select license_id, voice_id, data, status, revoked_at from public.voice_licenses where voice_id = $1 order by license_id", voice_id)
    return [license_out(r) for r in rs]


async def my_licence(conn: Conn, me: dict[str, Any], license_id: str) -> dict[str, Any]:
    """The licence, if its voice belongs to this account (403 otherwise)."""
    row = await fetchrow(
        conn,
        """select l.license_id, l.voice_id, l.data, l.status, l.revoked_at, p.account_id
           from public.voice_licenses l left join public.voice_profiles p on p.voice_id = l.voice_id where l.license_id = $1""",
        license_id,
    )
    if not row:
        raise not_found("Licence introuvable.")
    if row["account_id"] != me["id"]:
        raise forbidden("Cette licence ne porte pas sur votre voix.")
    return row


@runner("owner_voice")
async def run_owner_voice(ctx: JobContext, p: dict[str, Any]) -> dict[str, Any]:
    body = p["body"]
    async with connection() as conn:
        me = await load_account(conn, p["userId"])
    if not me:
        raise RuntimeError("Compte introuvable.")
    await ctx.step(0, "Contrôle de l’enregistrement…")
    data = await files().read("samples", body["samplePath"])
    check = await check_sample(AudioInput(data, mime_of(body["samplePath"])), body, paragraph_for(me["id"]), OWNER_MIN_SECONDS)
    if check.get("provider"):
        ctx.providers["controle"] = check["provider"]
    if check["match"] == "non_conforme":
        raise RuntimeError(check["label"])
    await ctx.step(1, "Profil public et licence signée…")
    short = me["id"].replace("-", "")[:8]
    voice_id = f"v_user_{short}"
    today = iso_ms(utc_now())[:10]
    licence = sign_license_server({
        "license_id": f"VL-U-{short.upper()}",
        "voice_id": voice_id,
        "holder_name": body["profile"]["publicName"],
        "holder_role": "titulaire de la voix",
        "allowed_uses": ["doublage_film", "doublage_video_en_ligne"],
        "forbidden_uses": ["contenu_politique", "contenu_intime"],
        "forbidden_themes": ["politique"],
        "projects": ["*"],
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
    sample = {"path": body["samplePath"], "duration": body["duration"], "peak": body["peak"], "rms": body["rms"], "recordedAt": iso_ms(utc_now()),
              "transcript": check.get("transcript"), "wer": check.get("wer"), "match": check["match"]}
    async with connection() as conn, conn.transaction():
        if await fetchrow(conn, "select 1 from public.voice_profiles where account_id = $1::uuid for update", me["id"]):
            raise RuntimeError("Votre compte a déjà un Passeport de voix.")
        await conn.execute(
            """insert into public.voice_profiles (voice_id, account_id, profile, published, sample, eleven_voice_id, cloned)
               values ($1, $2::uuid, $3::jsonb, true, $4::jsonb, $5, false)""",
            voice_id, me["id"], body["profile"], sample, DEMO_RENDER,
        )
        await conn.execute("insert into public.voice_licenses (license_id, voice_id, data, status) values ($1, $2, $3::jsonb, 'active')",
                           licence["license_id"], voice_id, licence)
        await append_audit(conn, me["name"], "PASSEPORT_DE_VOIX_CREE",
                           {"voix": voice_id, "echantillon_s": body["duration"], "controle": check["match"], "wer": check.get("wer")}, "CREE", account_id=me["id"])
    return {"voiceId": voice_id, "match": check["match"], "label": check["label"], "wer": check.get("wer")}


@router.post("/owner/voice")
async def create_voice(request: Request) -> JSON:
    body = await read_body(request, VoiceBody)
    _check_tags(body.profile)
    async with connection() as conn:
        me = await require_account(conn, user_of(request))
        assert_own_path(body.samplePath, me["id"])
        if await fetchrow(conn, "select voice_id from public.voice_profiles where account_id = $1::uuid", me["id"]):
            raise conflict("CONFLIT", "Votre compte a déjà un Passeport de voix : une seule voix par compte.")
    job_id = await start_job(kind="voice_check", account_id=me["id"], project_id=None, runner_name="owner_voice", request=request,
                             params={"userId": me["id"], "body": body.model_dump()})
    return JSON({"jobId": job_id}, 202)


@router.patch("/owner/voice/profile")
async def patch_profile(request: Request) -> JSON:
    body = await read_body(request, ProfilePatch)
    _check_tags(body)
    patch = body.model_dump(exclude_unset=True)
    async with connection() as conn:
        me = await require_account(conn, user_of(request))
        row = await my_voice(conn, me)
        updated = await fetchrow(conn, "update public.voice_profiles set profile = profile || $2::jsonb where voice_id = $1 returning *", row["voice_id"], patch)
        await append_audit(conn, me["name"], "PROFIL_PUBLIC_MIS_A_JOUR", {"voix": row["voice_id"], **patch}, "OK", account_id=me["id"])
        return JSON(owned_voice_out(updated or row, await licences_of(conn, row["voice_id"])))


@router.patch("/owner/voice/rules")
async def patch_rules(request: Request) -> JSON:
    rules = await read_body(request, RulesBody)
    async with connection() as conn:
        me = await require_account(conn, user_of(request))
        voice = await my_voice(conn, me)
        lics = await licences_of(conn, voice["voice_id"])
        if not lics:
            raise not_found("Aucune licence signée pour votre voix.")
        current = lics[0]
        # Never allowed, whatever the owner ticks: political and intimate content stay refused.
        allowed = [u for u in rules.allowed_uses if u not in (current.get("forbidden_uses") or [])]
        signed = sign_license_server({**current, "allowed_uses": allowed, "forbidden_themes": list(dict.fromkeys(rules.forbidden_themes))})
        if not signed["allowed_uses"]:
            raise ApiError(400, "REQUETE_INVALIDE", "Gardez au moins un usage autorisé, ou révoquez la licence.")
        async with conn.transaction():
            await conn.execute("update public.voice_licenses set data = $2::jsonb, updated_at = now() where license_id = $1", signed["license_id"], signed)
            await append_audit(conn, me["name"], "PASSEPORT_MIS_A_JOUR",
                               {"license_id": signed["license_id"], "usages": signed["allowed_uses"], "themes": signed["forbidden_themes"], "signature": signed["signature"]},
                               "SIGNE", account_id=me["id"])
    return JSON(signed)


@router.post("/owner/licenses/{license_id}/revoke")
async def revoke(license_id: str, request: Request) -> JSON:
    async with connection() as conn:
        me = await require_account(conn, user_of(request))
        lic = await my_licence(conn, me, license_id)
        if lic["status"] == "revoked":
            return JSON(license_out(lic))
        async with conn.transaction():
            row = await fetchrow(
                conn,
                """update public.voice_licenses set status = 'revoked', revoked_at = now(), updated_at = now()
                   where license_id = $1 returning license_id, voice_id, data, status, revoked_at""",
                lic["license_id"],
            )
            await append_audit(conn, me["name"], "LICENCE_REVOQUEE", {"license_id": lic["license_id"]}, "REVOQUEE", account_id=me["id"])
            # The creators who use this voice: assigned to one of their characters, or a project licence asked for.
            creators = await fetch(
                conn,
                """select distinct account_id from public.projects
                   where exists (select 1 from jsonb_each_text(speaker_voices) v where v.value = $1)
                   union
                   select distinct creator_account_id from public.license_requests where voice_id = $1 and creator_account_id is not null""",
                lic["voice_id"],
            )
            for c in creators:
                if c["account_id"] != me["id"]:
                    await notify(conn, c["account_id"], "creator", "red", f"{lic['data']['holder_name']} a révoqué sa licence",
                                 "Les prochaines générations avec cette voix seront refusées. L’audio déjà livré reste tel quel.", "/bibliotheque")
    return JSON(license_out(row or lic))


@router.post("/owner/licenses/{license_id}/reinstate")
async def reinstate(license_id: str, request: Request) -> JSON:
    async with connection() as conn:
        me = await require_account(conn, user_of(request))
        lic = await my_licence(conn, me, license_id)
        signed = sign_license_server({**license_out(lic), "status": "active", "revoked_at": None})
        async with conn.transaction():
            await conn.execute(
                "update public.voice_licenses set data = $2::jsonb, status = 'active', revoked_at = null, updated_at = now() where license_id = $1",
                lic["license_id"], signed,
            )
            await append_audit(conn, me["name"], "LICENCE_RETABLIE", {"license_id": lic["license_id"], "signature": signed["signature"]}, "SIGNE", account_id=me["id"])
    return JSON(signed)

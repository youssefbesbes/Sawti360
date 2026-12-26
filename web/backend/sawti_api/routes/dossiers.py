"""
Family dossier of a deceased person (spec § 4, Écran 06): the signed document goes to the private
« dossiers » bucket, then the consistency check runs as a job (dossier_check):
« Document reçu » → « Analyse en cours » → one of three outcomes. Only « Correspondance détectée » allows
the creator's human validation. The document is never public.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from ..accounts import require_account
from ..ai.dossier import check_dossier
from ..audit_log import append_audit
from ..auth import user_of
from ..core.workflow import OUTCOME_LABEL, dossier_reference
from ..db import Conn, connection, fetchrow
from ..errors import JSON, Model, conflict, not_found, read_body
from ..jobs import JobContext, runner, start_job
from ..notify import notify
from ..projects import mutate_project, owned_project
from ..storage import assert_own_path, files
from ._common import Trimmed

router = APIRouter()


class DossierBody(Model):
    path: str = Field(min_length=1, max_length=300)
    deceasedName: Trimmed = Field(min_length=1, max_length=120)
    declaredRole: Trimmed = Field(min_length=1, max_length=300)
    fileName: Trimmed = Field(min_length=1, max_length=200)
    fileSize: int = Field(ge=1, le=20 * 1024 * 1024)
    fileType: Literal["application/pdf", "image/jpeg", "image/png", "image/webp"]
    fileHash: str = Field(pattern=r"^[0-9a-f]{64}$")


async def current_dossier(conn: Conn, pid: str, key: str) -> dict[str, Any] | None:
    return await fetchrow(
        conn,
        "select * from public.dossiers where project_id = $1 and character_key = $2 and not superseded order by received_at desc limit 1",
        pid, key,
    )


def target_frames(project: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Up to four analysis frames taken while the target character speaks."""
    paths = [f for f in ((project.get("video") or {}).get("framePaths") or []) if isinstance((f or {}).get("path"), str)]
    spans = [s for s in project.get("segments") or [] if s["speaker"] == key]
    return [f for f in paths if any(s["start"] <= f["t"] <= s["end"] for s in spans)][:4]


@runner("dossier_check")
async def run_dossier_check(ctx: JobContext, p: dict[str, Any]) -> dict[str, Any]:
    key, dossier_id, pid = p["key"], p["dossierId"], p["projectId"]
    await ctx.step(0, "Lecture du document et comparaison avec la vidéo…")
    async with connection() as conn:
        await conn.execute("update public.dossiers set status = 'analyse' where id = $1::uuid and status = 'recu'", dossier_id)
        project = await fetchrow(conn, "select * from public.projects where id = $1", pid)
    if not project:
        raise RuntimeError("Projet introuvable.")
    document = {"bytes": await files().read("dossiers", p["path"]), "mime": p["fileType"]}
    frames = []
    for f in target_frames(project, key):
        try:
            frames.append({"t": f["t"], "bytes": await files().read("media", f["path"]), "mime": "image/jpeg"})
        except Exception:  # noqa: BLE001 — a missing frame is skipped
            continue
    segments = project.get("segments") or []
    characters = []
    for c in (project.get("characters") or {}).values():
        lines = [s for s in segments if s["speaker"] == c["key"]]
        characters.append({"key": c["key"], "name": c["name"], "description": c.get("description") or "", "lines": len(lines),
                           "firstLines": [s.get("translation") or s["source"] for s in lines[:3]]})
    res = await check_dossier({"document": document, "declaredName": p["name"], "declaredRole": p["role"], "targetKey": key,
                               "characters": characters, "frames": [f for f in frames if f["bytes"]]})
    check = res["check"]
    if check.get("provider"):
        ctx.providers["dossier"] = check["provider"]
    async with connection() as conn, conn.transaction():
        still = await fetchrow(conn, "select * from public.dossiers where id = $1::uuid for update", dossier_id)
        if still and not still["superseded"]:  # replaced meanwhile: the old result is dropped
            await conn.execute("update public.dossiers set status = $2, ai_check = $3::jsonb where id = $1::uuid", dossier_id, check["outcome"], check)
            await append_audit(conn, f"contrôle IA ({check.get('provider') or 'inconnu'})", "CONTROLE_COHERENCE",
                               {"projet": pid, "personnage": key, "resultat": check["outcome"]}, check["outcome"].upper(), project_id=pid, account_id=p["userId"])
            target = (project.get("characters") or {}).get(key) or {}
            ok = check["outcome"] == "correspondance"
            await notify(conn, project["account_id"], "creator", "ok" if ok else "warn",
                         "Analyse familiale terminée : correspondance détectée" if ok else f"Autorisation non validée : {OUTCOME_LABEL[check['outcome']].lower()}",
                         f"{project['title']} · {target.get('name') or key}.", f"/projet/{pid}/autorisations")
    return {"outcome": check["outcome"], "notes": res["notes"]}


@router.post("/projects/{project_id}/characters/{key}/dossier")
async def send_dossier(project_id: str, key: str, request: Request) -> JSON:
    body = await read_body(request, DossierBody)
    user = user_of(request)
    assert_own_path(body.path, f"{user.id}/{project_id}/{key}")
    out: dict[str, str] = {}
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            ch = (row.get("characters") or {}).get(key)
            if not ch:
                raise not_found("Personnage introuvable.")
            await conn.execute("update public.dossiers set superseded = true where project_id = $1 and character_key = $2 and not superseded", row["id"], key)
            reference = dossier_reference(f"{row['id']}/{key}/{body.fileHash}")
            d = await fetchrow(
                conn,
                """insert into public.dossiers (project_id, character_key, status, deceased_name, declared_role, reference, file_path, file_name, file_size, file_type, file_hash)
                   values ($1, $2, 'recu', $3, $4, $5, $6, $7, $8, $9, $10) returning id""",
                row["id"], key, body.deceasedName, body.declaredRole, reference, body.path, body.fileName, body.fileSize, body.fileType, body.fileHash,
            )
            out["id"] = str(d["id"]) if d else ""
            await append_audit(conn, me["name"], "DOSSIER_FAMILIAL_RECU", {"projet": row["id"], "personnage": key, "empreinte": body.fileHash, "reference": reference},
                               "RECU", project_id=row["id"], account_id=user.id)
            await notify(conn, row["account_id"], "creator", "plain", "Document familial reçu", f"{row['title']} · {ch['name']} · contrôle de cohérence lancé.",
                         f"/projet/{row['id']}/autorisations")

        project = await mutate_project(conn, user, project_id, change)
        row = await owned_project(conn, user, project_id)
    job_id = await start_job(
        kind="dossier_check", account_id=user.id, project_id=row["id"], detail=key, runner_name="dossier_check", request=request,
        params={"userId": user.id, "projectId": row["id"], "key": key, "dossierId": out["id"], "path": body.path, "fileType": body.fileType,
                "name": body.deceasedName, "role": body.declaredRole},
    )
    return JSON({"jobId": job_id, "project": project}, 202)


@router.post("/projects/{project_id}/characters/{key}/dossier/validate")
async def validate_dossier(project_id: str, key: str, request: Request) -> JSON:
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            d = await current_dossier(conn, row["id"], key)
            if not d or d["status"] != "correspondance":
                raise conflict("CONFLIT", "Seule une « Correspondance détectée » peut être validée.")
            await conn.execute("update public.dossiers set status = 'valide', validated_at = now(), validated_by = $2 where id = $1::uuid", d["id"], me["name"])
            await append_audit(conn, me["name"], "DOSSIER_FAMILIAL_VALIDE", {"projet": row["id"], "personnage": key}, "VALIDE", project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change))


@router.post("/projects/{project_id}/characters/{key}/dossier/complementary")
async def complementary(project_id: str, key: str, request: Request) -> JSON:
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            d = await current_dossier(conn, row["id"], key)
            if not d:
                raise not_found("Aucun dossier pour ce personnage.")
            await conn.execute("update public.dossiers set complementary_requested_at = now() where id = $1::uuid", d["id"])
            await append_audit(conn, me["name"], "VERIFICATION_COMPLEMENTAIRE_DEMANDEE", {"projet": row["id"], "personnage": key}, "EN_ATTENTE",
                               project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change))


@router.delete("/projects/{project_id}/characters/{key}/dossier")
async def remove_dossier(project_id: str, key: str, request: Request) -> JSON:
    async def change(conn: Conn, row: dict[str, Any]) -> None:
        await conn.execute("update public.dossiers set superseded = true where project_id = $1 and character_key = $2 and not superseded", row["id"], key)

    async with connection() as conn:
        return JSON(await mutate_project(conn, user_of(request), project_id, change))

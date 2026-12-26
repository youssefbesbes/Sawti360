"""
POST /api/projects/:id/review { segmentIds? } → 202 { jobId }: LLM 2 review (+ fidelity rules), as a job.
POST /api/projects/:id/segments/:segId/apply-suggestion → Project: the suggestion becomes the translation,
which must then be approved again by a human.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Request
from pydantic import Field

from ..accounts import require_account
from ..ai.review import review_segments
from ..audit_log import append_audit
from ..auth import user_of
from ..db import Conn, connection
from ..errors import JSON, Model, conflict, not_found, read_body
from ..jobs import JobContext, ensure_idle, runner, start_job
from ..projects import mutate_project, owned_project, update_project
from ..supabase import AuthUser

router = APIRouter()


class ReviewBody(Model):
    segmentIds: Optional[list[str]] = Field(default=None, max_length=500)


@runner("review")
async def run_review(ctx: JobContext, p: dict[str, Any]) -> dict[str, Any]:
    user = AuthUser(id=p["userId"], email="")
    snapshot: list[dict[str, Any]] = p["segments"]
    await ctx.step(4, "Relecture des répliques par le second modèle…")
    result = await review_segments(snapshot)
    ctx.providers["llm2"] = result["provider"]
    before = {s["id"]: s["translation"] for s in snapshot}
    async with connection() as conn, conn.transaction():
        row = await owned_project(conn, user, p["projectId"], lock=True)
        now = {s["id"]: s["translation"] for s in row.get("segments") or []}
        # Only lines whose translation did not change during the review get its verdict.
        fresh = {sid: r for sid, r in result["reviews"].items() if sid in now and now[sid] == before.get(sid)}
        await update_project(conn, row["id"], {"reviews": {**(row.get("reviews") or {}), **fresh}})
        await append_audit(conn, p["meName"], "RELECTURE_LLM2", {"projet": row["id"], "repliques": len(fresh), "modele": result["provider"]},
                           "PROPOSITION", project_id=row["id"], account_id=user.id)
    return {"reviewed": len(result["reviews"]), "provider": result["provider"], "notes": result["notes"]}


@router.post("/projects/{project_id}/review")
async def review(project_id: str, request: Request) -> JSON:
    body = await read_body(request, ReviewBody)
    if body.segmentIds and any(len(s) > 16 for s in body.segmentIds):
        from ..errors import bad_request

        raise bad_request("Requête invalide : « segmentIds » identifiant trop long.")
    user = user_of(request)
    async with connection() as conn:
        project = await owned_project(conn, user, project_id)
        await ensure_idle(conn, project["id"], "review")
        me = await require_account(conn, user)
    wanted = set(body.segmentIds) if body.segmentIds is not None else None
    segments = [s for s in project.get("segments") or [] if wanted is None or s["id"] in wanted]
    job_id = await start_job(kind="review", account_id=user.id, project_id=project["id"], runner_name="review",
                             params={"userId": user.id, "projectId": project["id"], "meName": me["name"], "segments": segments}, request=request)
    return JSON({"jobId": job_id}, 202)


@router.post("/projects/{project_id}/segments/{seg_id}/apply-suggestion")
async def apply_suggestion(project_id: str, seg_id: str, request: Request) -> JSON:
    async def change(conn: Conn, row: dict[str, Any]) -> None:
        segments = row.get("segments") or []
        seg = next((s for s in segments if s["id"] == seg_id), None)
        if not seg:
            raise not_found("Réplique introuvable.")
        current = (row.get("reviews") or {}).get(seg_id) or {}
        if not current.get("suggestion"):
            raise conflict("CONFLIT", "Aucune correction à appliquer sur cette réplique.")
        if seg["translation"] == current["suggestion"]:
            raise conflict("CONFLIT", "La correction est déjà appliquée sur cette réplique.")
        # The review stays as Sawti Check wrote it: after « Revenir à la proposition », it can be applied again.
        await update_project(conn, row["id"], {
            "segments": [{**s, "translation": current["suggestion"], "validated": False} if s["id"] == seg_id else s for s in segments],
        })

    async with connection() as conn:
        return JSON(await mutate_project(conn, user_of(request), project_id, change))

"""
POST /api/projects/:id/analysis → 202 { jobId }: the real analysis of the uploaded audio and frames
(Whisper → Gemini → LLM 2) as a job; each step is written to projects.pipeline so the analysis screen keeps
its progress. The same audio (SHA-256) is never sent to the AI twice.
POST /api/projects/:id/analysis/example → Project: last resort, the illustrative example, labelled « Simulé ».
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from fastapi import APIRouter, Request
from pydantic import Field

from ..accounts import require_account
from ..ai.analysis import analyse
from ..ai.gemini import AnalysisMedia
from ..ai.groq import AudioInput, message_of
from ..ai.review import review_segments
from ..audit_log import append_audit
from ..auth import user_of
from ..core.analysis_example import example_analysis
from ..db import Conn, connection, fetchrow
from ..errors import JSON, ApiError, Model, read_body
from ..jobs import JobContext, ensure_idle, runner, start_job
from ..projects import mutate_project, owned_project, update_project
from ..storage import assert_own_path, files
from ..supabase import AuthUser

router = APIRouter()

MAX_ANALYSIS_S = 300
CACHE_NOTE = "résultat repris : même empreinte audio, l’IA n’a pas été rappelée"


class AudioRef(Model):
    path: str = Field(min_length=1, max_length=300)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration: float = Field(ge=0.5)
    mime: Literal["audio/ogg", "audio/wav"]


class FrameRef(Model):
    t: float = Field(ge=0, le=36_000)
    path: str = Field(min_length=1, max_length=300)


class AnalysisBody(Model):
    audio: AudioRef
    frames: list[FrameRef] = Field(default_factory=list, max_length=60)
    originalPath: Optional[str] = Field(default=None, max_length=300)


async def _set_pipeline(project_id: str, pipeline: dict[str, Any]) -> None:
    async with connection() as conn:
        await conn.execute("update public.projects set pipeline = $2::jsonb where id = $1", project_id, pipeline)


@runner("analysis")
async def run_analysis(ctx: JobContext, p: dict[str, Any]) -> dict[str, Any]:
    user = AuthUser(id=p["userId"], email="")
    pid: str = p["projectId"]
    body = p["body"]
    current = 0

    def pipeline(step: int, **extra: Any) -> dict[str, Any]:
        return {"status": "running", "step": step, "simulated": False, "jobId": ctx.id, **extra}

    async def track(n: int, detail: str | None = None) -> None:
        nonlocal current
        current = n
        await ctx.step(n, detail)
        await _set_pipeline(pid, pipeline(n))

    video = {
        **(p["video"] or {"name": "", "size": 0, "type": "", "duration": body["audio"]["duration"], "width": 0, "height": 0, "privacy": "inedite"}),
        "audioPath": body["audio"]["path"],
        "framePaths": body["frames"],  # kept so the dossier check can show frames where a character speaks
        **({"originalPath": body["originalPath"]} if body.get("originalPath") else {}),
    }
    try:
        await track(0, "Lecture de l’audio et des images envoyées…")

        if p.get("cachedId"):
            async with connection() as conn:
                cached = await fetchrow(conn, "select * from public.projects where id = $1", p["cachedId"])
            if cached:
                cached_providers = (cached.get("pipeline") or {}).get("providers") or {}
                ctx.providers.update({"cache": CACHE_NOTE, **cached_providers})

                async def reuse(conn: Conn, _row: dict[str, Any]) -> None:
                    await update_project(conn, pid, {
                        "segments": [{**s, "validated": False} for s in cached.get("segments") or []],
                        "speakers": cached.get("speakers") or {},
                        "characters": cached.get("characters") or {},
                        "speaker_voices": {},
                        "proposals": cached.get("proposals") or {},
                        "reviews": cached.get("reviews") or {},
                        "pipeline": {"status": "done", "step": 5, "simulated": False, "providers": {**cached_providers, "cache": CACHE_NOTE}, "jobId": ctx.id},
                        "audio_hash": body["audio"]["sha256"],
                        "video": video,
                    })
                    await append_audit(conn, p["meName"], "ANALYSE_IA", {"projet": pid, "source": cached["id"], "empreinte_audio": body["audio"]["sha256"]},
                                       "CACHE", project_id=pid, account_id=user.id)

                async with connection() as conn:
                    await mutate_project(conn, user, pid, reuse)
                return {"segments": len(cached.get("segments") or []), "cache": cached["id"]}

        audio_bytes = await files().read("media", body["audio"]["path"])
        frames: list[dict[str, Any]] = []
        refs = body["frames"]
        for i in range(0, len(refs), 6):
            batch = refs[i : i + 6]
            datas = await asyncio.gather(*(files().read("media", f["path"]) for f in batch))
            frames += [{"t": f["t"], "bytes": d, "mime": "image/webp" if f["path"].endswith(".webp") else "image/jpeg"} for f, d in zip(batch, datas)]
        media = AnalysisMedia(audio=AudioInput(audio_bytes, body["audio"]["mime"]), frames=frames, title=p["title"], format=p["format"],
                              duration=body["audio"]["duration"])
        result = await analyse(media, track)
        ctx.providers.update(result["providers"])

        assembled = result["assembled"]
        await track(4, f"Relecture de {len(assembled['segments'])} répliques par le second modèle…")
        reviewed = await review_segments(assembled["segments"])
        ctx.providers["llm2"] = reviewed["provider"]

        async def save(conn: Conn, _row: dict[str, Any]) -> None:
            await update_project(conn, pid, {
                "segments": assembled["segments"],
                "speakers": assembled["speakers"],
                "characters": assembled["characters"],
                "speaker_voices": {},
                "proposals": assembled["proposals"],
                "reviews": reviewed["reviews"],
                "pipeline": {"status": "done", "step": 5, "simulated": False, "providers": dict(ctx.providers), "jobId": ctx.id},
                "audio_hash": body["audio"]["sha256"],
                "video": video,
            })
            await append_audit(
                conn, p["meName"], "ANALYSE_IA",
                {"projet": pid, "empreinte_audio": body["audio"]["sha256"], "repliques": len(assembled["segments"]),
                 "intervenants": len(assembled["characters"]), "modeles": dict(ctx.providers)},
                "PROPOSITION", project_id=pid, account_id=user.id,
            )

        async with connection() as conn:
            await mutate_project(conn, user, pid, save)
        return {"segments": len(assembled["segments"]), "speakers": len(assembled["characters"]), "notes": [*result["notes"], *reviewed["notes"]]}
    except Exception as err:
        await _set_pipeline(pid, pipeline(current, status="error", error=message_of(err)[:500]))
        raise


@router.post("/projects/{project_id}/analysis")
async def start_analysis(project_id: str, request: Request) -> JSON:
    body = await read_body(request, AnalysisBody)
    if body.audio.duration > MAX_ANALYSIS_S + 1:
        raise ApiError(413, "FICHIER_TROP_GROS", "Extrait trop long : 5 minutes au plus pour l’analyse dans ce prototype.")
    user = user_of(request)
    async with connection() as conn:
        project = await owned_project(conn, user, project_id)
        prefix = f"{user.id}/{project['id']}"
        assert_own_path(body.audio.path, prefix)
        for f in body.frames:
            assert_own_path(f.path, prefix)
        if body.originalPath:
            assert_own_path(body.originalPath, prefix)
        await ensure_idle(conn, project["id"], "analysis")
        me = await require_account(conn, user)
        cached = await fetchrow(
            conn,
            """select id from public.projects
               where account_id = $1::uuid and audio_hash = $2 and pipeline->>'status' = 'done'
                 and coalesce((pipeline->>'simulated')::boolean, true) = false
               order by updated_at desc limit 1""",
            user.id, body.audio.sha256,
        )
    job_id = await start_job(
        kind="analysis", account_id=user.id, project_id=project["id"], runner_name="analysis", request=request,
        params={
            "userId": user.id, "projectId": project["id"], "meName": me["name"], "cachedId": cached["id"] if cached else None,
            "title": project["title"], "format": project["format"], "video": project.get("video"), "body": body.model_dump(exclude_none=True),
        },
    )
    # The job may already have moved the pipeline on (local run): only a pipeline still unstarted is set here.
    async with connection() as conn:
        await conn.execute(
            "update public.projects set pipeline = $2::jsonb where id = $1 and coalesce(pipeline->>'jobId', '') <> $3",
            project["id"], {"status": "running", "step": 0, "simulated": False, "jobId": job_id}, job_id,
        )
    return JSON({"jobId": job_id}, 202)


@router.post("/projects/{project_id}/analysis/example")
async def example(project_id: str, request: Request) -> JSON:
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        async def change(conn: Conn, row: dict[str, Any]) -> None:
            ex = example_analysis((row.get("video") or {}).get("duration") or 20)
            await update_project(conn, row["id"], {**ex, "speaker_voices": {}, "pipeline": {"status": "done", "step": 5, "simulated": True}})
            await append_audit(conn, me["name"], "ANALYSE_SIMULEE", {"projet": row["id"], "repliques": len(ex["segments"])}, "SIMULE",
                               project_id=row["id"], account_id=user.id)

        return JSON(await mutate_project(conn, user, project_id, change))

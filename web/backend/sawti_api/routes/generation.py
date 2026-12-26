"""
Generation (écran 12), timeline preview (écran 11) and library sample (écran 08), ARCHITECTURE.md § 4.8–4.9.
 POST /api/projects/:id/generation                 → 202 { jobId }: every approved line, in order (job « generation »)
 GET  /api/projects/:id/audio                      → { [segId]: { url, start, end } }, signed URLs valid 10 min
 GET  /api/projects/:id/original                   → { url }: the source video, when it was sent (MP4 export)
 POST /api/projects/:id/segments/:segId/synthesize → { gen, audioUrl?, balance? }
 POST /api/voices/:voiceId/preview { text, projectId? } → audio (or 403 { decision })
The jetons are checked before the job starts (402 JETONS_INSUFFISANTS), then line by line under lock.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import Field

from ..accounts import load_account, require_account
from ..audit_log import append_audit
from ..auth import user_of
from ..core.canonical import iso_ms, utc_now
from ..core.credits import cost_of, fmt
from ..core.simulate import GEN_STAGES
from ..db import connection
from ..env import env
from ..errors import JSON, ApiError, Model, not_found, read_body
from ..jobs import JobContext, ensure_idle, runner, start_job
from ..ledger import balance_of
from ..mail import render_ready_mail, send_mail
from ..notify import notify
from ..projects import owned_project, read_project
from ..storage import files
from ..synthesis import (
    SKIPPED,
    VoiceBook,
    line_path,
    load_voice_book,
    project_requests,
    propose_shorter,
    refuse_slot,
    slot_for,
    speak_line,
)
from .passports import issue_passport
from ._common import Trimmed

router = APIRouter()
ETA_PER_LINE_MS = 1500


def line_label(seg_id: str) -> str:
    return f"réplique {seg_id[1:] if seg_id.startswith('s') else seg_id}"


async def set_gen(pid: str, seg_id: str, gen: dict[str, Any]) -> None:
    async with connection() as conn:
        await conn.execute("update public.projects set gens = coalesce(gens, '{}'::jsonb) || $2::jsonb where id = $1", pid, {seg_id: gen})


async def set_generation(pid: str, patch: dict[str, Any]) -> None:
    async with connection() as conn:
        await conn.execute("update public.projects set generation = coalesce(generation, '{}'::jsonb) || $2::jsonb where id = $1", pid, patch)


async def line_of(me: dict[str, Any], project: dict[str, Any], seg_id: str, book: VoiceBook, requests: list[dict[str, Any]]) -> dict[str, Any]:
    """One line of the project: its voice slot, then the shared synthesis; the audio goes to Storage."""
    seg = next((s for s in project.get("segments") or [] if s["id"] == seg_id), None)
    if not seg:
        raise not_found("Réplique introuvable.")
    slot = slot_for(project, seg["speaker"], book, requests)
    voice_id = (project.get("speakerVoices") or {}).get(seg["speaker"])
    if slot["mode"] == "original" and slot["usable"]:
        return {"gen": dict(SKIPPED)}
    if not slot["usable"] or not voice_id:
        async with connection() as conn:
            return {"gen": await refuse_slot(conn, me, project, voice_id, seg["translation"], slot)}

    async def keep(speech: Any) -> None:
        await files().write("media", line_path(project["accountId"], project["id"], seg["id"], speech.mock), speech.bytes, speech.mime)

    res = await speak_line(
        me=me, voice_id=voice_id, text=seg["translation"], use=project["use"], project={"id": project["id"], "title": project["title"]},
        label=line_label(seg["id"]), human_validated=bool(seg.get("validated")), book=book, slot=seg["end"] - seg["start"],
        emotion=seg.get("emotion"), keep=keep,
    )
    fit = res["gen"].get("fit")
    if fit and fit.get("tooLong"):
        await propose_shorter(project["id"], seg, fit)
    return res


class PreviewBody(Model):
    text: Trimmed = Field(min_length=1, max_length=2000)
    projectId: Optional[str] = Field(default=None, max_length=80)


@runner("generation")
async def run_generation(ctx: JobContext, p: dict[str, Any]) -> dict[str, Any]:
    pid: str = p["projectId"]
    tally = {"ok": 0, "refused": 0, "error": 0, "skipped": 0}
    try:
        async with connection() as conn:
            me = await load_account(conn, p["userId"])
            project = await read_project(conn, pid)
            book = await load_voice_book(conn)
            requests = await project_requests(conn, pid)
        if not me:
            raise RuntimeError("Compte introuvable.")
        lines = [s for s in project.get("segments") or [] if s["id"] in set(p["lineIds"])]
        t0 = time.time()
        for i, seg in enumerate(lines):
            who = ((project.get("characters") or {}).get(seg["speaker"]) or {}).get("name") or seg["speaker"]
            await ctx.step(0, f"Réplique {i + 1} sur {len(lines)} · {who}")
            await set_gen(pid, seg["id"], {"status": "pending"})
            try:
                gen = (await line_of(me, project, seg["id"], book, requests))["gen"]
            except Exception as err:  # noqa: BLE001 — a short balance stops only this line
                gen = {"status": "error", "chars": cost_of(seg["translation"]), "by": "server", "message": getattr(err, "message", None) or str(err)}
            tally["error" if gen["status"] == "pending" else gen["status"]] = tally.get(gen["status"], 0) + 1
            await set_gen(pid, seg["id"], gen)
            done = i + 1
            await set_generation(pid, {"synthDone": done, "etaMs": round(((time.time() - t0) * 1000 / done) * (len(lines) - done)) + 500})
        for i in range(1, len(GEN_STAGES)):
            await ctx.step(i, GEN_STAGES[i]["server"]["detail"])
            await set_generation(pid, {"stage": i})
            # The Passeport 360°, signed by the server, once every line has its final state.
            if GEN_STAGES[i]["key"] == "transp":
                async with connection() as conn:
                    await issue_passport(conn, me, pid)
        await set_generation(pid, {"status": "done", "stage": len(GEN_STAGES), "finishedAt": iso_ms(utc_now()), "etaMs": 0})
        link = f"/projet/{pid}/resultat"
        async with connection() as conn:
            await notify(conn, me["id"], "creator", "ok", "Rendu prêt", f"{project['title']} · résultat et Passeport 360° disponibles.", link)
        try:
            await send_mail(render_ready_mail(me["email"], project=project["title"], url=f"{env().app_url}{link}"))
        except Exception:  # noqa: BLE001
            pass
        return tally
    except Exception as err:
        await set_generation(pid, {"status": "idle", "etaMs": 0, "error": getattr(err, "message", None) or str(err)})
        raise


@router.post("/projects/{project_id}/generation")
async def start_generation(project_id: str, request: Request) -> JSON:
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)
        row = await owned_project(conn, user, project_id)
        await ensure_idle(conn, row["id"], "generation")
        project = await read_project(conn, row["id"])
        book = await load_voice_book(conn)
        requests = await project_requests(conn, row["id"])
        lines = [s for s in project.get("segments") or [] if s.get("validated")]
        if not lines:
            raise ApiError(409, "RIEN_A_GENERER", "Aucune réplique approuvée : approuvez la traduction avant de lancer la génération.")
        slots = {k: slot_for(project, k, book, requests) for k in (project.get("characters") or {})}
        spoken = [s for s in lines if (slots.get(s["speaker"]) or {}).get("usable") and slots[s["speaker"]]["mode"] != "original"]
        needed = sum(cost_of(s["translation"]) for s in spoken)
        balance = await balance_of(conn, me["id"])
        if needed > balance:
            plural = "s" if len(spoken) > 1 else ""
            raise ApiError(402, "JETONS_INSUFFISANTS",
                           f"Jetons insuffisants : {fmt(needed)} nécessaires pour {len(spoken)} réplique{plural}, {fmt(balance)} disponibles. Changez de plan pour en obtenir.",
                           {"needed": needed, "balance": balance})
        started = {"status": "running", "stage": 0, "synthDone": 0, "synthTotal": len(lines), "startedAt": iso_ms(utc_now()), "etaMs": len(lines) * ETA_PER_LINE_MS}
        await conn.execute("update public.projects set generation = $2::jsonb where id = $1", row["id"], started)
        await append_audit(conn, me["name"], "GENERATION_LANCEE", {"projet": row["id"], "repliques": len(lines), "jetons": needed}, "EN_COURS",
                           project_id=row["id"], account_id=me["id"])
    job_id = await start_job(kind="generation", account_id=me["id"], project_id=row["id"], runner_name="generation", request=request,
                             params={"userId": me["id"], "projectId": row["id"], "lineIds": [s["id"] for s in lines]})
    await set_generation(row["id"], {"jobId": job_id})
    return JSON({"jobId": job_id}, 202)


@router.get("/projects/{project_id}/audio")
async def project_audio(project_id: str, request: Request) -> JSON:
    async with connection() as conn:
        row = await owned_project(conn, user_of(request), project_id)
    out: dict[str, Any] = {}
    gens = row.get("gens") or {}
    for s in row.get("segments") or []:
        g = gens.get(s["id"]) or {}
        if g.get("status") != "ok":
            continue
        out[s["id"]] = {"url": await files().sign_read("media", line_path(row["account_id"], row["id"], s["id"], bool(g.get("mock"))), 600),
                        "start": s["start"], "end": s["end"]}
    return JSON(out)


@router.get("/projects/{project_id}/original")
async def original(project_id: str, request: Request) -> JSON:
    """The source video, only when the creator chose to send it (otherwise it never leaves their computer)."""
    async with connection() as conn:
        row = await owned_project(conn, user_of(request), project_id)
    path = (row.get("video") or {}).get("originalPath")
    if not path:
        raise not_found("La vidéo d’origine n’a pas été envoyée : elle est restée sur l’ordinateur du créateur.")
    return JSON({"url": await files().sign_read("media", path, 600)})


@router.post("/projects/{project_id}/segments/{seg_id}/synthesize")
async def synthesize(project_id: str, seg_id: str, request: Request) -> JSON:
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)
        row = await owned_project(conn, user, project_id)
        project = await read_project(conn, row["id"])
        book = await load_voice_book(conn)
        requests = await project_requests(conn, row["id"])
    await set_gen(row["id"], seg_id, {"status": "pending"})
    try:
        res = await line_of(me, project, seg_id, book, requests)
    except Exception:
        async with connection() as conn:
            await conn.execute("update public.projects set gens = gens - $2 where id = $1", row["id"], seg_id)
        raise
    await set_gen(row["id"], seg_id, res["gen"])
    out: dict[str, Any] = {"gen": res["gen"]}
    if res["gen"]["status"] == "ok":
        out["audioUrl"] = await files().sign_read("media", line_path(row["account_id"], row["id"], seg_id, bool(res["gen"].get("mock"))), 600)
    if res.get("balance") is not None:
        out["balance"] = res["balance"]
    return JSON(out)


@router.post("/voices/{voice_id}/preview")
async def preview(voice_id: str, request: Request) -> Response:
    body = await read_body(request, PreviewBody)
    user = user_of(request)
    use, gate_project_id, title = "doublage_film", None, "Bibliothèque"
    async with connection() as conn:
        me = await require_account(conn, user)
        if body.projectId:
            row = await owned_project(conn, user, body.projectId)
            use, gate_project_id, title = row["use_case"], row["id"], row["title"]
    res = await speak_line(me=me, voice_id=voice_id, text=body.text, use=use, project=None, gate_project_id=gate_project_id, title=title,
                           label="essai de voix", human_validated=True)
    gen = res["gen"]
    if gen["status"] == "refused":
        return JSON({"decision": gen["decision"]}, 403)
    if res.get("failure"):
        raise res["failure"]
    speech = res.get("speech")
    if not speech:
        raise ApiError(409, "VOIX_SANS_RENDU", gen.get("message") or "Cette voix ne peut pas être rendue.")
    d = gen.get("decision") or {}
    headers = {
        "cache-control": "no-store",
        "x-sawti-decision": d.get("reason_code") or "OK",
        "x-sawti-license": d.get("license_id") or "",
        "x-sawti-cost": str(gen.get("cost") or 0),
        "x-sawti-owner": str(gen.get("ownerShare") or 0),
        "x-sawti-ms": str(gen.get("ms") or 0),
        "x-sawti-balance": "" if res.get("balance") is None else str(res["balance"]),
    }
    if speech.mock:
        headers["x-sawti-mock"] = "1"
    return Response(content=speech.bytes, status_code=200, media_type=speech.mime, headers=headers)

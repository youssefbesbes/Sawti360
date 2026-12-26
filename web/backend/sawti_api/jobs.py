"""
Long tasks (analysis, LLM 2 review, dossier check, voice-sample check, generation).

The route answers 202 { jobId } at once and the work runs elsewhere, writing its progress to the
`jobs` table; the browser polls GET /api/jobs/:id every 1.5 s. A task silent for more than 300 s is
read as failed and can be rerun.

Python functions on Vercel have no `waitUntil`: the work cannot continue after the response. So a job
is stored with its `input` (the name of a registered runner and its parameters), and then:
  * on Vercel, the route POSTs to its own deployment at /api/internal/jobs/{id}/run (signed with an
    HMAC) without waiting for the answer; that second invocation runs the job, up to 300 s;
  * elsewhere (uvicorn locally), the job runs in an asyncio task of the same process.
`run_job` moves the job from « queued » to « running » atomically, so a job never runs twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Literal

import httpx
from starlette.requests import Request

from .core.canonical import epoch_ms, utc_now
from .db import Conn, connection, fetch, fetchrow
from .env import env
from .errors import conflict, forbidden, not_found

log = logging.getLogger("sawti.jobs")

JobKind = Literal["analysis", "review", "dossier_check", "voice_check", "generation"]

STALE_MS = 300_000
STALE_MESSAGE = "Tâche interrompue (plus de 300 s sans nouvelles) : relancez-la."
_UUID = re.compile(r"[0-9a-f-]{36}", re.I)


def job_out(r: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": r["id"], "kind": r["kind"], "status": r["status"], "step": r["step"]}
    if r.get("detail"):
        out["detail"] = r["detail"]
    if r.get("result") is not None:
        out["result"] = r["result"]
    if r.get("error"):
        out["error"] = r["error"]
    if r.get("providers"):
        out["providers"] = r["providers"]
    if r.get("project_id"):
        out["projectId"] = r["project_id"]
    return out


def is_stale(r: dict[str, Any], now: datetime | None = None) -> bool:
    if r["status"] not in ("queued", "running"):
        return False
    return epoch_ms(now or utc_now()) - epoch_ms(r["updated_at"]) > STALE_MS


@dataclass
class JobContext:
    id: str
    providers: dict[str, str] = field(default_factory=dict)

    async def step(self, n: int, detail: str | None = None) -> None:
        """Moves to step n (index in ANALYSIS_STEPS / GEN_STAGES) with a sentence for the interface."""
        async with connection() as conn:
            await conn.execute("update public.jobs set status = 'running', step = $2, detail = $3 where id = $1::uuid", self.id, n, detail)


Runner = Callable[[JobContext, dict[str, Any]], Awaitable[Any]]
RUNNERS: dict[str, Runner] = {}


def runner(name: str) -> Callable[[Runner], Runner]:
    """Registers a job body under a name stored with the job (the routes declare theirs)."""

    def deco(fn: Runner) -> Runner:
        RUNNERS[name] = fn
        return fn

    return deco


async def read_job(conn: Conn, job_id: str) -> dict[str, Any] | None:
    """Reads a job; a stale one is marked failed the first time it is seen."""
    if not _UUID.fullmatch(job_id):
        return None
    row = await fetchrow(conn, "select * from public.jobs where id = $1::uuid", job_id)
    if not row:
        return None
    if is_stale(row):
        failed = await fetchrow(
            conn,
            "update public.jobs set status = 'error', error = $2 where id = $1::uuid and status in ('queued', 'running') returning *",
            job_id, STALE_MESSAGE,
        )
        # A generation stopped by the platform must not stay « en cours » on the project: it can be started again.
        if failed and failed["kind"] == "generation" and failed.get("project_id"):
            await conn.execute(
                "update public.projects set generation = generation || $2::jsonb where id = $1 and generation->>'status' = 'running'",
                failed["project_id"], {"status": "idle", "etaMs": 0, "error": STALE_MESSAGE},
            )
        return failed or row
    return row


async def ensure_idle(conn: Conn, project_id: str, kind: str) -> None:
    """409 EN_COURS when the same kind of task already runs on this project (a stale one does not count)."""
    rs = await fetch(
        conn,
        "select * from public.jobs where project_id = $1 and kind = $2 and status in ('queued', 'running') order by created_at desc",
        project_id, kind,
    )
    for r in rs:
        if is_stale(r):
            await read_job(conn, r["id"])
        else:
            raise conflict("EN_COURS", "Une tâche de ce type est déjà en cours sur ce projet.")


# ------------------------------------------------------------------ running


async def run_job(job_id: str) -> None:
    """Runs a queued job to its end (never twice: the queued → running move is atomic)."""
    async with connection() as conn:
        row = await fetchrow(
            conn, "update public.jobs set status = 'running' where id = $1::uuid and status = 'queued' returning *", job_id
        )
    if not row:
        return
    inp = row.get("input") or {}
    ctx = JobContext(id=job_id)
    try:
        fn = RUNNERS.get(str(inp.get("runner")))
        if not fn:
            raise RuntimeError(f"Tâche sans exécutant connu ({inp.get('runner')}).")
        result = await fn(ctx, inp.get("params") or {})
        async with connection() as conn:
            await conn.execute(
                "update public.jobs set status = 'done', result = $2::jsonb, providers = $3::jsonb where id = $1::uuid",
                job_id, result, ctx.providers,
            )
    except Exception as err:  # noqa: BLE001 — every failure ends on the job, read by the browser
        message = getattr(err, "message", None) or str(err) or type(err).__name__
        log.error("[tâche %s %s] %s", row["kind"], job_id, message)
        try:
            async with connection() as conn:
                await conn.execute(
                    "update public.jobs set status = 'error', error = $2, providers = $3::jsonb where id = $1::uuid",
                    job_id, str(message)[:500], ctx.providers,
                )
        except Exception:  # noqa: BLE001
            pass


def _job_key() -> bytes:
    e = env()
    secret = e.SAWTI_SIGNING_SEED or e.SUPABASE_SECRET_KEY or e.DATABASE_URL or "sawti360-local"
    return hashlib.sha256(f"sawti360/jobs/v1|{secret}".encode()).digest()


def job_signature(job_id: str) -> str:
    return hmac.new(_job_key(), job_id.encode(), hashlib.sha256).hexdigest()


def valid_signature(job_id: str, sig: str | None) -> bool:
    return bool(sig) and hmac.compare_digest(job_signature(job_id), sig or "")


def origin_of(request: Request) -> str:
    h = request.headers
    host = h.get("x-forwarded-host") or h.get("host") or request.url.netloc
    proto = (h.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    return f"{proto}://{host}"


_tasks: set[asyncio.Task[None]] = set()
Background = Callable[[str, Request | None], Awaitable[None]]


async def _http_dispatch(job_id: str, request: Request | None) -> None:
    """Vercel: starts the job in another invocation of the function, without waiting for it."""
    e = env()
    origin = origin_of(request) if request else e.app_url
    headers = {"x-sawti-job": job_signature(job_id)}
    if e.VERCEL_AUTOMATION_BYPASS_SECRET:
        headers["x-vercel-protection-bypass"] = e.VERCEL_AUTOMATION_BYPASS_SECRET
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=2.0)) as client:
            await client.post(f"{origin}/api/internal/jobs/{job_id}/run", headers=headers)
    except httpx.ReadTimeout:
        pass  # expected: the worker answers when the job is over
    except httpx.HTTPError as err:
        log.error("[tâche %s] lancement impossible : %s", job_id, err)


async def _task_dispatch(job_id: str, _request: Request | None) -> None:
    t = asyncio.create_task(run_job(job_id))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def _default_background() -> Background:
    return _http_dispatch if env().VERCEL else _task_dispatch


_background: Background | None = None


def set_background_for_tests(fn: Background | None) -> None:
    global _background
    _background = fn


async def start_job(
    *,
    kind: JobKind,
    account_id: str | None,
    project_id: str | None,
    runner_name: str,
    params: dict[str, Any],
    detail: str | None = None,
    request: Request | None = None,
) -> str:
    """Creates the job (committed at once, on its own connection) and starts it. Returns its id."""
    if runner_name not in RUNNERS:
        raise RuntimeError(f"Exécutant de tâche inconnu : {runner_name}")
    async with connection() as conn:
        job_id = await conn.fetchval(
            "insert into public.jobs (account_id, project_id, kind, status, step, detail, input)"
            " values ($1::uuid, $2, $3, 'queued', 0, $4, $5::jsonb) returning id",
            account_id, project_id, kind, detail, {"runner": runner_name, "params": params},
        )
    job_id = str(job_id)
    await (_background or _default_background())(job_id, request)
    return job_id


async def owned_job(conn: Conn, account_id: str, job_id: str) -> dict[str, Any]:
    row = await read_job(conn, job_id)
    if not row:
        raise not_found("Tâche introuvable.")
    if row["account_id"] != account_id:
        raise forbidden("Cette tâche n’appartient pas à votre compte.")
    return job_out(row)


async def public_job(conn: Conn, job_id: str) -> dict[str, Any]:
    """Jobs started from a public page (voice passport of an invited person): no account."""
    row = await read_job(conn, job_id)
    if not row or row["account_id"] is not None:
        raise not_found("Tâche introuvable.")
    out = job_out(row)
    out.pop("result", None)
    return out

"""
GET /api/jobs/:id (my tasks), GET /api/public/jobs/:id (tasks started from a public link), and
POST /api/internal/jobs/:id/run: the worker invocation that runs a job on Vercel (HMAC-signed).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from .. import jobs as J
from ..auth import user_of
from ..db import connection
from ..errors import JSON, not_found

router = APIRouter()


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request) -> JSON:
    async with connection() as conn:
        return JSON(await J.owned_job(conn, user_of(request).id, job_id))


@router.get("/public/jobs/{job_id}")
async def get_public_job(job_id: str) -> JSON:
    async with connection() as conn:
        return JSON(await J.public_job(conn, job_id))


@router.post("/internal/jobs/{job_id}/run")
async def run_job(job_id: str, request: Request) -> JSON:
    if not J.valid_signature(job_id, request.headers.get("x-sawti-job")):
        raise not_found("Route inconnue.")
    await J.run_job(job_id)
    return JSON({"ok": True})

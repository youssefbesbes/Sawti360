"""
GET /api/journal?projectId= → the platform's chain (or the entries of one of my projects).
POST /api/journal/export { kind, detail } → the EXPORT entry (SRT, JSON, MP4…).
"""

from __future__ import annotations

import re
from typing import Optional, Union

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from ..accounts import require_account
from ..audit_log import append_audit, read_journal
from ..auth import user_of
from ..db import connection
from ..errors import JSON, Model, bad_request, read_body, read_query
from ..projects import owned_project

router = APIRouter()


class Query(Model):
    projectId: Optional[str] = Field(default=None, min_length=1, max_length=80)


class ExportBody(Model):
    kind: str = Field(pattern=r"^[A-Z0-9_]{2,40}$")
    detail: dict[str, Union[str, bool, int, float, None]] = Field(default_factory=dict)

    @field_validator("detail")
    @classmethod
    def _sizes(cls, v: dict) -> dict:
        for k, x in v.items():
            if len(k) > 40 or (isinstance(x, str) and len(x) > 300):
                raise ValueError("Détail trop long.")
        return v


@router.get("/journal")
async def get_journal(request: Request) -> JSON:
    q = read_query(request, Query)
    async with connection() as conn:
        if q.projectId:
            await owned_project(conn, user_of(request), q.projectId)
        return JSON(await read_journal(conn, project_id=q.projectId))


@router.post("/journal/export")
async def export_entry(request: Request) -> JSON:
    body = await read_body(request, ExportBody)
    if len(body.detail) > 12:
        raise bad_request("Détail trop long.")
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)
        pid = body.detail.get("projet")
        project_id = pid if isinstance(pid, str) else None
        if project_id:
            await owned_project(conn, user, project_id)
        entry = await append_audit(conn, me["name"], "EXPORT", {"type": body.kind, **body.detail}, "OK", project_id=project_id, account_id=user.id)
    return JSON(entry, 201)


_ = re  # keep import for pattern readers
